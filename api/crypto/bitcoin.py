"""Bitcoin key derivation helpers used by V1 checkout payment sessions."""
def derive_v1_wallet(mnemonic, index, *, testnet):
    """Derive a Bitcoin BIP84 address and private key locally for checkout v1."""
    from api.crypto.bitcoin_keys import derive_wallet

    return derive_wallet(mnemonic, index, testnet=testnet)
