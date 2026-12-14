"""BNB Smart Chain wallet derivation and testnet parameters for checkout v1."""

from api.crypto.evm_keys import derive_wallet as _derive_evm_wallet

TESTNET_CHAIN_ID = 97
TESTNET_RPC_URL = 'https://data-seed-prebsc-1-s1.bnbchain.org:8545'
TESTNET_EXPLORER_URL = 'https://testnet.bscscan.com'


def derive_wallet(mnemonic, index):
    """Derive the EVM-compatible BNB Smart Chain address for an HD index."""
    return _derive_evm_wallet(mnemonic, index)
