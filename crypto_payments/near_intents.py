"""NEAR Intents 1Click mainnet quote and status client.

The official 1Click service is mainnet-only. Token IDs are resolved from its
live catalog so a stale or unavailable chain/token route fails closed.
"""

from decimal import Decimal
from datetime import datetime, timedelta, timezone

import requests
from django.core.cache import cache

from crypto_payments.config import NEAR_INTENTS_MAINNET_ENABLED, ONECLICK_API_KEY


ONECLICK_BASE_URL = 'https://1click.chaindefuser.com'
_SOURCE_BLOCKCHAINS = {
    'SOL': 'sol',
    'BSC': 'bnb',
    'ARB': 'arb',
    'TRON': 'tron',
}


class NearIntentsError(RuntimeError):
    """A safely reportable 1Click integration error."""


def _headers():
    headers = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    if ONECLICK_API_KEY:
        headers['X-API-Key'] = ONECLICK_API_KEY
    return headers


def _catalog():
    catalog = cache.get('near_intents_1click_tokens')
    if catalog is None:
        response = requests.get(f'{ONECLICK_BASE_URL}/v0/tokens', headers=_headers(), timeout=20)
        response.raise_for_status()
        payload = response.json()
        catalog = payload if isinstance(payload, list) else payload.get('tokens', payload.get('data', []))
        if not isinstance(catalog, list):
            raise NearIntentsError('NEAR Intents returned an invalid token catalog.')
        cache.set('near_intents_1click_tokens', catalog, 300)
    return catalog


def _asset_id(symbol, blockchain):
    expected_symbol = symbol.upper()
    candidates = [
        token for token in _catalog()
        if str(token.get('symbol', '')).upper() == expected_symbol
        and str(token.get('blockchain', '')).lower() == blockchain.lower()
        and token.get('assetId')
    ]
    if not candidates:
        raise NearIntentsError(
            f'NEAR Intents currently has no {expected_symbol} route on {blockchain}.'
        )
    # Multiple entries can exist for one symbol/network. Prefer the canonical
    # fungible-token listing and reject ambiguous candidates rather than guess.
    candidates.sort(key=lambda item: ('DEPRECATED' in str(item.get('symbol', '')).upper(), item['assetId']))
    best = candidates[0]
    if len(candidates) > 1 and candidates[0].get('assetId') == candidates[1].get('assetId'):
        raise NearIntentsError('NEAR Intents returned duplicate asset identifiers.')
    return best


def create_token_to_stellar_quote(*, asset_symbol, source_chain, amount, decimals, refund_to, recipient):
    """Create a committed EXACT_INPUT stablecoin→Stellar USDC quote on mainnet."""
    if not NEAR_INTENTS_MAINNET_ENABLED:
        raise NearIntentsError('NEAR Intents mainnet settlement is disabled by configuration.')
    source_blockchain = _SOURCE_BLOCKCHAINS.get(str(source_chain).upper())
    if not source_blockchain:
        raise NearIntentsError(f'NEAR Intents source chain is not configured: {source_chain}.')
    if not str(recipient).startswith('G'):
        raise NearIntentsError('The Stellar destination must be a public G-address.')
    amount = Decimal(str(amount))
    scale = Decimal(10) ** int(decimals)
    scaled_amount = amount * scale
    if scaled_amount != scaled_amount.to_integral_value():
        raise NearIntentsError('The settlement amount has more precision than the source token supports.')
    atomic_amount = int(scaled_amount)
    if amount <= 0 or atomic_amount <= 0:
        raise NearIntentsError('The settlement amount must be positive.')

    origin = _asset_id(asset_symbol, source_blockchain)
    destination = _asset_id('USDC', 'stellar')
    body = {
        'dry': False,
        'swapType': 'EXACT_INPUT',
        'depositType': 'ORIGIN_CHAIN',
        'originAsset': origin['assetId'],
        'destinationAsset': destination['assetId'],
        'amount': str(atomic_amount),
        'recipient': recipient,
        'recipientType': 'DESTINATION_CHAIN',
        'refundTo': refund_to,
        'refundType': 'ORIGIN_CHAIN',
        'deadline': (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
        'slippageTolerance': 50,
    }
    response = requests.post(
        f'{ONECLICK_BASE_URL}/v0/quote', json=body, headers=_headers(), timeout=30
    )
    if not response.ok:
        raise NearIntentsError(f'NEAR Intents quote failed ({response.status_code}).')
    payload = response.json()
    quote = payload.get('quote', payload)
    if not quote.get('depositAddress') or not quote.get('deadline'):
        raise NearIntentsError('NEAR Intents returned a quote without a deposit address or deadline.')
    if not payload.get('signature') or not payload.get('quoteRequest'):
        raise NearIntentsError('NEAR Intents response is missing its signed quote evidence.')
    return {
        'quote_id': str(quote.get('quoteId') or quote.get('id') or ''),
        'deposit_address': quote['depositAddress'],
        'deposit_memo': str(quote.get('depositMemo') or ''),
        'deadline': quote['deadline'],
        'amount_out': str(quote.get('amountOut') or ''),
        'amount_out_formatted': str(quote.get('amountOutFormatted') or ''),
        'origin_asset_id': origin['assetId'],
        'destination_asset_id': destination['assetId'],
        'quote_payload': payload,
    }


def create_usdt_to_stellar_quote(*, source_chain, amount, decimals, refund_to, recipient):
    return create_token_to_stellar_quote(
        asset_symbol='USDT', source_chain=source_chain, amount=amount,
        decimals=decimals, refund_to=refund_to, recipient=recipient,
    )


def get_quote_status(deposit_address, deposit_memo=''):
    if not NEAR_INTENTS_MAINNET_ENABLED:
        raise NearIntentsError('NEAR Intents mainnet settlement is disabled by configuration.')
    response = requests.get(
        f'{ONECLICK_BASE_URL}/v0/status',
        params={
            'depositAddress': deposit_address,
            **({'depositMemo': deposit_memo} if deposit_memo else {}),
        },
        headers=_headers(), timeout=20,
    )
    if not response.ok:
        raise NearIntentsError(f'NEAR Intents status lookup failed ({response.status_code}).')
    payload = response.json()
    return payload.get('status', payload)
