"""Scheduled verification tasks for explicitly enabled EVM checkout routes."""

import logging
from collections import defaultdict

import requests
from celery import shared_task

from crypto_payments.config import get_enabled_evm_routes, TRANSFER_EVENT_TOPIC
from crypto_payments.evm_logs import decode_transfer_log
from crypto_payments.models import CryptoPaymentIndexerState
from crypto_payments.services import process_transfer_event, update_last_processed_block

logger = logging.getLogger('crypto_payments.tasks')


@shared_task(bind=True, max_retries=3, default_retry_delay=20)
def scan_finalized_evm_transfers(self):
    """Scan every allowlisted EVM network/token route at its own finality depth."""
    routes_by_network = defaultdict(list)
    for route in get_enabled_evm_routes():
        routes_by_network[route['network']].append(route)
    if not routes_by_network:
        return {'status': 'disabled', 'networks': 0}

    outcomes = []
    for network, routes in routes_by_network.items():
        try:
            route = routes[0]

            def rpc(method, params):
                response = requests.post(
                    route['rpc_url'],
                    json={'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1},
                    timeout=20,
                )
                response.raise_for_status()
                data = response.json()
                if data.get('error') or 'result' not in data:
                    raise RuntimeError(f'{network} RPC returned an invalid {method} response')
                return data['result']

            chain_id = int(rpc('eth_chainId', []), 16)
            if chain_id != route['chain_id']:
                raise RuntimeError(f'{network} RPC chain ID does not match its configured chain ID')
            latest = int(rpc('eth_blockNumber', []), 16)
            finalized_head = latest - route['finality_blocks']
            if finalized_head < 0:
                outcomes.append({'network': network, 'status': 'waiting_for_finality'})
                continue

            cursor, _ = CryptoPaymentIndexerState.objects.get_or_create(
                network=network,
                defaults={'last_processed_block': max(0, finalized_head - 2000)},
            )
            start = cursor.last_processed_block + 1
            if start > finalized_head:
                outcomes.append({'network': network, 'status': 'caught_up', 'finalized_head': finalized_head})
                continue
            end = min(start + 1999, finalized_head)
            contract_routes = {
                item['token']['address'].lower(): item
                for item in routes
            }
            logs = rpc('eth_getLogs', [{
                'fromBlock': hex(start),
                'toBlock': hex(end),
                'address': list(contract_routes),
                'topics': [TRANSFER_EVENT_TOPIC],
            }])
            if not isinstance(logs, list):
                raise RuntimeError(f'{network} RPC returned malformed transfer logs')

            for log in logs:
                decoded = decode_transfer_log(log)
                if not decoded:
                    continue
                transfer_route = contract_routes.get(str(log.get('address') or '').lower())
                if not transfer_route:
                    logger.warning('Ignoring log from an unconfigured token contract on %s', network)
                    continue
                process_transfer_event(
                    chain_id=chain_id,
                    network=network,
                    token=transfer_route['token']['symbol'],
                    decimals=transfer_route['token']['decimals'],
                    finality_verified=True,
                    strict=True,
                    **decoded,
                )
            update_last_processed_block(end, network)
            outcomes.append({
                'network': network, 'status': 'scanned',
                'from_block': start, 'to_block': end, 'events': len(logs),
            })
        except Exception as exc:
            logger.exception('Finalized transfer scan failed for network %s', network)
            outcomes.append({'network': network, 'status': 'error'})
    if any(result['status'] == 'error' for result in outcomes):
        raise self.retry(exc=RuntimeError('One or more enabled EVM network scans failed.'))
    return {'status': 'ok', 'networks': len(outcomes), 'results': outcomes}
