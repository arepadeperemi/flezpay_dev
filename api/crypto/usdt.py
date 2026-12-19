"""USDT wallet generation across EVM, Solana SPL, and TRON networks."""

from Crypto.Hash import keccak
from django.db import transaction
from eth_account import Account
from eth_keys import keys

from api.crypto.wallet_generation import (
    _base58_encode,
    _base58check_encode,
    _decrypt_field,
    _generate_evm_keypair,
)
from api.crypto.chain_config import SUPPORTED_ASSET_CHAINS, normalize_chain
from api.external.encryption import Encryption
from api.models import CryptoLedger, UserSecure


def generate_solana_wallet(chain="SOL"):
    """Create a Solana keypair and its USDT-associated token account."""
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
    """Create a secp256k1 keypair and Base58Check address for Tron USDT."""
    account = Account.create()
    public_key = keys.PrivateKey(account.key).public_key.to_bytes()
    account_hash = keccak.new(digest_bits=256, data=public_key).digest()
    tron_payload = b"\x41" + account_hash[-20:]
    address = _base58check_encode(tron_payload)
    return account.key.hex(), address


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


def generate_wallet(user_id, chain: str) -> dict:
    """Create or retrieve an encrypted USDT wallet for a supported chain."""
    normalized_chain = normalize_chain(chain)
    generator = _CHAIN_GENERATORS.get(normalized_chain)
    if normalized_chain not in SUPPORTED_ASSET_CHAINS["USDT"] or generator is None:
        raise ValueError("USDT is not supported on the requested network")

    cipher = Encryption()
    with transaction.atomic():
        user = UserSecure.objects.select_for_update().get(user_id=user_id)
        wallet = CryptoLedger.objects.filter(
            user=user,
            asset="USDT",
            asset_chain=normalized_chain,
        ).first()

        if wallet:
            # Refuse to return an address if either encrypted field is invalid.
            _decrypt_field(cipher, wallet.private_key)
            address = _decrypt_field(cipher, wallet.public_key)
        else:
            if normalized_chain in {"SOL", "SOL-DEVNET"}:
                secret, address = generator(normalized_chain)
            else:
                secret, address = generator()
            CryptoLedger.objects.create(
                user=user,
                asset="USDT",
                asset_chain=normalized_chain,
                private_key=cipher.encrypt(secret),
                public_key=cipher.encrypt(address),
                balance=0,
            )

    return {
        "wallet": address,
        "address": address,
        "asset": "USDT",
        "chain": normalized_chain,
    }
