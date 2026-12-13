"""
Stablecoin checkout payment service.

All payment business logic lives here — views and scheduled tasks call this.
Never call models directly from views without going through this service.
"""
import logging
import requests
from decimal import Decimal, ROUND_UP
from typing import Optional

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crypto_payments.config import (
    CRYPTO_PAYMENT_DEFAULT_NETWORK,
    CRYPTO_PAYMENT_EXPIRY_MINUTES,
    get_evm_token_config,
    explorer_tx_url,
    is_checkout_chain_enabled,
    CRYPTO_PAYMENT_CHAINS,
)
from crypto_payments.models import (
    CryptoPaymentIndexerState, CryptoPaymentSession, CryptoPaymentSettlement,
    CryptoPaymentTransfer,
)
from crypto_payments.wallet import derive_address, get_next_derivation_index

logger = logging.getLogger('crypto_payments.services')


# ── Exchange rate ─────────────────────────────────────────────────────────────

def get_stablecoin_price_in_currency(asset: str, currency: str = 'ngn') -> Optional[Decimal]:
    """
    Fetch a live USDC or USDT price from CoinGecko.
    """
    try:
        resp = requests.get(
            'https://api.coingecko.com/api/v3/simple/price',
            params={'ids': {'USDC': 'usd-coin', 'USDT': 'tether'}.get(asset.upper(), ''), 'vs_currencies': currency.lower()},
            timeout=8,
        )
        resp.raise_for_status()
        coin_id = {'USDC': 'usd-coin', 'USDT': 'tether'}.get(asset.upper())
        price = resp.json().get(coin_id, {}).get(currency.lower()) if coin_id else None
        if price:
            return Decimal(str(price))
    except Exception as exc:
        logger.warning("CoinGecko rate fetch failed: %s", exc)
    return None


def calculate_payment_amount(invoice, asset: str, decimals: int) -> tuple[Decimal, Decimal, Optional[Decimal]]:
    """
    Convert the invoice grand total to the selected stablecoin.

    Returns:
        (order_amount, token_amount, exchange_rate)
        Raises when no trusted price is available; checkout must not quote from
        a stale or fabricated fallback rate.
    """
    from api.models import UserInvoiceItems
    items = UserInvoiceItems.objects.filter(item_invoice_id=invoice.invoice_id)
    grand_total = sum(item.item_amount * item.item_quantity for item in items)
    order_amount = Decimal(str(grand_total))

    # Determine merchant's currency
    try:
        merchant_currency = (
            invoice.user_id.details.first().currency or 'NGN'
        ).upper()
    except Exception:
        merchant_currency = 'NGN'

    if merchant_currency == 'USD':
        token_amount = order_amount.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_UP)
        return order_amount, token_amount, Decimal('1')

    # Fetch live rate
    rate = get_stablecoin_price_in_currency(asset, merchant_currency)
    if rate and rate > 0:
        token_amount = (order_amount / rate).quantize(
            Decimal(1).scaleb(-decimals), rounding=ROUND_UP
        )
        return order_amount, token_amount, rate

    raise ValueError(f'Could not retrieve a current {asset}/{merchant_currency} rate; checkout quote was not created.')


# ── Payment session ───────────────────────────────────────────────────────────

@transaction.atomic
def create_or_get_payment_session(
    invoice, store, merchant, checkout_channel='online_store',
    network=None, asset='USDC',
) -> CryptoPaymentSession:
    """
    Return an existing active EVM stablecoin payment session for this invoice,
    or create a new one.
    Idempotent: safe to call multiple times.
    """
    network = str(network or CRYPTO_PAYMENT_DEFAULT_NETWORK or '').strip()
    asset = str(asset or '').strip().upper()
    route = get_evm_token_config(network, asset)
    token_config = route['token']

    # Serialize creation for the invoice so concurrent checkout retries cannot
    # derive duplicate deposit addresses for the same sale.
    invoice = invoice.__class__.objects.select_for_update().get(pk=invoice.pk)

    # Check for existing active session (or recoverable underpaid session)
    existing = CryptoPaymentSession.objects.filter(
        invoice=invoice,
        network=network,
        token=asset,
        checkout_channel=checkout_channel,
        settlement_route=str(token_config.get('settlement_route') or ('near_intents' if asset == 'USDT' else 'cctp')),
    ).exclude(
        status__in=[
            CryptoPaymentSession.STATUS_EXPIRED,
            CryptoPaymentSession.STATUS_CANCELLED,
            CryptoPaymentSession.STATUS_FAILED,
            CryptoPaymentSession.STATUS_PAID,
        ]
    ).first()

    if existing:
        # Return any existing in-progress session, even if expired (underpaid recovery)
        if existing.is_active:
            logger.info("Returning existing active session %s for invoice %s",
                        existing.payment_id, invoice.invoice_id)
            return existing
        # If underpaid or detected but expired, extend expiry so customer can retry
        if existing.status in [
            CryptoPaymentSession.STATUS_UNDERPAID,
            CryptoPaymentSession.STATUS_DETECTED,
        ]:
            existing.expires_at = timezone.now() + timezone.timedelta(minutes=CRYPTO_PAYMENT_EXPIRY_MINUTES)
            existing.save(update_fields=['expires_at'])
            logger.info(
                "Extending expiry of underpaid session %s for invoice %s",
                existing.payment_id, invoice.invoice_id
            )
            return existing

    # Create new session
    order_amount, token_amount, exchange_rate = calculate_payment_amount(invoice, asset, token_config['decimals'])
    index = get_next_derivation_index(str(merchant.user_id))
    address, _ = derive_address(index)

    try:
        merchant_currency = (
            merchant.details.first().currency or 'NGN'
        ).upper()
    except Exception:
        merchant_currency = 'NGN'

    expires_at = timezone.now() + timezone.timedelta(minutes=CRYPTO_PAYMENT_EXPIRY_MINUTES)
    estimated_sweep_fee = Decimal('0')
    fee_buffer = Decimal('0')
    total_payment_amount = token_amount

    session = CryptoPaymentSession.objects.create(
        invoice=invoice,
        store=store,
        merchant=merchant,
        checkout_channel=checkout_channel,
        network=network,
        chain_id=route['chain_id'],
        token=asset,
        token_contract=token_config['address'],
        token_decimals=token_config['decimals'],
        order_currency=merchant_currency,
        order_amount=order_amount,
        payment_currency=asset,
        payment_amount=token_amount,
        estimated_sweep_fee=estimated_sweep_fee,
        fee_buffer=fee_buffer,
        total_payment_amount=total_payment_amount,
        exchange_rate=exchange_rate,
        rate_timestamp=timezone.now(),
        deposit_address=address.lower(),
        derivation_index=index,
        wallet_identifier='evm-hd-wallet',
        status=CryptoPaymentSession.STATUS_AWAITING,
        expires_at=expires_at,
    )
    logger.info(
        "Created %s %s payment session %s: %s total → %s (expires %s)",
        network, asset, session.payment_id, total_payment_amount, address, expires_at
    )
    return session


# ── Event processing ──────────────────────────────────────────────────────────

def process_transfer_event(
    chain_id: int,
    network: str,
    tx_hash: str,
    log_index: int,
    block_number: int,
    from_address: str,
    to_address: str,
    amount_raw: int,
    token: str = 'USDC',
    decimals: int = 6,
    finality_verified: bool = False,
    strict: bool = False,
) -> Optional[CryptoPaymentTransfer]:
    """
    Process one configured ERC-20 Transfer log event.
    Idempotent — safe to call multiple times for the same event.
    Returns the CryptoPaymentTransfer record, or None if already processed.
    """
    try:
        route = get_evm_token_config(network, token)
    except ValueError:
        logger.warning("Ignoring transfer on disabled or unconfigured route %s/%s", network, token)
        return None
    if route['chain_id'] != chain_id or route['token']['decimals'] != int(decimals):
        logger.error('Transfer event metadata does not match configured route %s/%s', network, token)
        return None
    if not finality_verified and not _evm_block_is_finalized(route, block_number):
        logger.info("Ignoring unfinalized %s transfer at block %s", network, block_number)
        return None

    amount = Decimal(str(amount_raw)) / Decimal(10 ** int(decimals))
    to_addr = to_address.lower()
    from_addr = from_address.lower()

    try:
        with transaction.atomic():
            # Idempotency: get or create the transfer record
            transfer, created = CryptoPaymentTransfer.objects.get_or_create(
                chain_id=chain_id,
                tx_hash=tx_hash,
                log_index=log_index,
                defaults={
                    'network': network,
                    'block_number': block_number,
                    'from_address': from_addr,
                    'to_address': to_addr,
                    'amount_raw': amount_raw,
                    'amount': amount,
                    'processed': False,
                }
            )

            if not created:
                # Already recorded — skip (duplicate event handling)
                logger.debug("Duplicate event ignored: tx=%s log=%s", tx_hash, log_index)
                return None

            logger.info(
                "%s transfer detected: %s %s → %s (tx=%s block=%s)",
                network, amount, token, to_addr, tx_hash[:16], block_number,
            )

            # Try to match to an active payment session
            session = (
                CryptoPaymentSession.objects
                .select_for_update()
                .filter(
                    deposit_address=to_addr,
                    network=network,
                    chain_id=chain_id,
                    token=token,
                    token_contract=route['token']['address'],
                )
                .exclude(
                    status__in=[
                        CryptoPaymentSession.STATUS_PAID,
                        CryptoPaymentSession.STATUS_CANCELLED,
                        CryptoPaymentSession.STATUS_FAILED,
                        CryptoPaymentSession.STATUS_EXPIRED,
                    ]
                )
                .first()
            )

            if not session:
                logger.info(
                    "Transfer %s → %s: no active payment session matched.",
                    tx_hash[:16], to_addr
                )
                transfer.processed = True
                transfer.save(update_fields=['processed'])
                return transfer

            # Link transfer to session
            transfer.payment = session
            now = timezone.now()

            # Late payment check
            if now > session.expires_at and session.status not in [
                CryptoPaymentSession.STATUS_AWAITING,
                CryptoPaymentSession.STATUS_UNDERPAID,
                CryptoPaymentSession.STATUS_DETECTED,
            ]:
                transfer.is_late_payment = True
                transfer.save(update_fields=['payment', 'is_late_payment'])
                logger.warning(
                    "Late payment for session %s (expired at %s)",
                    session.payment_id, session.expires_at
                )
                return transfer

            # Accumulate received amount
            session.received_amount = (
                CryptoPaymentTransfer.objects
                .filter(payment=session, processed=True)
                .exclude(id=transfer.id)
                .aggregate(total=models_sum('amount'))['total'] or Decimal('0')
            ) + amount

            # Mark detected
            if session.status not in [
                CryptoPaymentSession.STATUS_DETECTED,
                CryptoPaymentSession.STATUS_PAID,
            ]:
                session.status = CryptoPaymentSession.STATUS_DETECTED
                session.detected_at = now
                session.tx_hash = tx_hash
                session.block_number = block_number
                session.log_index = log_index

            # Validate amount
            expected = session.total_payment_amount
            received = session.received_amount

            if received >= expected:
                session.status = CryptoPaymentSession.STATUS_PAID
                session.paid_at = now
                if received > expected:
                    session.is_overpaid = True
                    logger.info(
                        "Overpayment on session %s: expected %s %s, received %s %s",
                        session.payment_id, expected, session.token, received, session.token
                    )
                else:
                    logger.info(
                        "Payment CONFIRMED for session %s: %s %s on %s",
                        session.payment_id, received, session.token, session.network
                    )
            else:
                session.status = CryptoPaymentSession.STATUS_UNDERPAID
                session.expires_at = timezone.now() + timezone.timedelta(minutes=CRYPTO_PAYMENT_EXPIRY_MINUTES)
                logger.info(
                    "Underpayment on session %s: expected %s, received %s (expiry extended to %s)",
                    session.payment_id, expected, received, session.expires_at
                )

            session.save()
            transfer.processed = True
            transfer.save(update_fields=['payment', 'processed', 'is_late_payment'])

            # Finalize invoice if paid
            if session.status == CryptoPaymentSession.STATUS_PAID:
                _finalize_invoice(session)
            elif session.status == CryptoPaymentSession.STATUS_UNDERPAID:
                try:
                    invoice = session.invoice
                    if invoice and getattr(invoice, 'customer_email', None):
                        from api.functions import send_mail
                        from django.conf import settings
                        remain = session.total_payment_amount - session.received_amount
                        
                        domain = getattr(settings, 'STORE_BASE_DOMAIN', 'localhost:8000')
                        protocol = getattr(settings, 'STORE_PROTOCOL', 'http')
                        store_url = f"{protocol}://{session.store.store_slug}.{domain}/checkout/?payment_id={session.payment_id}"
                        
                        send_mail.mailSender(
                            "store_order_underpaid.html",
                            f"Action Required: Underpaid Order #{invoice.invoice_id}",
                            [invoice.customer_email],
                            {
                                "store_name": session.store.store_name,
                                "customer_name": getattr(invoice, 'customer_name', 'Customer'),
                                "invoice_id": invoice.invoice_id,
                                "amount_expected": str(session.total_payment_amount),
                                "amount_received": str(session.received_amount),
                                "amount_remaining": str(remain),
                                "deposit_address": session.deposit_address,
                                "store_url": store_url
                            }
                        )
                except Exception as exc:
                    logger.warning("Underpaid email failed: %s", exc)

            # Notify checkout via WebSocket
            _notify_checkout(session, tx_hash)

            return transfer

    except Exception as exc:
        logger.exception(
            "Error processing transfer tx=%s log=%s: %s", tx_hash, log_index, exc
        )
        if strict:
            raise
        return None


def _evm_block_is_finalized(route: dict, block_number: int) -> bool:
    """Fail closed unless the route's RPC reports its configured finality depth."""
    finality_depth = int(route['finality_blocks'])
    if finality_depth < 1:
        return False
    try:
        response = requests.post(
            route['rpc_url'],
            json={'jsonrpc': '2.0', 'method': 'eth_blockNumber', 'params': [], 'id': 1},
            timeout=8,
        )
        response.raise_for_status()
        latest = int(response.json()['result'], 16)
        return latest >= block_number + finality_depth
    except Exception as exc:
        logger.warning('Could not verify %s block finality: %s', route['network'], exc)
        return False


def models_sum(field):
    """Helper import to avoid circular imports."""
    from django.db.models import Sum
    return Sum(field)


def _finalize_invoice(session: CryptoPaymentSession):
    """
    Mark the underlying UserInvoices record as completed and credit the merchant.
    Mirrors the Paystack verification flow in data_update.py.
    """
    try:
        from api import models as api_models
        amount_to_credit = float(session.order_amount)
        invoice = session.invoice
        if invoice and invoice.invoice_status != 'completed':
            invoice.invoice_status = 'completed'
            invoice.delivery_status = 'processing'
            invoice.save(update_fields=['invoice_status', 'delivery_status'])
        if invoice and invoice.delivery_type == 'system':
            delivery_item = invoice.invoice_items.filter(item_id='DELIVERY_001').first()
            delivery_fee = float(delivery_item.item_amount) if delivery_item else 0.0
            amount_to_credit = max(0.0, amount_to_credit - delivery_fee)

        # Verified funds enter a pending ledger credit; available balance stays
        # unchanged until settlement completes and finance releases the credit.
        api_models.UserTransactions.objects.get_or_create(
            user=session.merchant,
            trx_source='stablecoin_checkout',
            user_collection_id=session.payment_id,
            defaults={
                'trx_status': 'pending', 'trx_amount': amount_to_credit,
                'trx_currency': session.order_currency, 'trx_type': 'credit',
                'description': f"Stablecoin payment pending settlement {session.payment_id}",
                'destination_id': '0',
            },
        )

        route = session.settlement_route or (
            CryptoPaymentSettlement.ROUTE_NEAR_INTENTS
            if session.token.upper() == 'USDT' else CryptoPaymentSettlement.ROUTE_CCTP
        )
        if route not in {CryptoPaymentSettlement.ROUTE_CCTP, CryptoPaymentSettlement.ROUTE_NEAR_INTENTS}:
            raise ValueError(f'Unsupported settlement route configured for {session.network}/{session.token}.')
        destination = str(getattr(settings, 'USDC_STELLAR_SETTLEMENT_ADDRESS', '') or '').strip()
        if not (destination.startswith('G') and len(destination) == 56):
            destination = ''
        CryptoPaymentSettlement.objects.get_or_create(
            payment=session,
            defaults={
                'route': route,
                'status': CryptoPaymentSettlement.STATUS_WAITING_CONFIG,
                'destination_address': destination,
                'last_error': 'No verified Stellar treasury address or settlement adapter is configured.',
            },
        )
        if not invoice:
            return

        # Notify merchant
        notif_desc = (
            f"Order #{invoice.invoice_id} paid "
            f"{session.received_amount} {session.token} on {session.network}. "
            f"Tx: {session.tx_hash}"
        )
        if len(notif_desc) > 100:
            notif_desc = notif_desc[:97] + "..."

        api_models.Notifications.objects.create(
            user=session.merchant,
            title="New Stablecoin Order Paid",
            description=notif_desc,
            notification_type="tranc_success",
            action_url=f"/online-orders/{invoice.invoice_id}",
        )

        # Generate waybill if system delivery
        if invoice.delivery_type == 'system':
            try:
                from api.functions.logistics import process_store_waybill
                process_store_waybill(invoice)
            except Exception as exc:
                logger.warning("Waybill generation failed: %s", exc)

        # Send email to merchant
        try:
            from api.functions import send_mail
            invoice_items_list = list(invoice.invoice_items.all())
            send_mail.mailSender(
                "merchant_new_order.html", 
                f"New Online Order #{invoice.invoice_id}", 
                [session.merchant.user_email], 
                {"invoice": invoice, "invoice_items": invoice_items_list, "amount": float(session.order_amount), "currency": session.order_currency}
            )
        except Exception as exc:
            logger.warning("Merchant email failed: %s", exc)

        # Send order receipt
        try:
            from api.user_data.data_update import send_customer_order_receipt_async
            send_customer_order_receipt_async(invoice.invoice_id)
        except Exception as exc:
            logger.warning("Receipt email failed: %s", exc)

        logger.info(
            "Invoice %s verified for stablecoin payment %s",
            invoice.invoice_id, session.payment_id
        )

    except Exception as exc:
        logger.exception("Failed to finalize invoice for session %s: %s", session.payment_id, exc)
        raise


@transaction.atomic
def complete_verified_settlement(payment_id: str, destination_tx_hash: str):
    """Release the pending fiat credit after a worker verifies destination settlement."""
    from api.models import UserTransactions

    settlement = CryptoPaymentSettlement.objects.select_for_update().select_related('payment').get(
        payment__payment_id=payment_id
    )
    if settlement.status == CryptoPaymentSettlement.STATUS_COMPLETED:
        return settlement
    if not destination_tx_hash:
        raise ValueError('A verified Stellar destination transaction hash is required.')
    if settlement.status != CryptoPaymentSettlement.STATUS_DESTINATION_PENDING or not settlement.source_transaction_hash:
        raise ValueError('Settlement must have verified source-chain evidence before release.')
    credit = UserTransactions.objects.select_for_update().filter(
        user=settlement.payment.merchant,
        trx_source='stablecoin_checkout',
        user_collection_id=payment_id,
        trx_type='credit',
    ).first()
    if not credit:
        raise ValueError('Verified merchant credit is missing for this payment.')
    credit.trx_status = 'completed'
    credit.save(update_fields=['trx_status'])
    settlement.destination_transaction_hash = destination_tx_hash
    settlement.status = CryptoPaymentSettlement.STATUS_COMPLETED
    settlement.completed_at = timezone.now()
    settlement.save(update_fields=[
        'destination_transaction_hash', 'status', 'completed_at', 'updated_at'
    ])
    return settlement


def _notify_checkout(session: CryptoPaymentSession, tx_hash: str):
    """Push payment status update to the checkout WebSocket."""
    try:
        channel_layer = get_channel_layer()
        group_name = f"crypto_payment_{session.payment_id}"
        
        status_to_report = session.status
        if session.is_overpaid:
            status_to_report = 'overpaid'
            
        message = {
            "type": "payment_status_update",
            "payload": {
                "type": "crypto_payment_status",
                "payment_id": session.payment_id,
                "status": status_to_report,
                "amount_received": str(session.received_amount),
                "amount_expected": str(session.total_payment_amount),
                "expires_at": session.expires_at.isoformat(),
                "tx_hash": tx_hash,
                "order_id": session.invoice.invoice_id if session.invoice else None,
                "explorer_url": explorer_tx_url(tx_hash, session.network) if tx_hash else None,
            }
        }
        async_to_sync(channel_layer.group_send)(group_name, message)
        logger.info("WebSocket notification sent to group %s", group_name)
    except Exception as exc:
        logger.warning("WebSocket notification failed: %s", exc)


# ── Block cursor helpers ──────────────────────────────────────────────────────

def get_last_processed_block(network: str) -> int:
    state, created = CryptoPaymentIndexerState.objects.get_or_create(
        network=network,
        defaults={'last_processed_block': 0}
    )
    if state.last_processed_block == 0:
        try:
            chain = CRYPTO_PAYMENT_CHAINS.get(network, {})
            route = next((
                get_evm_token_config(network, asset)
                for asset in (chain.get('tokens') or {})
                if is_checkout_chain_enabled(network, asset)
            ), None)
            if not route:
                return 0
            resp = requests.post(route['rpc_url'], json={"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}, timeout=10)
            current_block = int(resp.json().get('result', '0x0'), 16)
            if current_block > 0:
                state.last_processed_block = max(0, current_block - route['finality_blocks'] - 2000)
                state.save(update_fields=['last_processed_block'])
        except Exception as e:
            logger.warning("Failed to initialize last_processed_block: %s", e)
    return state.last_processed_block


def update_last_processed_block(block: int, network: str):
    state, _ = CryptoPaymentIndexerState.objects.get_or_create(network=network)
    CryptoPaymentIndexerState.objects.filter(pk=state.pk, last_processed_block__lt=block).update(
        last_processed_block=block
    )
