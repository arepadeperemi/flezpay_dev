#!/usr/bin/env python3
"""Generate testnet sweep destinations for the configured USDC networks.

Public addresses are printed for the FlezPay admin sweep-wallet form. Private
keys are written only to a local JSON file with owner-only permissions.
"""

import argparse
import json
import os
from pathlib import Path

from eth_account import Account
from stellar_sdk import Keypair


NETWORKS = (
    "MATIC-AMOY",
    "ARB-SEPOLIA",
    "AVAX-FUJI",
    "BASE-SEPOLIA",
    "STELLAR-TESTNET",
)


def generate_wallets() -> dict:
    wallets = {}
    for network in NETWORKS:
        if network == "STELLAR-TESTNET":
            keypair = Keypair.random()
            wallets[network] = {
                "address": keypair.public_key,
                "secret_key": keypair.secret,
                "key_format": "Stellar secret seed",
            }
        else:
            account = Account.create()
            wallets[network] = {
                "address": account.address,
                "secret_key": account.key.hex(),
                "key_format": "EVM private key hex",
            }
    return wallets


def write_private_file(path: Path, wallets: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump({"network": "testnet", "asset": "USDC", "wallets": wallets}, output, indent=2)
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
        default=Path.home() / ".config/flezpay/usdc_testnet_sweep_wallets.json",
        help="private key file path (default: ~/.config/flezpay/usdc_testnet_sweep_wallets.json)",
    )
    args = parser.parse_args()

    wallets = generate_wallets()
    output_path = args.output.expanduser()
    try:
        write_private_file(output_path, wallets)
    except FileExistsError:
        parser.error(f"Refusing to overwrite existing key file: {output_path}")

    print("USDC testnet sweep addresses:")
    for network, wallet in wallets.items():
        print(f"{network}: {wallet['address']}")
    print(f"\nPrivate keys saved with owner-only permissions: {output_path}")
    print("Add only the public addresses in FlezPay; never paste the private keys there.")
    print("Activate the Stellar testnet account and establish its USDC trustline before using it.")


if __name__ == "__main__":
    main()
