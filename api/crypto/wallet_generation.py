"""Generate encrypted, self-custody deposit wallet keys for supported chains."""

import ast
import hashlib

from django.db import transaction
from eth_account import Account

from api.external.encryption import Encryption
from api.models import CryptoLedger, UserSecure
from api.crypto.chain_config import (
    ASSET_CHAINS,
    SUPPORTED_ASSET_CHAINS,
    normalize_chain,
)


_BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_SUPPORTED_ASSET_CHAINS = SUPPORTED_ASSET_CHAINS


def _base58_encode(value: bytes) -> str:
    """Encode raw bytes using the Bitcoin/Solana base58 alphabet."""
    zeros = len(value) - len(value.lstrip(b"\0"))
    number = int.from_bytes(value, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = _BASE58_ALPHABET[remainder] + encoded
    return "1" * zeros + encoded


def _base58check_encode(value: bytes) -> str:
    checksum = hashlib.sha256(hashlib.sha256(value).digest()).digest()[:4]
    return _base58_encode(value + checksum)


def _generate_evm_keypair():
    account = Account.create()
    return account.key.hex(), account.address


def _ciphertext_bytes(value) -> bytes:
    """Read Fernet tokens from byte fields and legacy TextField byte reprs."""
    if isinstance(value, bytes):
        if value.startswith((b"b'", b'b"')):
            try:
                parsed = ast.literal_eval(value.decode("ascii"))
                if isinstance(parsed, bytes):
                    return parsed
            except (ValueError, SyntaxError, UnicodeDecodeError):
                pass
        return value
    if not isinstance(value, str):
        raise ValueError("Stored encrypted value is invalid")
    if value.startswith(("b'", 'b"')):
        try:
            parsed = ast.literal_eval(value)
            if isinstance(parsed, bytes):
                return parsed
        except (ValueError, SyntaxError):
            pass
    return value.encode("ascii")


def _decrypt_field(cipher: Encryption, value) -> str:
    result = cipher.decrypt(_ciphertext_bytes(value))
    if not result:
        raise ValueError("Stored wallet data could not be decrypted")
    return result


def generate_wallet(user_id, asset: str, chain: str) -> dict:
    """Create or return an encrypted wallet for a supported asset and chain.

    The user's row is locked while checking and creating the ledger entry so
    concurrent requests cannot create duplicate addresses for the same pair.
    Secret material and the public address are both encrypted at rest using the
    same Fernet key configured for Circle wallet metadata.
    """
    normalized_asset = str(asset or "").strip().upper()
    normalized_chain = normalize_chain(chain)
    if normalized_asset not in _SUPPORTED_ASSET_CHAINS or normalized_chain not in _SUPPORTED_ASSET_CHAINS[normalized_asset]:
        raise ValueError("Unsupported asset and network combination")

    circle_network = ASSET_CHAINS[normalized_asset][normalized_chain]["circle_network"]
    if circle_network:
        from api.crypto.circle_usdc import CircleUSDC

        wallet = CircleUSDC(chain=circle_network).generate_wallet(
            user_id, asset=normalized_asset, chain=circle_network
        )
        return {
            "wallet": wallet["address"],
            "address": wallet["address"],
            "asset": normalized_asset,
            "chain": wallet["blockchain"],
        }

    if normalized_asset == "USDT":
        from api.crypto.usdt import generate_wallet as generate_usdt_wallet

        return generate_usdt_wallet(user_id, normalized_chain)

    cipher = Encryption()
    with transaction.atomic():
        user = UserSecure.objects.select_for_update().get(user_id=user_id)
        wallet = CryptoLedger.objects.filter(
            user=user,
            asset=normalized_asset,
            asset_chain=normalized_chain,
        ).first()

        if wallet:
            # Fail closed if either encrypted field is damaged or the key is wrong.
            _decrypt_field(cipher, wallet.private_key)
            address = _decrypt_field(cipher, wallet.public_key)
            return {
                "wallet": address,
                "address": address,
                "asset": normalized_asset,
                "chain": normalized_chain,
            }

        if normalized_chain == "STELLAR":
            from stellar_sdk import Keypair

            keypair = Keypair.random()
            secret, address = keypair.secret, keypair.public_key
        else:
            secret, address = _generate_evm_keypair()

        CryptoLedger.objects.create(
            user=user,
            asset=normalized_asset,
            asset_chain=normalized_chain,
            private_key=cipher.encrypt(secret),
            public_key=cipher.encrypt(address),
            balance=0,
        )

    return {
        "wallet": address,
        "address": address,
        "asset": normalized_asset,
        "chain": normalized_chain,
    }
