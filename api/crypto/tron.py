"""TRON wallet derivation through TronPy, with Nile selected for testnet."""

from tronpy import Tron

TESTNET_NETWORK = "nile"
TESTNET_RPC_URL = "https://nile.trongrid.io"


def derive_wallet(mnemonic, index, *, testnet=True):
    """Return (private key bytes, Base58Check address, derivation path)."""
    network = TESTNET_NETWORK if testnet else "mainnet"
    client = Tron(network=network)
    path = f"m/44'/195'/0'/0/{index}"
    generated = client.generate_address_from_mnemonic(
        mnemonic, account_path=path
    )
    return (
        bytes.fromhex(generated["private_key"]),
        generated["base58check_address"],
        path,
    )
