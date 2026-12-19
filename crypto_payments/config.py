"""Minimal Circle USDC configuration shared by v1 checkout and admin."""
from django.conf import settings
from api.crypto.chain_config import chain_environment, normalize_chain

CRYPTO_PAYMENT_FINALITY_BLOCKS = int(getattr(settings, 'CRYPTO_PAYMENT_FINALITY_BLOCKS', 12))
CIRCLE_USDC_CHAIN_IDS = {
    'MATIC': 137, 'MATIC-AMOY': 80002,
    'ARB': 42161, 'ARB-SEPOLIA': 421614,
    'AVAX': 43114, 'AVAX-FUJI': 43113,
    'BASE': 8453, 'BASE-SEPOLIA': 84532,
    'SOL': None, 'SOL-DEVNET': None,
}

def get_circle_usdc_config(network: str) -> dict:
    """Return a contract-free USDC checkout route backed by Circle Wallets."""
    code = normalize_chain(network) or str(network or '').strip().upper()
    environment = chain_environment(code)
    if not environment or code not in CIRCLE_USDC_CHAIN_IDS:
        raise ValueError(f'Circle USDC checkout is not supported on {network or "the requested chain"}.')
    return {
        'network': code,
        'type': 'circle_wallet',
        'provider': 'circle',
        'environment': environment,
        'chain_id': CIRCLE_USDC_CHAIN_IDS[code],
        'rpc_url': '',
        'finality_blocks': CRYPTO_PAYMENT_FINALITY_BLOCKS,
        'explorer_url': '',
        'token': {'address': '', 'decimals': 6, 'symbol': 'USDC', 'enabled': True},
    }
