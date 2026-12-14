"""Checkout and ledger operations for the independently versioned v1 flow."""
import logging
import os
import re
from decimal import Decimal, ROUND_UP
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from crypto_payments.models import (
    CryptoPaymentV1Quarantine, CryptoPaymentV1Route, CryptoPaymentV1Session,
    CryptoPaymentV1Transfer, CryptoPaymentV1Sweep,
)
from api.external.encryption import Encryption
from crypto_payments.v1_wallets import derive_v1_keypair, derive_v1_private_key, reserve_v1_index

logger = logging.getLogger('crypto_payments.v1')


def _canonical_network(value):
    label = str(value or '').strip().upper().replace('_', ' ').replace('-', ' ')
    aliases = {
        'BTC': 'BITCOIN', 'BITCOIN': 'BITCOIN', 'BITCOIN MAINNET': 'BITCOIN',
        'BSC': 'BSC', '56': 'BSC', 'BNB': 'BSC',
        'BNB SMART CHAIN': 'BSC', 'BINANCE SMART CHAIN': 'BSC',
        'BASE': 'BASE', '8453': 'BASE', 'BASE MAINNET': 'BASE',
        'TRON': 'TRON', 'TRX': 'TRON', 'TRON MAINNET': 'TRON',
        '728126428': 'TRON',
    }
    return aliases.get(label)


def apply_v1_env_config(route):
    """Overlay operational route settings from .env, retaining DB asset/network identity."""
    suffix = f'{route.asset.strip().upper()}_{route.network.strip().upper()}'
    prefix = f'CRYPTO_PAYMENT_V1_TESTNET_{suffix}_'

    # The database remains authoritative for which asset/network pairs exist
    # and whether they are enabled. Chain-specific runtime parameters are read
    # from environment variables so stale model copies cannot hide new config.
    route.rpc_url = os.getenv(prefix + 'RPC_URL', '').strip()
    route.explorer_url = os.getenv(prefix + 'EXPLORER_URL', '').strip()
    route.token_contract = os.getenv(prefix + 'TOKEN_CONTRACT', '').strip()
    if not route.token_contract or route.token_contract.startswith('REPLACE_'):
        # Accept the legacy descriptive key used by the local testnet setup.
        route.token_contract = os.getenv(
            f'{route.asset.strip().upper()}_{route.network.strip().upper()}_TESTNET_CONTRACT_ADDRESS',
            '',
        ).strip()
    route.protocol = os.getenv(prefix + 'PROTOCOL', route.protocol).strip().lower()
    route.price_id = os.getenv(prefix + 'PRICE_ID', route.price_id).strip()
    route.token_decimals = int(os.getenv(prefix + 'DECIMALS', str(route.token_decimals)).strip())
    route.finality_blocks = int(os.getenv(prefix + 'FINALITY_BLOCKS', str(route.finality_blocks)).strip())
    route.start_block = int(os.getenv(prefix + 'START_BLOCK', str(route.start_block)).strip())
    chain_id = os.getenv(prefix + 'CHAIN_ID', '').strip()
    if chain_id:
        route.chain_id = int(chain_id)
    testnet = os.getenv(prefix + 'IS_TESTNET', '').strip().lower()
    if testnet:
        route.is_testnet = testnet in {'1', 'true', 'yes', 'on'}
    return route


def get_v1_sweep_destination(route):
    """Load and decrypt the active sweep wallet matching this v1 asset/network."""
    from api.crypto.wallet_generation import _decrypt_field
    from api.external.encryption import Encryption
    from api.models import CryptoLedgerSweepWallet

    matches = [
        wallet for wallet in CryptoLedgerSweepWallet.objects.filter(
            asset__iexact=route.asset, is_active=True,
        )
        if _canonical_network(wallet.asset_chain) == route.network.upper()
    ]
    if len(matches) != 1:
        return ''
    try:
        return _decrypt_field(Encryption(), matches[0].public_key).strip()
    except (TypeError, ValueError):
        return ''


def _valid_sweep_destination(route, address):
    if not address:
        return False
    if route.protocol in {'evm_native', 'erc20'}:
        return bool(re.fullmatch(r'0x[a-fA-F0-9]{40}', address))
    if route.protocol in {'tron_native', 'trc20'}:
        return len(address) == 34 and address.startswith('T')
    if route.protocol == 'bitcoin':
        if route.is_testnet:
            return (
                (address.startswith('tb1') and 14 <= len(address) <= 90) or
                (address[:1] in {'m', 'n', '2'} and 26 <= len(address) <= 35)
            )
        return (
            (address.startswith('bc1') and 14 <= len(address) <= 90) or
            (address[:1] in {'1', '3'} and 26 <= len(address) <= 35)
        )
    return False


def v1_wallet_seed_is_valid():
    """Check that checkout can decrypt and derive from its configured BIP-39 seed."""
    try:
        from mnemonic import Mnemonic
        from crypto_payments.v1_wallets import _v1_mnemonic

        return bool(Mnemonic('english').check(_v1_mnemonic()))
    except Exception:
        return False


def get_enabled_v1_routes():
    """Return enabled routes only when provider and matching sweep wallet are ready."""
    routes = []
    for route in CryptoPaymentV1Route.objects.filter(enabled=True).order_by('network', 'asset'):
        route = apply_v1_env_config(route)
        parsed = urlparse(route.rpc_url)
        if parsed.scheme != 'https' or not parsed.hostname:
            continue
        expected_protocols = {
            'BITCOIN': {'bitcoin'}, 'BSC': {'evm_native', 'erc20'},
            'BASE': {'evm_native', 'erc20'}, 'TRON': {'tron_native', 'trc20'},
        }
        if route.protocol not in expected_protocols.get(route.network.upper(), set()):
            continue
        native_asset = {'BITCOIN': 'BTC', 'BSC': 'BNB', 'BASE': 'ETH', 'TRON': 'TRX'}.get(route.network.upper())
        if route.protocol in {'bitcoin', 'evm_native', 'tron_native'} and route.asset.upper() != native_asset:
            continue
        native_decimals = {'BITCOIN': 8, 'BSC': 18, 'BASE': 18, 'TRON': 6}.get(route.network.upper())
        if route.protocol in {'bitcoin', 'evm_native', 'tron_native'} and route.token_decimals != native_decimals:
            continue
        sweep_destination = get_v1_sweep_destination(route)
        if not route.price_id or not _valid_sweep_destination(route, sweep_destination):
            continue
        if route.protocol in {'erc20', 'trc20'} and not route.token_contract:
            continue
        if route.protocol in {'evm_native', 'erc20'} and not route.chain_id:
            continue
        expected_chain_ids = {
            ('BSC', False): 56, ('BSC', True): 97,
            ('BASE', False): 8453, ('BASE', True): 84532,
        }
        expected_chain_id = expected_chain_ids.get((route.network.upper(), route.is_testnet))
        if expected_chain_id and route.chain_id != expected_chain_id:
            continue
        if route.finality_blocks < 1 or not (0 <= route.token_decimals <= 36):
            continue
        if route.protocol == 'erc20' and not re.fullmatch(r'0x[a-fA-F0-9]{40}', route.token_contract):
            continue
        if route.protocol == 'trc20' and not (len(route.token_contract) == 34 and route.token_contract.startswith('T')):
            continue
        if route.protocol not in dict(CryptoPaymentV1Route.PROTOCOL_CHOICES):
            continue
        routes.append(route)
    return routes


def get_catalogued_v1_routes():
    """Intersect enabled payment routes with the existing crypto asset catalogue."""
    from api.models import CryptoAssets

    # Avoid advertising routes that cannot derive a deposit address at checkout.
    if not v1_wallet_seed_is_valid():
        return []

    catalogued = []
    for route in get_enabled_v1_routes():
        asset = CryptoAssets.objects.filter(asset_id__iexact=route.asset).first()
        if not asset:
            continue
        chain = next((
            candidate for candidate in asset.chains.order_by('uniq_id')
            if _canonical_network(candidate.chain_id) == route.network.upper()
            or _canonical_network(candidate.name) == route.network.upper()
        ), None)
        if not chain:
            continue
        try:
            asset_icon = asset.icon.url if asset.icon else ''
        except Exception:
            asset_icon = ''
        try:
            chain_icon = chain.icon.url if chain.icon else ''
        except Exception:
            chain_icon = ''
        catalogued.append({
            'route': route,
            'asset_id': asset.asset_id.upper(),
            'asset_name': asset.name,
            'asset_icon': asset_icon,
            'chain_id': chain.chain_id,
            'chain_name': chain.name,
            'chain_description': chain.description or '',
            'chain_icon': chain_icon,
        })
    return catalogued


def _quote(order_amount, currency, route):
    if currency.upper() == 'USD':
        return order_amount.quantize(Decimal(1).scaleb(-route.token_decimals), rounding=ROUND_UP), Decimal('1')
    try:
        response = requests.get(
            'https://api.coingecko.com/api/v3/simple/price',
            params={'ids': route.price_id, 'vs_currencies': currency.lower()}, timeout=8,
        )
        response.raise_for_status()
        price = response.json().get(route.price_id, {}).get(currency.lower())
    except requests.RequestException as exc:
        logger.warning('v1 exchange-rate lookup failed for %s/%s (%s)', route.asset, currency, type(exc).__name__)
        raise ValueError(f'The current {route.asset}/{currency} rate is unavailable. Please retry shortly.') from exc
    if not price or Decimal(str(price)) <= 0:
        raise ValueError(f'No current {route.asset}/{currency} quote is available.')
    rate = Decimal(str(price))
    amount = (order_amount / rate).quantize(Decimal(1).scaleb(-route.token_decimals), rounding=ROUND_UP)
    return amount, rate


@transaction.atomic
def create_v1_payment(invoice, store, merchant, asset, network, checkout_channel='online_store'):
    route = CryptoPaymentV1Route.objects.select_for_update().filter(
        asset__iexact=asset, network__iexact=network, enabled=True,
    ).first()
    if route:
        route = apply_v1_env_config(route)
    if not route or route.pk not in {
        item['route'].pk for item in get_catalogued_v1_routes()
    }:
        raise ValueError('This v1 asset and network route is not fully configured.')
    invoice = invoice.__class__.objects.select_for_update().get(pk=invoice.pk)
    if invoice.invoice_status != 'pending':
        raise ValueError('Only pending invoices can receive a v1 crypto payment session.')
    existing = CryptoPaymentV1Session.objects.filter(
        invoice=invoice, route=route, checkout_channel=checkout_channel,
        status__in=[CryptoPaymentV1Session.STATUS_AWAITING, CryptoPaymentV1Session.STATUS_UNDERPAID],
        expires_at__gt=timezone.now(),
    ).first()
    if existing:
        return existing

    from api.models import UserInvoiceItems
    order_amount = sum(
        (item.item_amount * item.item_quantity for item in UserInvoiceItems.objects.filter(item_invoice_id=invoice.invoice_id)),
        Decimal('0'),
    )
    try:
        currency = (merchant.details.first().currency or 'NGN').upper()
    except Exception:
        currency = 'NGN'
    amount, rate = _quote(Decimal(str(order_amount)), currency, route)
    index = reserve_v1_index(route)
    private_key, address, _ = derive_v1_keypair(route, index)
    encrypted_private_key = Encryption().encrypt(private_key.hex())
    return CryptoPaymentV1Session.objects.create(
        invoice=invoice, store=store, merchant=merchant, route=route,
        checkout_channel=checkout_channel, order_currency=currency,
        order_amount=order_amount, payment_amount=amount,
        exchange_rate=rate, rate_timestamp=timezone.now(),
        deposit_address=address, derivation_index=index,
        private_key_encrypted=encrypted_private_key,
        status=CryptoPaymentV1Session.STATUS_AWAITING,
        expires_at=timezone.now() + timezone.timedelta(minutes=int(getattr(settings, 'CRYPTO_PAYMENT_EXPIRY_MINUTES', 15))),
    )


@transaction.atomic
def process_v1_transfer(route, tx_hash, event_index, block_number, from_address,
                        to_address, amount_raw, amount, confirmations):
    """Record a finalized transfer; expired payments are held in internal quarantine."""
    if int(confirmations) < int(route.finality_blocks):
        return None
    sweep_destination = get_v1_sweep_destination(route)
    if not _valid_sweep_destination(route, sweep_destination):
        raise ValueError(f'No valid active sweep wallet is configured for {route.asset}/{route.network}.')
    transfer, created = CryptoPaymentV1Transfer.objects.get_or_create(
        route=route, tx_hash=tx_hash, event_index=event_index,
        defaults={
            'block_number': block_number, 'from_address': from_address or '',
            'to_address': to_address, 'amount_raw': str(amount_raw), 'amount': amount,
        },
    )
    if not created and transfer.processed:
        return transfer
    session = CryptoPaymentV1Session.objects.select_for_update().filter(
        route=route, deposit_address__iexact=to_address,
    ).order_by('-created_at').first()
    now = timezone.now()
    late = not session or session.expires_at <= now or session.status in {
        CryptoPaymentV1Session.STATUS_EXPIRED,
        CryptoPaymentV1Session.STATUS_QUARANTINE_PENDING,
        CryptoPaymentV1Session.STATUS_QUARANTINED,
    }
    transfer.payment = session
    transfer.is_late_payment = late
    transfer.processed = True
    transfer.save(update_fields=['payment', 'is_late_payment', 'processed'])
    if late:
        if session and session.status != CryptoPaymentV1Session.STATUS_PAID:
            session.received_amount = CryptoPaymentV1Transfer.objects.filter(
                payment=session,
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
            _quarantine_v1_session(session, CryptoPaymentV1Quarantine.REASON_LATE_PAYMENT)
        return transfer

    session.received_amount = CryptoPaymentV1Transfer.objects.filter(
        payment=session, is_late_payment=False,
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    if session.received_amount >= session.payment_amount:
        session.status = CryptoPaymentV1Session.STATUS_PAID
        session.paid_at = now
        session.tx_hash = tx_hash
        session.block_number = block_number
        session.save(update_fields=['received_amount', 'status', 'paid_at', 'tx_hash', 'block_number'])
        _finalize_v1_invoice(session)
        for verified_transfer in session.transfers.filter(is_late_payment=False):
            CryptoPaymentV1Sweep.objects.get_or_create(
                transfer=verified_transfer,
                defaults={
                    'destination_type': CryptoPaymentV1Sweep.DEST_TREASURY,
                    'destination_address': sweep_destination,
                },
            )
    else:
        session.status = CryptoPaymentV1Session.STATUS_UNDERPAID
        session.save(update_fields=['received_amount', 'status'])
    return transfer


def _finalize_v1_invoice(session):
    from api import models as api_models
    invoice = session.invoice
    if invoice.invoice_status != 'completed':
        invoice.invoice_status = 'completed'
        invoice.delivery_status = 'processing'
        invoice.save(update_fields=['invoice_status', 'delivery_status'])
    amount = Decimal(session.order_amount)
    if invoice.delivery_type == 'system':
        delivery_item = invoice.invoice_items.filter(item_id='DELIVERY_001').first()
        if delivery_item:
            amount = max(Decimal('0'), amount - Decimal(str(delivery_item.item_amount)))
    api_models.UserTransactions.objects.get_or_create(
        user=session.merchant, trx_source='stablecoin_checkout',
        user_collection_id=session.payment_id, trx_type='credit',
        defaults={
            'trx_status': 'pending', 'trx_amount': float(amount),
            'trx_currency': session.order_currency,
            'description': f"Verified v1 crypto checkout {session.payment_id}; awaiting sweep",
            'destination_id': '0',
        },
    )


@transaction.atomic
def expire_v1_session(session_id, now=None):
    """Expire one quote and move its encrypted wallet details into quarantine."""
    now = now or timezone.now()
    session = CryptoPaymentV1Session.objects.select_for_update().get(pk=session_id)
    expirable_statuses = {
        CryptoPaymentV1Session.STATUS_AWAITING,
        CryptoPaymentV1Session.STATUS_DETECTED,
        CryptoPaymentV1Session.STATUS_UNDERPAID,
        CryptoPaymentV1Session.STATUS_EXPIRED,
        CryptoPaymentV1Session.STATUS_QUARANTINE_PENDING,
        CryptoPaymentV1Session.STATUS_QUARANTINED,
    }
    if session.status not in expirable_statuses or session.expires_at > now:
        return False
    if CryptoPaymentV1Quarantine.objects.filter(payment=session).exists():
        return False
    reason = (
        CryptoPaymentV1Quarantine.REASON_EXPIRED_UNDERPAID
        if session.received_amount > 0
        else CryptoPaymentV1Quarantine.REASON_EXPIRED_UNPAID
    )
    _quarantine_v1_session(session, reason)
    return True


@transaction.atomic
def cancel_v1_session(payment_id):
    """Close a quote before changing networks and quarantine its wallet keys."""
    session = CryptoPaymentV1Session.objects.select_for_update().filter(
        payment_id=payment_id,
    ).first()
    if not session:
        raise CryptoPaymentV1Session.DoesNotExist
    if session.status == CryptoPaymentV1Session.STATUS_PAID:
        raise ValueError('A paid payment session cannot be cancelled.')
    if CryptoPaymentV1Quarantine.objects.filter(payment=session).exists():
        return session

    _quarantine_v1_session(
        session,
        CryptoPaymentV1Quarantine.REASON_CANCELLED,
    )
    return session


def _quarantine_v1_session(session, reason):
    """Move encrypted key custody and the locked fiat/token quote into quarantine."""
    transfers_total = CryptoPaymentV1Transfer.objects.filter(
        payment=session,
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    received_amount = max(Decimal(session.received_amount), transfers_total)
    record = CryptoPaymentV1Quarantine.objects.filter(payment=session).first()
    if record:
        record.received_amount = received_amount
        if reason == CryptoPaymentV1Quarantine.REASON_LATE_PAYMENT:
            record.reason = reason
        record.save(update_fields=['received_amount', 'reason'])
    else:
        encrypted_private_key = session.private_key_encrypted
        if not encrypted_private_key:
            private_key = derive_v1_private_key(session.route, session.derivation_index)
            encrypted_private_key = Encryption().encrypt(private_key.hex())
        record = CryptoPaymentV1Quarantine.objects.create(
            payment=session,
            public_key=session.deposit_address,
            private_key=encrypted_private_key,
            derivation_index=session.derivation_index,
            payment_amount=session.payment_amount,
            received_amount=received_amount,
            tvl_amount=session.order_amount,
            tvl_currency=session.order_currency,
            exchange_rate=session.exchange_rate,
            rate_timestamp=session.rate_timestamp,
            reason=reason,
            expires_at=session.expires_at,
        )
    session.private_key_encrypted = None
    session.status = CryptoPaymentV1Session.STATUS_EXPIRED
    session.save(update_fields=['private_key_encrypted', 'status', 'received_amount'])


def expire_v1_sessions():
    """Expire quotes and internally quarantine every expired deposit wallet."""
    now = timezone.now()
    session_ids = CryptoPaymentV1Session.objects.filter(
        status__in=[
            CryptoPaymentV1Session.STATUS_AWAITING,
            CryptoPaymentV1Session.STATUS_DETECTED,
            CryptoPaymentV1Session.STATUS_UNDERPAID,
            CryptoPaymentV1Session.STATUS_EXPIRED,
            CryptoPaymentV1Session.STATUS_QUARANTINE_PENDING,
            CryptoPaymentV1Session.STATUS_QUARANTINED,
        ],
        expires_at__lte=now,
    ).values_list('pk', flat=True)
    return sum(expire_v1_session(session_id, now) for session_id in session_ids)


@transaction.atomic
def complete_v1_sweep(sweep_id, tx_hash):
    """Release the pending merchant credit only after a treasury sweep is verified."""
    from api.models import UserTransactions
    sweep = CryptoPaymentV1Sweep.objects.select_for_update().select_related('transfer__payment').get(pk=sweep_id)
    if sweep.destination_type != CryptoPaymentV1Sweep.DEST_TREASURY:
        raise ValueError('Quarantined deposits are held in the database and must not be swept to an address.')
    payment = sweep.transfer.payment
    if not payment or payment.status != CryptoPaymentV1Session.STATUS_PAID or not tx_hash:
        raise ValueError('Only a paid v1 session with verified destination evidence can release its credit.')
    sweep.status = CryptoPaymentV1Sweep.STATUS_COMPLETED
    sweep.transaction_hash = tx_hash
    sweep.completed_at = timezone.now()
    sweep.save(update_fields=['status', 'transaction_hash', 'completed_at', 'updated_at'])
    pending_sweeps = CryptoPaymentV1Sweep.objects.filter(
        transfer__payment=payment, destination_type=CryptoPaymentV1Sweep.DEST_TREASURY,
    ).exclude(status=CryptoPaymentV1Sweep.STATUS_COMPLETED).exists()
    if not pending_sweeps:
        credit = UserTransactions.objects.select_for_update().filter(
            user=payment.merchant, trx_source='stablecoin_checkout',
            user_collection_id=payment.payment_id, trx_type='credit',
        ).first()
        if not credit:
            raise ValueError('The pending merchant credit was not found.')
        credit.trx_status = 'completed'
        credit.save(update_fields=['trx_status'])
    return sweep
