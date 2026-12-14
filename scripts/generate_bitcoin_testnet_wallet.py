#!/usr/bin/env python3
"""Generate a standalone Bitcoin testnet BIP-84 wallet for local testing."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.crypto.bitcoin_keys import derive_wallet, generate_mnemonic, private_key_to_wif


def generate_testnet_wallet():
    mnemonic = generate_mnemonic(strength=128)
    private_key, address, path = derive_wallet(mnemonic, index=0, testnet=True)
    return {
        "address": address,
        "mnemonic": mnemonic,
        "private_key_wif": private_key_to_wif(private_key, testnet=True),
        "derivation_path": path,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--show-secrets",
        action="store_true",
        help="print the recovery phrase and private WIF to this terminal",
    )
    args = parser.parse_args()
    if not args.show_secrets:
        parser.error(
            "wallet secrets must be retained to control the generated address; "
            "rerun with --show-secrets"
        )

    wallet = generate_testnet_wallet()
    print("Network: Bitcoin testnet")
    print(f"Address: {wallet['address']}")
    print(f"Derivation path: {wallet['derivation_path']}")
    print("\nKeep these recovery details private and backed up securely:")
    print(f"Mnemonic: {wallet['mnemonic']}")
    print(f"Private key (WIF): {wallet['private_key_wif']}")


if __name__ == "__main__":
    main()
