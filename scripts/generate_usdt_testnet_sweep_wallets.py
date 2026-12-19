#!/usr/bin/env python3
"""Generate separate Base Sepolia, Polygon Amoy, and Solana Devnet sweep wallets.

Public addresses are printed for the FlezPay Crypto Ledger Sweep Wallet admin.
Private keys are written to an owner-only, gitignored local JSON file.
"""

import argparse
import json
import os
from pathlib import Path

from eth_account import Account
from nacl.signing import SigningKey


ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def base58_encode(value: bytes) -> str:
    zeros = len(value) - len(value.lstrip(b"\0"))
    number = int.from_bytes(value, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = ALPHABET[remainder] + encoded
    return "1" * zeros + encoded


def generate_wallets() -> dict:
    wallets = {}
    for network in ("BASE-SEPOLIA", "MATIC-AMOY"):
        account = Account.create()
        wallets[network] = {
            "address": account.address,
            "private_key": account.key.hex(),
            "key_format": "EVM private key hex",
        }

    solana_key = SigningKey.generate()
    solana_public_key = solana_key.verify_key.encode()
    wallets["SOL-DEVNET"] = {
        "address": base58_encode(solana_public_key),
        "owner_public_key": base58_encode(solana_public_key),
        "private_key": list(solana_key.encode() + solana_public_key),
        "key_format": "Solana CLI 64-byte JSON keypair",
    }
    return wallets


def save_private_wallets(path: Path, wallets: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump({"network": "testnet", "asset": "USDT", "wallets": wallets}, output, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    path.chmod(0o600)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("keys/usdt_testnet_sweep_wallets.json"),
        help="Owner-only private-key file (default: keys/usdt_testnet_sweep_wallets.json)",
    )
    args = parser.parse_args()
    output = args.output.expanduser().resolve()
    wallets = generate_wallets()
    try:
        save_private_wallets(output, wallets)
    except FileExistsError:
        parser.error(f"Refusing to overwrite existing key file: {output}")

    print("USDT testnet sweep wallet addresses:")
    for network, wallet in wallets.items():
        print(f"{network}: {wallet['address']}")
    print(f"Private keys saved with mode 0600: {output}")
    print("Register only the public addresses in FlezPay's sweep-wallet admin.")
    print("For Solana SPL, FlezPay derives the mint-specific associated token account from this owner address.")


if __name__ == "__main__":
    main()
