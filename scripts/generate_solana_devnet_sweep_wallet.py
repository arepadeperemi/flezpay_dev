#!/usr/bin/env python3
"""Generate a Solana keypair for a USDC SOL-DEVNET sweep destination.

The public address is printed for the FlezPay sweep-wallet form. The Solana
CLI-compatible 64-byte secret key is written to a private local JSON file.
Solana addresses are not network-specific; use this address only as the
SOL-DEVNET destination configured for the testnet route.
"""

import argparse
import json
import os
from pathlib import Path

from nacl.signing import SigningKey


BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def base58_encode(value: bytes) -> str:
    leading_zeroes = len(value) - len(value.lstrip(b"\0"))
    number = int.from_bytes(value, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = BASE58_ALPHABET[remainder] + encoded
    return "1" * leading_zeroes + encoded


def save_secret_key(path: Path, secret_key: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    file_descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as secret_file:
            json.dump(list(secret_key), secret_file)
            secret_file.write("\n")
            secret_file.flush()
            os.fsync(secret_file.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    path.chmod(0o600)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path.home() / ".config/flezpay/solana_devnet_sweep_keypair.json",
        help="private keypair file path (default: ~/.config/flezpay/solana_devnet_sweep_keypair.json)",
    )
    args = parser.parse_args()

    signing_key = SigningKey.generate()
    public_key = signing_key.verify_key.encode()
    # Solana CLI keypair files contain the 32-byte seed followed by the
    # 32-byte Ed25519 public key, encoded as a JSON byte array.
    secret_key = signing_key.encode() + public_key
    try:
        save_secret_key(args.output.expanduser(), secret_key)
    except FileExistsError:
        parser.error(f"Refusing to overwrite existing keypair file: {args.output}")

    print("Network: Solana Devnet (SOL-DEVNET)")
    print(f"Sweep address: {base58_encode(public_key)}")
    print(f"Private key file: {args.output.expanduser()}")
    print("Add only the sweep address to FlezPay. Keep the keypair file private and backed up securely.")


if __name__ == "__main__":
    main()
