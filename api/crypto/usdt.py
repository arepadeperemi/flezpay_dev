"""Ephemeral USDT test keypair helpers; these functions do not persist wallets."""

from Crypto.Hash import keccak
from eth_account import Account
from eth_keys import keys

from api.crypto.wallet_utils import base58_encode, base58check_encode


def _generate_evm_keypair():
    account = Account.create()
    return account.key.hex(), account.address


def generate_solana_wallet(chain="SOL"):
    """Create an ephemeral Solana test or mainnet keypair."""
    from api.crypto.solana import generate_keypair

    private_key, address, _owner = generate_keypair(testnet=chain == "SOL-DEVNET")
    return private_key, address


def _generate_base_wallet():
    from api.crypto.base import generate_keypair

    return generate_keypair()


def _generate_polygon_wallet():
    from api.crypto.polygon import generate_keypair

    return generate_keypair()


def generate_tron_wallet():
    """Create an ephemeral secp256k1 keypair and TRON Base58Check address."""
    account = Account.create()
    public_key = keys.PrivateKey(account.key).public_key.to_bytes()
    account_hash = keccak.new(digest_bits=256, data=public_key).digest()
    return account.key.hex(), base58check_encode(b"\x41" + account_hash[-20:])


_CHAIN_GENERATORS = {
    "SOL": generate_solana_wallet,
    "SOL-DEVNET": generate_solana_wallet,
    "BASE": _generate_base_wallet,
    "BASE-SEPOLIA": _generate_base_wallet,
    "MATIC": _generate_polygon_wallet,
    "MATIC-AMOY": _generate_polygon_wallet,
    "BSC": _generate_evm_keypair,
    "ARB": _generate_evm_keypair,
    "TRON": generate_tron_wallet,
}

__all__ = ["_CHAIN_GENERATORS", "base58_encode", "base58check_encode"]
