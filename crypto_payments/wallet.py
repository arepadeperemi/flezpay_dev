"""
EVM HD Wallet Service.

Derives unique EVM deposit addresses from a BIP-44 HD wallet.
The master seed NEVER leaves the server.

Architecture:
    CRYPTO_PAYMENT_EVM_HD_WALLET_SEED (env, Fernet-encrypted) → BIP-39 mnemonic
        → BIP-44 derivation path m/44'/60'/0'/0/{index}
        → EVM-compatible deposit address
"""
import os
from typing import Tuple

from django.db import transaction
# pyrefly: ignore [missing-import]
from eth_account import Account

from api.external.encryption import Encryption

# Enable eth_account HD wallet support
Account.enable_unaudited_hdwallet_features()

_cipher = Encryption()

# BIP-44 base path for Ethereum/EVM
_BASE_PATH = "m/44'/60'/0'/0"


def _load_or_create_seed() -> str:
    """
    Load the HD wallet mnemonic from CRYPTO_PAYMENT_EVM_HD_WALLET_SEED (Fernet-encrypted).
    Missing or undecryptable seed configuration fails closed. Generating a new
    seed at runtime could strand deposits and must never be logged.
    """
    raw = os.getenv('CRYPTO_PAYMENT_EVM_HD_WALLET_SEED', '').strip()
    if not raw:
        raise RuntimeError('CRYPTO_PAYMENT_EVM_HD_WALLET_SEED is not configured; deposit wallet generation is disabled.')
    try:
        decrypted = _cipher.decrypt(raw.encode())
    except Exception as exc:
        raise RuntimeError('CRYPTO_PAYMENT_EVM_HD_WALLET_SEED cannot be decrypted with the configured encryption key.') from exc
    if not decrypted:
        raise RuntimeError('CRYPTO_PAYMENT_EVM_HD_WALLET_SEED decrypted to an empty value.')
    return decrypted


# Module-level seed cache (loaded once per process)
_MNEMONIC: str = None


def _get_mnemonic() -> str:
    global _MNEMONIC
    if _MNEMONIC is None:
        _MNEMONIC = _load_or_create_seed()
    return _MNEMONIC


def derive_address(derivation_index: int) -> Tuple[str, str]:
    """
    Derive the EVM deposit address for the given BIP-44 index.

    Args:
        derivation_index: Integer index (0, 1, 2, …)

    Returns:
        (address, derivation_path) — address is checksummed EVM address.
    """
    mnemonic = _get_mnemonic()
    path = f"{_BASE_PATH}/{derivation_index}"
    account = Account.from_mnemonic(mnemonic, account_path=path)
    return account.address, path


@transaction.atomic
def get_next_derivation_index(merchant_id: str) -> int:
    """
    Return the next available derivation index for this merchant.
    Simply counts existing CryptoPaymentSessions for the merchant.
    Using a global counter across all merchants is fine since each
    index maps to exactly one deposit address regardless of merchant.
    """
    from crypto_payments.models import CryptoPaymentIndexerState, CryptoPaymentSession
    # Reserve indexes transactionally across concurrent checkouts. Failed
    # creations may leave gaps, which is safe; an index is never reused.
    existing_count = CryptoPaymentSession.objects.count()
    state, _ = CryptoPaymentIndexerState.objects.get_or_create(
        network='wallet-derivation', defaults={'last_processed_block': existing_count}
    )
    state = CryptoPaymentIndexerState.objects.select_for_update().get(pk=state.pk)
    reserved = max(state.last_processed_block, existing_count)
    state.last_processed_block = reserved + 1
    state.save(update_fields=['last_processed_block', 'updated_at'])
    return reserved


