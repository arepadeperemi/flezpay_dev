"""Version 1 deposit wallet derivation and address-index reservation."""
import os

from api.external.encryption import Encryption
from crypto_payments.models import CryptoPaymentV1AddressCounter


def reserve_v1_index(route):
    del route  # The address index is global across assets, networks, and tokens.
    counter, _ = CryptoPaymentV1AddressCounter.objects.get_or_create(scope='global')
    counter = CryptoPaymentV1AddressCounter.objects.select_for_update().get(pk=counter.pk)
    index = counter.next_index
    counter.next_index = index + 1
    counter.save(update_fields=['next_index', 'updated_at'])
    return index


def _v1_mnemonic():
    encrypted = os.getenv('CRYPTO_PAYMENT_V1_HD_WALLET_SEED', '').strip()
    if not encrypted or encrypted.startswith('REPLACE_'):
        raise RuntimeError('CRYPTO_PAYMENT_V1_HD_WALLET_SEED is not configured.')
    try:
        mnemonic = Encryption().decrypt(encrypted.encode())
    except Exception as exc:
        raise RuntimeError('The v1 wallet seed cannot be decrypted.') from exc
    if not mnemonic:
        raise RuntimeError('The v1 wallet seed is empty.')
    return mnemonic


def derive_v1_wallet(route, index):
    """Return the public address and derivation path for a configured route."""
    _, address, path = derive_v1_keypair(route, index)
    return address, path


def derive_v1_private_key(route, index):
    """Derive a private key in process; encrypt it before any persistent storage."""
    private_key, _, _ = derive_v1_keypair(route, index)
    return private_key


def derive_v1_keypair(route, index):
    """Derive the key material for one unique v1 deposit address."""
    mnemonic = _v1_mnemonic()
    network = route.network.upper()
    if network == 'BITCOIN' and route.protocol == 'bitcoin':
        from api.crypto.bitcoin import derive_v1_wallet

        return derive_v1_wallet(mnemonic, index, testnet=route.is_testnet)
    if route.protocol in {'evm_native', 'erc20'} and route.chain_id:
        if network in {'BASE', 'BASE-SEPOLIA'}:
            from api.crypto.base import derive_wallet
        elif network in {'MATIC', 'MATIC-AMOY', 'POLYGON', 'POLYGON-AMOY'}:
            from api.crypto.polygon import derive_wallet
        else:
            from api.crypto.evm_keys import derive_wallet

        return derive_wallet(mnemonic, index)
    if route.protocol in {'solana_native', 'solana_spl'} and network in {'SOL', 'SOL-DEVNET'}:
        from api.crypto.solana import derive_wallet

        return derive_wallet(
            mnemonic, index,
            testnet=route.is_testnet,
            mint=route.token_contract if route.protocol == 'solana_spl' else None,
        )
    if network == 'TRON' and route.protocol in {'tron_native', 'trc20'}:
        from api.crypto.tron import derive_wallet

        return derive_wallet(mnemonic, index, testnet=route.is_testnet)
    raise ValueError(f'Unsupported v1 route: {route.asset}/{route.network}/{route.protocol}')
