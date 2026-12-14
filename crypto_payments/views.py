"""
Stablecoin Crypto Checkout API views.

Endpoints for the chain-neutral crypto checkout flow.
  POST create/             — create or retrieve a payment session
  GET  <payment_id>/       — poll payment status
  GET  /api/v2/crypto-payments/health/ — health check
"""
import base64
import io
import logging

import qrcode
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api import models as api_models
from crypto_payments.config import (
    CRYPTO_PAYMENT_DEFAULT_NETWORK,
    get_evm_token_config,
    get_enabled_evm_routes,
    explorer_tx_url,
)
from crypto_payments.models import CryptoPaymentSession, CryptoPaymentSettlement
from crypto_payments.services import create_or_get_payment_session
from crypto_payments.models import CryptoPaymentV1Session
from crypto_payments.v1_services import (
    cancel_v1_session, create_v1_payment, expire_v1_session, get_catalogued_v1_routes,
)
from api.functions import misc

logger = logging.getLogger('crypto_payments.views')


def _qr_base64(data: str) -> str:
    """Generate a QR code PNG and return it as a base64 data URI."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="white", back_color="black")
    buf = io.BytesIO()
    img.save(buf)
    b64 = base64.b64encode(buf.getvalue()).decode()
    return f"data:image/png;base64,{b64}"


class CryptoPaymentCreateView(APIView):
    """
    POST /api/v2/store/checkout/crypto/create/

    Request body:
        { "invoice_id": "INV-XXXX", "store_slug": "my-store" }

    Response:
        {
          "success": true,
          "payment_id": "PAY-xxx",
          "network": "configured-network",
          "chain_id": 1,
          "token": "USDC",
          "token_address": "0x360...",
          "amount": "25.000000",
          "deposit_address": "0x...",
          "expires_at": "2026-...",
          "status": "awaiting_payment",
          "qr_code": "data:image/png;base64,...",
          "explorer_url": "configured-network-explorer"
        }
    """
    authentication_classes = []  # anonymous store checkout
    permission_classes = []

    def post(self, request):
        requested_asset = str(request.data.get('asset') or 'USDC').strip().upper()
        requested_network = str(request.data.get('chain') or CRYPTO_PAYMENT_DEFAULT_NETWORK).strip()
        try:
            route = get_evm_token_config(requested_network, requested_asset)
        except ValueError as exc:
            return Response({'success': False, 'message': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        invoice_id = request.data.get('invoice_id')
        store_slug = request.data.get('store_slug')

        if not invoice_id or not store_slug:
            return Response(
                {'success': False, 'message': 'invoice_id and store_slug are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Load the invoice
        invoice = api_models.UserInvoices.objects.filter(
            invoice_id=invoice_id
        ).select_related('user_id').first()
        if not invoice:
            return Response(
                {'success': False, 'message': 'Invoice not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Load the store
        store = api_models.BusinessDetails.objects.filter(
            store_slug=store_slug
        ).first()
        if not store:
            return Response(
                {'success': False, 'message': 'Store not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Validate invoice belongs to this store's merchant
        if invoice.user_id != store.user:
            return Response(
                {'success': False, 'message': 'Invoice does not belong to this store.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Invoice must still be payable
        if invoice.invoice_status == 'completed':
            return Response(
                {'success': False, 'message': 'Invoice already paid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            session = create_or_get_payment_session(
                invoice=invoice,
                store=store,
                merchant=store.user,
                network=requested_network,
                asset=requested_asset,
            )
        except Exception as exc:
            logger.exception("Failed to create stablecoin payment session: %s", exc)
            return Response(
                {'success': False, 'message': 'Could not create payment session.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # Generate QR code containing the deposit address
        qr_data = session.deposit_address
        qr_base64 = _qr_base64(qr_data)

        return Response({
            'success': True,
            'payment_id': session.payment_id,
            'network': session.network,
            'chain_id': session.chain_id,
            'token': session.token,
            'token_address': session.token_contract,
            'token_decimals': session.token_decimals,
            'amount': str(session.total_payment_amount),
            'order_amount': str(session.order_amount),
            'order_currency': session.order_currency,
            'deposit_address': session.deposit_address,
            'expires_at': session.expires_at.isoformat(),
            'status': session.status,
            'qr_code': qr_base64,
            'explorer_url': route.get('explorer_url') or None,
        })


class CryptoPaymentStatusView(APIView):
    """
    GET /api/v2/store/checkout/crypto/<payment_id>/

    Returns current payment status for REST polling fallback.
    """
    authentication_classes = []
    permission_classes = []

    def get(self, request, payment_id):
        session = CryptoPaymentSession.objects.filter(
            payment_id=payment_id
        ).first()
        if not session:
            return Response(
                {'success': False, 'message': 'Payment session not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Auto-expire if past expiry time
        if (
            session.status == CryptoPaymentSession.STATUS_AWAITING
            and session.is_expired
        ):
            session.status = CryptoPaymentSession.STATUS_EXPIRED
            session.save(update_fields=['status'])

        status_to_report = session.status
        if session.is_overpaid:
            status_to_report = 'overpaid'

        # Generate QR code containing the deposit address
        qr_data = session.deposit_address
        qr_base64 = _qr_base64(qr_data)

        data = {
            'success': True,
            'payment_id': session.payment_id,
            'status': status_to_report,
            'amount': str(session.total_payment_amount),
            'amount_expected': str(session.total_payment_amount),
            'amount_received': str(session.received_amount),
            'expires_at': session.expires_at.isoformat(),
            'deposit_address': session.deposit_address,
            'qr_code': qr_base64,
            'tx_hash': session.tx_hash,
            'order_id': session.invoice.invoice_id if session.invoice else None,
            'checkout_channel': session.checkout_channel,
        }
        settlement = CryptoPaymentSettlement.objects.filter(payment=session).first()
        if settlement:
            data['settlement'] = {
                'route': settlement.route,
                'status': settlement.status,
                'destination_tx_hash': settlement.destination_transaction_hash or None,
            }
        if session.tx_hash:
            data['explorer_url'] = explorer_tx_url(session.tx_hash, session.network) or None

        return Response(data)


class PosCryptoPaymentCreateView(APIView):
    """Create a payment intent for an existing, unpaid in-store invoice."""

    def post(self, request):
        try:
            owner_id = misc.get_id(request)
            owner = api_models.UserSecure.objects.filter(user_id=owner_id).first()
            actual_user = api_models.UserSecure.objects.filter(
                user_id=getattr(request, 'actual_user_id', owner_id)
            ).first()
        except Exception:
            return Response({'success': False, 'message': 'Authentication required.'}, status=401)
        if not owner or not misc.enforce_permissions(request, 'manage_finances'):
            return Response({'success': False, 'message': 'Access denied.'}, status=403)
        invoice_id = str(request.data.get('invoice_id') or '').strip()
        if not invoice_id:
            return Response({'success': False, 'message': 'invoice_id is required.'}, status=400)
        invoice = api_models.UserInvoices.objects.filter(
            invoice_id=invoice_id, user_id=owner, invoice_status='pending', is_online_order=False
        ).first()
        if not invoice:
            return Response({'success': False, 'message': 'Unpaid in-store invoice not found.'}, status=404)
        if invoice.cashier_id and (not actual_user or str(invoice.cashier_id) != str(actual_user.uniq_id)):
            return Response({'success': False, 'message': 'Invoice belongs to another cashier.'}, status=403)
        store = api_models.BusinessDetails.objects.filter(user=owner).first()
        if not store:
            return Response({'success': False, 'message': 'Merchant store is not configured.'}, status=409)
        requested_asset = str(request.data.get('asset') or 'USDC').strip().upper()
        requested_network = str(request.data.get('chain') or CRYPTO_PAYMENT_DEFAULT_NETWORK).strip()
        try:
            route = get_evm_token_config(requested_network, requested_asset)
        except ValueError as exc:
            return Response({'success': False, 'message': str(exc)}, status=503)
        try:
            session = create_or_get_payment_session(
                invoice, store, owner, checkout_channel='pos',
                network=requested_network, asset=requested_asset,
            )
        except Exception:
            logger.exception('Could not create POS stablecoin payment intent')
            return Response({'success': False, 'message': 'Could not create payment intent.'}, status=503)
        return Response({
            'success': True, 'payment_id': session.payment_id,
            'network': session.network, 'chain_id': session.chain_id,
            'token': session.token, 'token_address': session.token_contract,
            'token_decimals': session.token_decimals,
            'amount': str(session.total_payment_amount),
            'order_amount': str(session.order_amount), 'order_currency': session.order_currency,
            'deposit_address': session.deposit_address,
            'expires_at': session.expires_at.isoformat(), 'status': session.status,
            'checkout_channel': session.checkout_channel,
            'explorer_url': route.get('explorer_url') or None,
        })


class CryptoPaymentHealthView(APIView):
    """
    GET /api/v2/crypto-payments/health/

    Returns the explicitly enabled EVM checkout routes.
    """
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        return Response({
            'enabled_routes': [
                {
                    'network': route['network'], 'chain_id': route['chain_id'],
                    'asset': route['token']['symbol'],
                    'token_address': route['token']['address'],
                }
                for route in get_enabled_evm_routes()
            ],
        })


class CryptoPaymentRoutesView(APIView):
    """Return public payment routes that are fully configured and allowlisted."""
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        return Response({
            'success': True,
            'routes': [
                {
                    'network': route['network'],
                    'name': str(route.get('name') or route['network']),
                    'asset': route['token']['symbol'],
                    'chain_id': route['chain_id'],
                    'token_address': route['token']['address'],
                    'token_decimals': route['token']['decimals'],
                    'explorer_url': route.get('explorer_url') or '',
                }
                for route in get_enabled_evm_routes()
            ],
        })


class CryptoPaymentV1RoutesView(APIView):
    """Public list of configured v1 routes present in the asset/chain catalogue."""
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        return Response({
            'success': True,
            'routes': [
                {
                    'asset': item['asset_id'],
                    'asset_name': item['asset_name'],
                    'asset_icon': item['asset_icon'],
                    'network': route.network.upper(),
                    'name': item['chain_name'],
                    'chain_catalog_id': item['chain_id'],
                    'description': item['chain_description'],
                    'network_icon': item['chain_icon'],
                    'protocol': route.protocol,
                    'is_testnet': route.is_testnet,
                    'token_decimals': route.token_decimals,
                    'explorer_url': route.explorer_url,
                }
                for item in get_catalogued_v1_routes()
                for route in [item['route']]
            ],
        })


class CryptoPaymentV1CreateView(APIView):
    """Create a v1 payment session for a configured asset/network route."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        invoice_id = request.data.get('invoice_id')
        store_slug = request.data.get('store_slug')
        asset = str(request.data.get('asset') or '').strip().upper()
        network = str(request.data.get('chain') or '').strip().upper()
        if not all((invoice_id, store_slug, asset, network)):
            return Response({'success': False, 'message': 'invoice_id, store_slug, asset, and chain are required.'}, status=400)
        invoice = api_models.UserInvoices.objects.filter(invoice_id=invoice_id).select_related('user_id').first()
        store = api_models.BusinessDetails.objects.filter(store_slug=store_slug).select_related('user').first()
        if not invoice or not store:
            return Response({'success': False, 'message': 'Invoice or store was not found.'}, status=404)
        if invoice.user_id != store.user or not invoice.is_online_order:
            return Response({'success': False, 'message': 'Invoice does not belong to this store.'}, status=403)
        if invoice.invoice_status == 'completed':
            return Response({'success': False, 'message': 'Invoice already paid.'}, status=400)
        try:
            session = create_v1_payment(invoice, store, store.user, asset, network)
        except ValueError as exc:
            return Response({'success': False, 'message': str(exc)}, status=503)
        except Exception:
            logger.exception('Could not create v1 crypto payment session.')
            return Response({'success': False, 'message': 'Could not create crypto payment session.'}, status=503)
        return Response({
            'success': True, 'version': 'v1', 'payment_id': session.payment_id,
            'network': session.route.network, 'chain_id': session.route.chain_id,
            'token': session.route.asset, 'token_address': session.route.token_contract or None,
            'token_decimals': session.route.token_decimals,
            'amount': str(session.payment_amount), 'order_amount': str(session.order_amount),
            'order_currency': session.order_currency, 'deposit_address': session.deposit_address,
            'expires_at': session.expires_at.isoformat(), 'status': session.status,
            'qr_code': _qr_base64(session.deposit_address),
            'explorer_url': session.route.explorer_url or None,
        })


class CryptoPaymentV1StatusView(APIView):
    """Return a public, read-only status view keyed by the unguessable payment ID."""
    authentication_classes = []
    permission_classes = []

    def get(self, request, payment_id):
        session = CryptoPaymentV1Session.objects.select_related('route').filter(payment_id=payment_id).first()
        if not session:
            return Response({'success': False, 'message': 'Payment session not found.'}, status=404)
        if session.expires_at <= timezone.now() and session.status != CryptoPaymentV1Session.STATUS_PAID:
            expire_v1_session(session.pk)
            session.refresh_from_db()
        return Response({
            'success': True, 'version': 'v1', 'payment_id': session.payment_id,
            'status': session.status, 'network': session.route.network,
            'token': session.route.asset, 'amount_expected': str(session.payment_amount),
            'amount_received': str(session.received_amount), 'tx_hash': session.tx_hash or None,
            'expires_at': session.expires_at.isoformat(),
            'explorer_url': session.route.explorer_url or None,
        })


class CryptoPaymentV1CancelView(APIView):
    """Cancel an active quote before a customer changes its asset or network."""
    authentication_classes = []
    permission_classes = []

    def post(self, request, payment_id):
        try:
            session = cancel_v1_session(payment_id)
        except CryptoPaymentV1Session.DoesNotExist:
            return Response(
                {'success': False, 'message': 'Payment session not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        except ValueError as exc:
            return Response(
                {'success': False, 'message': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )
        return Response({
            'success': True,
            'payment_id': session.payment_id,
            'status': session.status,
            'message': 'Payment session closed; late payments will be quarantined.',
        })


class PosCryptoPaymentV1CreateView(APIView):
    """Create a v1 payment intent for an existing unpaid POS invoice."""

    def post(self, request):
        try:
            owner_id = misc.get_id(request)
            owner = api_models.UserSecure.objects.filter(user_id=owner_id).first()
            actual_user = api_models.UserSecure.objects.filter(user_id=getattr(request, 'actual_user_id', owner_id)).first()
        except Exception:
            return Response({'success': False, 'message': 'Authentication required.'}, status=401)
        if not owner or not misc.enforce_permissions(request, 'manage_finances'):
            return Response({'success': False, 'message': 'Access denied.'}, status=403)
        invoice = api_models.UserInvoices.objects.filter(
            invoice_id=request.data.get('invoice_id'), user_id=owner,
            invoice_status='pending', is_online_order=False,
        ).first()
        if not invoice:
            return Response({'success': False, 'message': 'Unpaid in-store invoice not found.'}, status=404)
        if invoice.cashier_id and (not actual_user or str(invoice.cashier_id) != str(actual_user.uniq_id)):
            return Response({'success': False, 'message': 'Invoice belongs to another cashier.'}, status=403)
        store = api_models.BusinessDetails.objects.filter(user=owner).first()
        if not store:
            return Response({'success': False, 'message': 'Merchant store is not configured.'}, status=409)
        try:
            session = create_v1_payment(
                invoice, store, owner,
                str(request.data.get('asset') or '').strip().upper(),
                str(request.data.get('chain') or '').strip().upper(),
                checkout_channel='pos',
            )
        except ValueError as exc:
            return Response({'success': False, 'message': str(exc)}, status=503)
        except Exception:
            logger.exception('Could not create v1 POS crypto payment.')
            return Response({'success': False, 'message': 'Could not create crypto payment.'}, status=503)
        return Response({
            'success': True, 'version': 'v1', 'payment_id': session.payment_id,
            'network': session.route.network, 'token': session.route.asset,
            'amount': str(session.payment_amount), 'deposit_address': session.deposit_address,
            'expires_at': session.expires_at.isoformat(), 'status': session.status,
            'checkout_channel': 'pos', 'explorer_url': session.route.explorer_url or None,
        })
