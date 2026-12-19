"""Independent v1 chain scanners and expiry/sweep workers."""
import logging
import os
from decimal import Decimal

import requests
from celery import shared_task
from django.utils import timezone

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


def _scan_solana_spl(route):
    """Scan finalized SPL token transfers into unique USDT associated accounts."""
    from api.crypto.solana import rpc_call

    sessions = CryptoPaymentV1Session.objects.filter(route=route).exclude(
        status__in=[CryptoPaymentV1Session.STATUS_PAID, CryptoPaymentV1Session.STATUS_QUARANTINED]
    )
    found = 0
    for session in sessions.iterator(chunk_size=100):
        signatures = rpc_call(route.rpc_url, 'getSignaturesForAddress', [
            session.deposit_address, {'limit': 1000, 'commitment': 'finalized'},
        ])
        for signature_data in signatures:
            signature = signature_data.get('signature')
            slot = int(signature_data.get('slot') or 0)
            if not signature or not slot or signature_data.get('err'):
                continue
            tx = rpc_call(route.rpc_url, 'getTransaction', [
                signature,
                {'encoding': 'jsonParsed', 'commitment': 'finalized', 'maxSupportedTransactionVersion': 0},
            ])
            if not tx or (tx.get('meta') or {}).get('err'):
                continue
            message = (tx.get('transaction') or {}).get('message') or {}
            instruction_index = 0
            instructions = list(message.get('instructions') or [])
            for inner in (tx.get('meta') or {}).get('innerInstructions') or []:
                instructions.extend(inner.get('instructions') or [])
            for instruction in instructions:
                parsed = instruction.get('parsed') or {}
                info = parsed.get('info') or {}
                instruction_type = str(parsed.get('type') or '').lower()
                if instruction_type not in {'transfer', 'transferchecked'}:
                    instruction_index += 1
                    continue
                destination = str(info.get('destination') or '')
                mint = str(info.get('mint') or '')
                if destination != session.deposit_address or (mint and mint != route.token_contract):
                    instruction_index += 1
                    continue
                token_amount = info.get('tokenAmount') or {}
                raw = int(token_amount.get('amount') or info.get('amount') or 0)
                decimals = int(token_amount.get('decimals', route.token_decimals))
                if decimals != route.token_decimals:
                    raise RuntimeError('SPL mint decimals do not match the configured USDT route.')
                if raw > 0:
                    transfer = process_v1_transfer(
                        route, signature, instruction_index, slot,
                        str(info.get('source') or ''), session.deposit_address,
                        raw, Decimal(raw) / (Decimal(10) ** decimals),
                        route.finality_blocks,
                    )
                    found += bool(transfer)
                instruction_index += 1
    return {'status': 'scanned', 'events': found}


def _scan_solana_native(route):
    """Scan finalized System Program SOL transfers into generated owner wallets."""
    from api.crypto.solana import rpc_call

    sessions = CryptoPaymentV1Session.objects.filter(route=route).exclude(
        status__in=[CryptoPaymentV1Session.STATUS_PAID, CryptoPaymentV1Session.STATUS_QUARANTINED]
    )
    found = 0
    for session in sessions.iterator(chunk_size=100):
        signatures = rpc_call(route.rpc_url, 'getSignaturesForAddress', [
            session.deposit_address, {'limit': 1000, 'commitment': 'finalized'},
        ])
        for signature_data in signatures:
            signature = signature_data.get('signature')
            slot = int(signature_data.get('slot') or 0)
            if not signature or not slot or signature_data.get('err'):
                continue
            tx = rpc_call(route.rpc_url, 'getTransaction', [
                signature,
                {'encoding': 'jsonParsed', 'commitment': 'finalized', 'maxSupportedTransactionVersion': 0},
            ])
            if not tx or (tx.get('meta') or {}).get('err'):
                continue
            message = (tx.get('transaction') or {}).get('message') or {}
            instructions = list(message.get('instructions') or [])
            for inner in (tx.get('meta') or {}).get('innerInstructions') or []:
                instructions.extend(inner.get('instructions') or [])
            for index, instruction in enumerate(instructions):
                parsed = instruction.get('parsed') or {}
                info = parsed.get('info') or {}
                if (str(instruction.get('program') or '').lower() != 'system'
                        or str(parsed.get('type') or '').lower() != 'transfer'
                        or str(info.get('destination') or '') != session.deposit_address):
                    continue
                lamports = int(info.get('lamports') or 0)
                if lamports <= 0:
                    continue
                transfer = process_v1_transfer(
                    route, signature, index, slot, str(info.get('source') or ''),
                    session.deposit_address, lamports,
                    Decimal(lamports) / Decimal(1_000_000_000), route.finality_blocks,
                )
                found += bool(transfer)
    return {'status': 'scanned', 'events': found}


def _scan_circle_usdc(route):
    """Verify USDC deposits from Circle's indexed wallet transaction feed."""
    from api.crypto.circle_usdc import CircleUSDC
    from api.crypto.chain_config import normalize_chain

    chain_code = normalize_chain(route.network) or route.network.strip().upper()
    circle = CircleUSDC(chain=chain_code)
    sessions = CryptoPaymentV1Session.objects.filter(
        route=route, circle_wallet_id__gt='',
    ).exclude(status__in=[CryptoPaymentV1Session.STATUS_PAID, CryptoPaymentV1Session.STATUS_QUARANTINED])
    found = 0
    for session in sessions.iterator(chunk_size=50):
        try:
            token_ids = circle.usdc_token_ids(session.circle_wallet_id)
            wallet = circle.get_wallet(session.circle_wallet_id).get('data', {}).get('wallet', {})
            expected_address = str(wallet.get('address') or session.deposit_address).lower()
            if expected_address != session.deposit_address.lower():
                raise RuntimeError('Circle wallet address does not match the checkout session.')
            if normalize_chain(wallet.get('blockchain')) and normalize_chain(wallet.get('blockchain')) != chain_code:
                raise RuntimeError('Circle returned a wallet on a different chain than the checkout route.')
            for item in circle.list_transactions(session.circle_wallet_id, page_size=100):
                if str(item.get('state') or '').upper() != 'COMPLETE':
                    continue
                to_address = str(item.get('destinationAddress') or '')
                if to_address.lower() != session.deposit_address.lower():
                    continue
                transaction_type = str(item.get('transactionType') or '').upper()
                if transaction_type and transaction_type not in {'INBOUND', 'TRANSFER'}:
                    continue
                token = item.get('token') or {}
                token_id = str(item.get('tokenId') or token.get('id') or '')
                if token_id not in token_ids and str(token.get('symbol') or '').upper() != 'USDC':
                    continue
                tx_hash = item.get('txHash') or item.get('transactionHash')
                block_number = int(item.get('blockHeight') or item.get('blockNumber') or 0)
                amounts = item.get('amounts') or []
                if not tx_hash or block_number <= 0 or not amounts:
                    continue
                amount = Decimal(str(amounts[0]))
                if amount <= 0:
                    continue
                raw = int(amount * (Decimal(10) ** route.token_decimals))
                event_index = int(item.get('eventIndex') or item.get('logIndex') or 0)
                transfer = process_v1_transfer(
                    route, tx_hash, event_index, block_number,
                    str(item.get('sourceAddress') or ''), session.deposit_address,
                    raw, amount, route.finality_blocks, circle_token_id=token_id,
                )
                found += bool(transfer)
        except Exception:
            logger.exception('Circle USDC transaction scan failed for %s', session.payment_id)
            raise
    return {'status': 'scanned', 'events': found, 'wallets': sessions.count()}


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def scan_v1_crypto_payments(self):
    outcomes = []
    for route in get_enabled_v1_routes():
        try:
            if route.protocol == 'circle_wallet':
                result = _scan_circle_usdc(route)
            elif route.protocol == 'bitcoin':
                result = _scan_bitcoin(route)
            elif route.protocol in {'tron_native', 'trc20'}:
                result = _scan_tron(route)
            elif route.protocol == 'solana_spl':
                result = _scan_solana_spl(route)
            elif route.protocol == 'solana_native':
                result = _scan_solana_native(route)
            elif route.protocol in {'evm_native', 'erc20'}:
                result = _scan_evm(route)
            else:
                raise RuntimeError(f'Unsupported v1 protocol: {route.protocol}')
            outcomes.append({'route': f'{route.asset}/{route.network}', **result})
        except Exception:
            logger.exception('v1 scan failed for %s/%s', route.asset, route.network)
            outcomes.append({'route': f'{route.asset}/{route.network}', 'status': 'error'})
    if any(row['status'] == 'error' for row in outcomes):
        raise self.retry(exc=RuntimeError('One or more v1 route scanners failed.'))
    return {'status': 'ok', 'routes': outcomes, 'expired': expire_v1_sessions()}


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def process_v1_sweep_queue(self):
    """Submit Circle and locally signed non-Circle treasury sweeps."""
    pending = list(CryptoPaymentV1Sweep.objects.filter(
        status=CryptoPaymentV1Sweep.STATUS_QUEUED,
        destination_type=CryptoPaymentV1Sweep.DEST_TREASURY,
    )
                   .select_related('transfer__route', 'transfer__payment').order_by('created_at')[:100])
    if not pending:
        return {'status': 'idle', 'count': 0}
    from uuid import NAMESPACE_URL, uuid5

    from api.crypto.circle_usdc import CircleUSDC

    submitted = 0
    for sweep in pending:
        payment = sweep.transfer.payment
        route = sweep.transfer.route
        if route.protocol != 'circle_wallet':
            try:
                from crypto_payments.v1_sweeps import submit_non_circle_sweep

                from django.db import transaction

                with transaction.atomic():
                    sweep = CryptoPaymentV1Sweep.objects.select_for_update().select_related(
                        'transfer__route', 'transfer__payment',
                    ).get(pk=sweep.pk)
                    if sweep.status != CryptoPaymentV1Sweep.STATUS_QUEUED:
                        continue
                    sweep.status = CryptoPaymentV1Sweep.STATUS_SUBMITTING
                    sweep.last_error = ''
                    sweep.save(update_fields=['status', 'last_error', 'updated_at'])
                submit_non_circle_sweep(sweep)
                submitted += 1
            except Exception as exc:
                logger.exception('v1 non-Circle sweep submission failed for sweep %s', sweep.pk)
                # Once a signed transaction has been persisted, keep it
                # submitted. Reconciliation can safely rebroadcast the exact
                # same bytes after a worker/network interruption.
                sweep.refresh_from_db()
                if sweep.status != CryptoPaymentV1Sweep.STATUS_SUBMITTED:
                    sweep.status = CryptoPaymentV1Sweep.STATUS_QUEUED
                sweep.last_error = str(exc)[:2000]
                sweep.save(update_fields=['status', 'last_error', 'updated_at'])
            continue
        if not payment or not payment.circle_wallet_id or not sweep.transfer.circle_token_id:
            sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
            sweep.last_error = 'Circle wallet or USDC token ID is missing for this sweep.'
            sweep.save(update_fields=['status', 'last_error', 'updated_at'])
            continue
        try:
            sweep.status = CryptoPaymentV1Sweep.STATUS_SUBMITTING
            sweep.last_error = ''
            sweep.save(update_fields=['status', 'last_error', 'updated_at'])
            from api.crypto.chain_config import normalize_chain
            chain_code = normalize_chain(route.network) or route.network.strip().upper()
            result = CircleUSDC(chain=chain_code).transfer_usdc(
                payment.circle_wallet_id,
                sweep.destination_address,
                sweep.transfer.amount,
                sweep.transfer.circle_token_id,
                str(uuid5(NAMESPACE_URL, f'flezpay:v1:sweep:{sweep.pk}')),
            )
            transaction_id = str(result.get('id') or '')
            if not transaction_id:
                raise RuntimeError('Circle did not return a sweep transaction ID.')
            sweep.provider_transaction_id = transaction_id
            sweep.status = CryptoPaymentV1Sweep.STATUS_SUBMITTED
            sweep.save(update_fields=['provider_transaction_id', 'status', 'updated_at'])
            submitted += 1
        except Exception as exc:
            logger.exception('Circle USDC sweep submission failed for sweep %s', sweep.pk)
            sweep.status = CryptoPaymentV1Sweep.STATUS_QUEUED
            sweep.last_error = str(exc)[:2000]
            sweep.save(update_fields=['status', 'last_error', 'updated_at'])
    return {'status': 'processed', 'submitted': submitted, 'count': len(pending)}


@shared_task
def reconcile_v1_circle_sweeps():
    """Track Circle provider sweeps and finalized non-Circle chain sweeps."""
    from api.crypto.circle_usdc import CircleUSDC

    pending = CryptoPaymentV1Sweep.objects.filter(
        status=CryptoPaymentV1Sweep.STATUS_SUBMITTED,
        provider_transaction_id__gt='',
        transfer__route__protocol='circle_wallet',
    ).select_related('transfer__route')[:100]
    updated = 0
    for sweep in pending:
        try:
            from api.crypto.chain_config import normalize_chain
            chain_code = normalize_chain(sweep.transfer.route.network) or sweep.transfer.route.network
            transaction = CircleUSDC(chain=chain_code).get_transaction(
                sweep.provider_transaction_id
            )
            state = str(transaction.get('state') or '').upper()
            if state == 'COMPLETE':
                from crypto_payments.v1_services import complete_v1_sweep

                complete_v1_sweep(sweep.pk, str(transaction.get('txHash') or ''))
            elif state in {'FAILED', 'DENIED', 'CANCELLED'}:
                sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
                sweep.last_error = str(transaction.get('errorReason') or state)[:2000]
                sweep.save(update_fields=['status', 'last_error', 'updated_at'])
            else:
                continue
            updated += 1
        except Exception:
            logger.exception('Could not reconcile Circle sweep %s', sweep.pk)
    non_circle = CryptoPaymentV1Sweep.objects.filter(
        status=CryptoPaymentV1Sweep.STATUS_SUBMITTED,
        provider_transaction_id__gt='',
        signed_transaction_encrypted__isnull=False,
    ).exclude(transfer__route__protocol='circle_wallet').select_related(
        'transfer__route', 'transfer__payment',
    )[:100]
    for sweep in non_circle:
        try:
            from crypto_payments.v1_sweeps import reconcile_non_circle_sweep

            result = reconcile_non_circle_sweep(sweep)
            if result in {'completed', 'advanced', 'failed'}:
                updated += 1
        except Exception as exc:
            logger.exception('Could not reconcile non-Circle sweep %s', sweep.pk)
            sweep.last_error = str(exc)[:2000]
            sweep.save(update_fields=['last_error', 'updated_at'])
    return {'updated': updated}


@shared_task
def expire_v1_crypto_payment_sessions():
    return {'expired': expire_v1_sessions()}
