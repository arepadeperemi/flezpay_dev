"""Chain registry and shared configuration for crypto checkout and settlement."""
from django.conf import settings
import re

CCTP_CHAIN_CONFIG: dict = getattr(settings, 'CCTP_CHAIN_CONFIG', {})
NEAR_INTENTS_SOURCE_RPC_URLS: dict = getattr(settings, 'NEAR_INTENTS_SOURCE_RPC_URLS', {})
CRYPTO_PAYMENT_ENABLED_CHAINS: list = getattr(settings, 'CRYPTO_PAYMENT_ENABLED_CHAINS', [])
CRYPTO_PAYMENT_CHAINS: dict = getattr(settings, 'CRYPTO_PAYMENT_CHAINS', {})
CRYPTO_PAYMENT_DEFAULT_NETWORK: str = getattr(settings, 'CRYPTO_PAYMENT_DEFAULT_NETWORK', '')
CRYPTO_PAYMENT_FINALITY_BLOCKS: int = int(getattr(settings, 'CRYPTO_PAYMENT_FINALITY_BLOCKS', 12))
CRYPTO_PAYMENT_EXPIRY_MINUTES: int = int(getattr(settings, 'CRYPTO_PAYMENT_EXPIRY_MINUTES', 15))

TRANSFER_EVENT_TOPIC = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'


def get_evm_token_config(network: str, asset: str) -> dict:
    """Return a validated EVM route config, or raise when it is incomplete/disabled."""
    network = str(network or '').strip()
    asset = str(asset or '').strip().upper()
    chain = CRYPTO_PAYMENT_CHAINS.get(network)
    if not isinstance(chain, dict) or chain.get('type') != 'evm':
        raise ValueError(f'No EVM checkout adapter is configured for {network or "the requested chain"}.')
    if not isinstance(CRYPTO_PAYMENT_ENABLED_CHAINS, (list, tuple, set)) or network not in CRYPTO_PAYMENT_ENABLED_CHAINS or chain.get('enabled') is not True:
        raise ValueError(f'Checkout is disabled for {network}.')
    rpc_url = str(chain.get('rpc_url') or '').strip()
    chain_id = chain.get('chain_id')
    tokens = chain.get('tokens')
    if not isinstance(tokens, dict):
        raise ValueError(f'{network} has no valid token configuration.')
    token = tokens.get(asset)
    if not rpc_url or rpc_url.startswith('REPLACE_') or not chain_id:
        raise ValueError(f'{network} is missing its RPC URL or chain ID.')
    if not isinstance(token, dict) or token.get('enabled') is not True:
        raise ValueError(f'{asset} checkout is not enabled on {network}.')
    address = str(token.get('address') or '').strip()
    if not re.fullmatch(r'0x[a-fA-F0-9]{40}', address):
        raise ValueError(f'{asset} token contract is missing or invalid for {network}.')
    try:
        decimals = int(token.get('decimals'))
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{asset} token decimals are missing for {network}.') from exc
    if decimals < 0 or decimals > 36:
        raise ValueError(f'{asset} token decimals are invalid for {network}.')
    try:
        finality_blocks = int(chain.get('finality_blocks', CRYPTO_PAYMENT_FINALITY_BLOCKS))
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{network} finality depth is invalid.') from exc
    if finality_blocks < 1:
        raise ValueError(f'{network} finality depth must be positive.')
    return {
        **chain,
        'network': network,
        'chain_id': int(chain_id),
        'rpc_url': rpc_url,
        'finality_blocks': finality_blocks,
        'token': {**token, 'address': address.lower(), 'decimals': decimals, 'symbol': asset},
    }


def is_checkout_chain_enabled(network: str, asset: str | None = None) -> bool:
    """Whether a chain (and optionally asset) is explicitly enabled and configured."""
    try:
        if asset:
            get_evm_token_config(network, asset)
            return True
        if not isinstance(CRYPTO_PAYMENT_ENABLED_CHAINS, (list, tuple, set)):
            return False
        chain = CRYPTO_PAYMENT_CHAINS.get(str(network or '').strip(), {})
        return bool(
            network in CRYPTO_PAYMENT_ENABLED_CHAINS
            and isinstance(chain, dict)
            and chain.get('enabled') is True
            and chain.get('type') == 'evm'
            and chain.get('rpc_url')
            and chain.get('chain_id')
        )
    except (ValueError, TypeError):
        return False


def get_enabled_evm_routes() -> list[dict]:
    """List configured enabled network/token pairs for the EVM log scanner."""
    routes = []
    for network, chain in CRYPTO_PAYMENT_CHAINS.items():
        if not isinstance(chain, dict) or chain.get('type') != 'evm':
            continue
        for asset in (chain.get('tokens') or {}):
            try:
                route = get_evm_token_config(network, asset)
            except (ValueError, TypeError):
                continue
            routes.append(route)
    return routes

# ── Cross-chain CCTP settlement ─────────────────────────────────────────────
CCTP_ATTESTATION_API_TESTNET: str = getattr(
    settings, 'CCTP_ATTESTATION_API_TESTNET', 'https://iris-api-sandbox.circle.com'
)
STELLAR_RPC_URL: str = getattr(settings, 'STELLAR_RPC_URL', 'https://soroban-testnet.stellar.org')
STELLAR_SETTLEMENT_ADDRESS: str = getattr(settings, 'USDC_STELLAR_TESTNET_ADDRESS', '')
STELLAR_SETTLEMENT_SECRET: str = getattr(settings, 'USDC_STELLAR_TESTNET_SECRET', '')
STELLAR_USDC_ISSUER: str = getattr(settings, 'USDC_STELLAR_TESTNET_ISSUER', '')
STELLAR_CCTP_FORWARDER: str = getattr(
    settings, 'USDC_STELLAR_TESTNET_CCTP_FORWARDER_ADDRESS', ''
)

# ── Mainnet settlement destinations (guarded until the destination is ready) ──
CIRCLE_CCTP_WALLET_TESTNET_ENABLED: bool = getattr(settings, 'CIRCLE_CCTP_WALLET_TESTNET_ENABLED', False)
CIRCLE_CCTP_WALLET_MAINNET_ENABLED: bool = getattr(settings, 'CIRCLE_CCTP_WALLET_MAINNET_ENABLED', False)
NEAR_INTENTS_MAINNET_ENABLED: bool = getattr(settings, 'NEAR_INTENTS_MAINNET_ENABLED', False)
ONECLICK_API_KEY: str = getattr(settings, 'ONECLICK_API_KEY', '')
CCTP_ATTESTATION_API_MAINNET: str = getattr(
    settings, 'CCTP_ATTESTATION_API_MAINNET', 'https://iris-api.circle.com'
)
STELLAR_MAINNET_ADDRESS: str = getattr(settings, 'USDC_STELLAR_MAINNET_ADDRESS', '')
STELLAR_MAINNET_SECRET: str = getattr(settings, 'USDC_STELLAR_MAINNET_SECRET', '')
STELLAR_MAINNET_ISSUER: str = getattr(settings, 'USDC_STELLAR_MAINNET_ISSUER', '')
STELLAR_MAINNET_CCTP_FORWARDER: str = getattr(
    settings, 'USDC_STELLAR_MAINNET_CCTP_FORWARDER_ADDRESS', ''
)
STELLAR_MAINNET_RPC_URL: str = getattr(settings, 'STELLAR_MAINNET_RPC_URL', '')
STELLAR_MAINNET_HORIZON_URL: str = getattr(settings, 'STELLAR_MAINNET_HORIZON_URL', '')


def explorer_tx_url(tx_hash: str, network: str | None = None) -> str:
    """Return an explorer URL for an EVM transaction, if configured."""
    chain = CRYPTO_PAYMENT_CHAINS.get(str(network or ''), {})
    base = str(chain.get('explorer_url') or '').rstrip('/')
    return f'{base}/tx/{tx_hash}' if base else ''
