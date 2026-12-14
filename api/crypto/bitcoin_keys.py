"""Minimal BIP-84 Bitcoin key derivation without the optional bip_utils imports."""

import hashlib

from Crypto.Hash import RIPEMD160
from eth_account import Account
from eth_keys import keys
from mnemonic import Mnemonic


BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def generate_mnemonic(strength=128):
    """Generate a cryptographically random English BIP-39 mnemonic."""
    return Mnemonic("english").generate(strength=strength)


def derive_wallet(mnemonic, index=0, *, testnet=True):
    """Return (private key bytes, native SegWit address, BIP-84 path)."""
    coin_type = 1 if testnet else 0
    path = f"m/84'/{coin_type}'/0'/0/{index}"
    Account.enable_unaudited_hdwallet_features()
    account = Account.from_mnemonic(mnemonic, account_path=path)
    private_key = bytes(account.key)
    public_key = keys.PrivateKey(private_key).public_key.to_compressed_bytes()
    hrp = "tb" if testnet else "bc"
    return private_key, _p2wpkh_address(public_key, hrp), path


def private_key_to_wif(private_key, *, testnet=True):
    """Encode a compressed Bitcoin private key as WIF."""
    version = b"\xef" if testnet else b"\x80"
    return _base58check(version + private_key + b"\x01")


def _hash160(data):
    return RIPEMD160.new(hashlib.sha256(data).digest()).digest()


def _p2wpkh_address(public_key, hrp):
    witness_program = _hash160(public_key)
    data = [0] + _convert_bits(witness_program)
    expanded_hrp = [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]
    polymod = _bech32_polymod(expanded_hrp + data + [0] * 6) ^ 1
    checksum = [(polymod >> (5 * (5 - index))) & 31 for index in range(6)]
    return hrp + "1" + "".join(BECH32_CHARSET[value] for value in data + checksum)


def _convert_bits(data, from_bits=8, to_bits=5):
    accumulator = 0
    bit_count = 0
    converted = []
    max_value = (1 << to_bits) - 1
    max_accumulator = (1 << (from_bits + to_bits - 1)) - 1
    for value in data:
        if value < 0 or value >> from_bits:
            raise ValueError("Input value exceeds the source bit width.")
        accumulator = ((accumulator << from_bits) | value) & max_accumulator
        bit_count += from_bits
        while bit_count >= to_bits:
            bit_count -= to_bits
            converted.append((accumulator >> bit_count) & max_value)
    if bit_count:
        converted.append((accumulator << (to_bits - bit_count)) & max_value)
    return converted


def _bech32_polymod(values):
    generators = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = ((checksum & 0x1FFFFFF) << 5) ^ value
        for index, generator in enumerate(generators):
            if (top >> index) & 1:
                checksum ^= generator
    return checksum


def _base58check(data):
    checksum = hashlib.sha256(hashlib.sha256(data).digest()).digest()[:4]
    payload = data + checksum
    value = int.from_bytes(payload, "big")
    encoded = ""
    while value:
        value, remainder = divmod(value, 58)
        encoded = BASE58_ALPHABET[remainder] + encoded
    leading_zeroes = len(payload) - len(payload.lstrip(b"\0"))
    return ("1" * leading_zeroes) + (encoded or "1")
