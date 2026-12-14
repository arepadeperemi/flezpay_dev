"""Base wallet derivation and Base Sepolia parameters for checkout v1."""

from api.crypto.evm_keys import derive_wallet as _derive_evm_wallet

TESTNET_CHAIN_ID = 84532
TESTNET_RPC_URL = 'https://base-sepolia.drpc.org'
TESTNET_EXPLORER_URL = 'https://sepolia.basescan.org'


def derive_wallet(mnemonic, index):
    """Derive the EVM-compatible Base address for an HD index."""
    return _derive_evm_wallet(mnemonic, index)
