"""Independent v1 chain scanners and expiry/sweep workers."""
import logging
import os
from decimal import Decimal

import requests
from celery import shared_task

from crypto_payments.models import CryptoPaymentV1IndexerState, CryptoPaymentV1Session, CryptoPaymentV1Sweep
from crypto_payments.v1_services import (
    expire_v1_sessions, get_enabled_v1_routes, process_v1_transfer,
)

logger = logging.getLogger('crypto_payments.v1_tasks')
TRANSFER_TOPIC = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'


def _rpc(url, method, params):
    response = requests.post(url, json={'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}, timeout=20)
    response.raise_for_status()
    data = response.json()
    if data.get('error') or 'result' not in data:
        raise RuntimeError(f'{method} returned an invalid response')
    return data['result']


def _hex_int(value):
    return int(value, 16) if isinstance(value, str) and value.startswith('0x') else int(value)


def _scan_evm(route):
    state, _ = CryptoPaymentV1IndexerState.objects.get_or_create(route=route)
    live_chain_id = _hex_int(_rpc(route.rpc_url, 'eth_chainId', []))
    if live_chain_id != route.chain_id:
        raise RuntimeError(f'{route.network} RPC chain ID does not match the configured route.')
    if route.protocol == 'erc20':
        decimals_hex = _rpc(route.rpc_url, 'eth_call', [{'to': route.token_contract, 'data': '0x313ce567'}, 'latest'])
        if _hex_int(decimals_hex) != route.token_decimals:
            raise RuntimeError('ERC-20 decimals do not match the configured route.')
    latest = _hex_int(_rpc(route.rpc_url, 'eth_blockNumber', []))
    finalized = latest - route.finality_blocks
    if finalized < 0:
        return {'status': 'waiting_for_finality'}
    start = max(route.start_block, state.last_scanned_block + 1)
    if state.last_scanned_block == 0:
        if route.start_block <= 0:
            raise RuntimeError('Configure a nonzero EVM scan start_block before enabling this route.')
        start = route.start_block
    if start > finalized:
        return {'status': 'caught_up', 'height': finalized}
    end = min(start + 499, finalized)
    sessions = list(CryptoPaymentV1Session.objects.filter(route=route).exclude(
        status__in=[CryptoPaymentV1Session.STATUS_PAID, CryptoPaymentV1Session.STATUS_QUARANTINED]
    ).only('deposit_address', 'status'))
    addresses = {s.deposit_address.lower() for s in sessions}
    if route.protocol == 'erc20':
        recipients = ['0x' + a[2:].rjust(64, '0') for a in addresses if a.startswith('0x')]
        if recipients:
            logs = _rpc(route.rpc_url, 'eth_getLogs', [{
                'fromBlock': hex(start), 'toBlock': hex(end),
                'address': route.token_contract,
                'topics': [TRANSFER_TOPIC, None, recipients],
            }])
            for log in logs:
                topics = log.get('topics') or []
                if len(topics) < 3:
                    continue
                recipient = '0x' + topics[2][-40:].lower()
                if recipient not in addresses:
                    continue
                raw = _hex_int(log['data'])
                process_v1_transfer(
                    route, log['transactionHash'], _hex_int(log['logIndex']),
                    _hex_int(log['blockNumber']), '0x' + topics[1][-40:], recipient,
                    raw, Decimal(raw) / (Decimal(10) ** route.token_decimals),
                    latest - _hex_int(log['blockNumber']) + 1,
                )
    elif route.protocol == 'evm_native' and addresses:
        for height in range(start, end + 1):
            block = _rpc(route.rpc_url, 'eth_getBlockByNumber', [hex(height), True])
            for index, tx in enumerate((block or {}).get('transactions') or []):
                recipient = str(tx.get('to') or '').lower()
                if recipient not in addresses:
                    continue
                raw = _hex_int(tx.get('value', '0x0'))
                if raw <= 0:
                    continue
                process_v1_transfer(
                    route, tx['hash'], index, height, tx.get('from', ''), recipient,
                    raw, Decimal(raw) / (Decimal(10) ** route.token_decimals), latest - height + 1,
                )
    else:
        raise RuntimeError(f'Unsupported EVM v1 route protocol: {route.protocol}')
    state.last_scanned_block = end
    state.save(update_fields=['last_scanned_block', 'updated_at'])
    return {'status': 'scanned', 'from_block': start, 'to_block': end}


def _scan_bitcoin(route):
    base = route.rpc_url.rstrip('/')
    tip_response = requests.get(f'{base}/blocks/tip/height', timeout=15)
    tip_response.raise_for_status()
    tip = int(tip_response.text)
    sessions = CryptoPaymentV1Session.objects.filter(route=route).exclude(
        status__in=[CryptoPaymentV1Session.STATUS_PAID, CryptoPaymentV1Session.STATUS_QUARANTINED]
    )
    found = 0
    for session in sessions.iterator(chunk_size=200):
        response = requests.get(f'{base}/address/{session.deposit_address}/txs', timeout=15)
        response.raise_for_status()
        for tx in response.json():
            tx_status = tx.get('status') or {}
            if not tx_status.get('confirmed'):
                continue
            height = int(tx_status.get('block_height') or 0)
            confirmations = tip - height + 1
            for n, output in enumerate(tx.get('vout') or []):
                if output.get('scriptpubkey_address') != session.deposit_address:
                    continue
                sats = int(output.get('value') or 0)
                if sats <= 0:
                    continue
                transfer = process_v1_transfer(
                    route, tx['txid'], n, height, '', session.deposit_address,
                    sats, Decimal(sats) / Decimal(100_000_000), confirmations,
                )
                found += bool(transfer)
    return {'status': 'scanned', 'height': tip, 'events': found}


def _scan_tron(route):
    api_key = os.getenv('TRONGRID_API_KEY', '').strip()
    headers = {'TRON-PRO-API-KEY': api_key} if api_key else {}
    base = route.rpc_url.rstrip('/')
    sessions = CryptoPaymentV1Session.objects.filter(route=route).exclude(
        status__in=[CryptoPaymentV1Session.STATUS_PAID, CryptoPaymentV1Session.STATUS_QUARANTINED]
    )
    found = 0
    for session in sessions.iterator(chunk_size=100):
        if route.protocol == 'trc20':
            url = f'{base}/v1/accounts/{session.deposit_address}/transactions/trc20'
            params = {'only_confirmed': 'true', 'limit': 200, 'contract_address': route.token_contract}
        elif route.protocol == 'tron_native':
            url = f'{base}/v1/accounts/{session.deposit_address}/transactions'
            params = {'only_confirmed': 'true', 'limit': 200, 'only_to': 'true'}
        else:
            raise RuntimeError(f'Unsupported Tron v1 route protocol: {route.protocol}')
        response = requests.get(url, params=params, headers=headers, timeout=20)
        response.raise_for_status()
        for event_index, item in enumerate(response.json().get('data') or []):
            txid = item.get('transaction_id') or item.get('txID')
            block = int(item.get('block_number') or item.get('blockNumber') or 0)
            if not txid or block <= 0:
                continue
            if route.protocol == 'trc20':
                to_address = item.get('to') or ''
                if to_address != session.deposit_address:
                    continue
                raw = int(item.get('value') or 0)
                decimals = int((item.get('token_info') or {}).get('decimals', route.token_decimals))
                if decimals != route.token_decimals:
                    raise RuntimeError('TRC-20 provider decimals do not match the configured route.')
                from_address = item.get('from') or ''
            else:
                contract = ((item.get('raw_data') or {}).get('contract') or [{}])[0]
                value = ((contract.get('parameter') or {}).get('value') or {})
                raw = int(value.get('amount') or 0)
                to_address = value.get('to') or ''
                if to_address and not to_address.startswith('T'):
                    try:
                        from api.crypto.wallet_generation import _base58check_encode
                        to_address = _base58check_encode(bytes.fromhex(to_address))
                    except ValueError:
                        to_address = ''
                from_address = value.get('owner_address') or ''
                if not raw or to_address.lower() != session.deposit_address.lower():
                    continue
                decimals = route.token_decimals
            transfer = process_v1_transfer(
                route, txid, int(item.get('event_index') or event_index), block, from_address,
                session.deposit_address, raw, Decimal(raw) / (Decimal(10) ** decimals),
                route.finality_blocks,
            )
            found += bool(transfer)
    return {'status': 'scanned', 'events': found}


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def scan_v1_crypto_payments(self):
    outcomes = []
    for route in get_enabled_v1_routes():
        try:
            if route.network.upper() == 'BITCOIN':
                result = _scan_bitcoin(route)
            elif route.network.upper() == 'TRON':
                result = _scan_tron(route)
            elif route.network.upper() in {'BSC', 'BASE'}:
                result = _scan_evm(route)
            else:
                raise RuntimeError(f'Unsupported v1 network: {route.network}')
            outcomes.append({'route': f'{route.asset}/{route.network}', **result})
        except Exception:
            logger.exception('v1 scan failed for %s/%s', route.asset, route.network)
            outcomes.append({'route': f'{route.asset}/{route.network}', 'status': 'error'})
    if any(row['status'] == 'error' for row in outcomes):
        raise self.retry(exc=RuntimeError('One or more v1 route scanners failed.'))
    return {'status': 'ok', 'routes': outcomes, 'expired': expire_v1_sessions()}


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def process_v1_sweep_queue(self):
    """Sweep requests remain queued unless a safe signer/fee adapter is available."""
    pending = list(CryptoPaymentV1Sweep.objects.filter(
        status=CryptoPaymentV1Sweep.STATUS_QUEUED,
        destination_type=CryptoPaymentV1Sweep.DEST_TREASURY,
    )
                   .select_related('transfer__route', 'transfer__payment').order_by('created_at')[:100])
    if not pending:
        return {'status': 'idle', 'count': 0}
    for sweep in pending:
        if not sweep.last_error:
            sweep.last_error = 'No configured v1 sweep signer/fee adapter for this protocol.'
            sweep.save(update_fields=['last_error', 'updated_at'])
    return {'status': 'waiting_for_sweep_adapter', 'count': len(pending)}


@shared_task
def expire_v1_crypto_payment_sessions():
    return {'expired': expire_v1_sessions()}
