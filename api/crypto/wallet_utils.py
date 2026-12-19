"""Shared decoding helpers for encrypted treasury wallet fields and addresses."""

import ast
import hashlib

from api.external.encryption import Encryption

_BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def base58_encode(value: bytes) -> str:
    zeros = len(value) - len(value.lstrip(b"\0"))
    number = int.from_bytes(value, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = _BASE58_ALPHABET[remainder] + encoded
    return "1" * zeros + encoded


def base58check_encode(value: bytes) -> str:
    checksum = hashlib.sha256(hashlib.sha256(value).digest()).digest()[:4]
    return base58_encode(value + checksum)


def _ciphertext_bytes(value) -> bytes:
    """Read Fernet tokens from bytes and legacy TextField byte reprs."""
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


def decrypt_field(cipher: Encryption, value) -> str:
    result = cipher.decrypt(_ciphertext_bytes(value))
    if not result:
        raise ValueError("Stored wallet data could not be decrypted")
    return result
