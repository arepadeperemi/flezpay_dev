#!/usr/bin/env python3
"""Create and encrypt the v1 deposit-wallet BIP-39 seed in the project .env."""

import argparse
import os
import sys
import tempfile
from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from mnemonic import Mnemonic


REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = REPO_ROOT / ".env"
SEED_NAME = "CRYPTO_PAYMENT_V1_HD_WALLET_SEED"
sys.path.insert(0, str(REPO_ROOT))


def _existing_seed():
    file_value = (dotenv_values(ENV_PATH).get(SEED_NAME) or "").strip()
    process_value = (os.environ.get(SEED_NAME) or "").strip()
    for value in (file_value, process_value):
        if value and not value.startswith("REPLACE_"):
            raise RuntimeError(
                f"{SEED_NAME} is already set. This script will not replace an existing wallet seed."
            )


def _write_env_seed(encrypted_seed):
    existing = ENV_PATH.read_text() if ENV_PATH.exists() else ""
    lines = existing.splitlines()
    matches = [i for i, line in enumerate(lines) if line.partition("=")[0].strip() == SEED_NAME]
    if len(matches) > 1:
        raise RuntimeError(f".env contains more than one {SEED_NAME} entry; remove duplicates first.")

    assignment = f"{SEED_NAME}={encrypted_seed}"
    if matches:
        lines[matches[0]] = assignment
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("# Fernet-encrypted BIP-39 seed for v1 deposit wallet derivation.")
        lines.append(assignment)
    contents = "\n".join(lines) + "\n"

    file_descriptor, temporary_name = tempfile.mkstemp(prefix=".env.seed.", dir=REPO_ROOT)
    try:
        os.fchmod(file_descriptor, 0o600)
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temporary_file:
            temporary_file.write(contents)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_name, ENV_PATH)
        os.chmod(ENV_PATH, 0o600)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--show-recovery-phrase",
        action="store_true",
        help="print the generated mnemonic once so it can be backed up offline",
    )
    args = parser.parse_args()

    _existing_seed()
    load_dotenv(ENV_PATH, override=False)

    from api.external.encryption import Encryption

    cipher = Encryption()
    mnemonic = Mnemonic("english").generate(strength=256)
    encrypted_seed = cipher.encrypt(mnemonic).decode("ascii")
    _write_env_seed(encrypted_seed)

    print(f"Wrote encrypted {SEED_NAME} to {ENV_PATH}")
    print("The .env file was set to owner-only permissions (0600).")
    if args.show_recovery_phrase:
        print("\nBack up this recovery phrase offline; never commit or send it:\n")
        print(mnemonic)
    else:
        print("Back up the recovery phrase securely. Use --show-recovery-phrase to print it once.")


if __name__ == "__main__":
    main()
