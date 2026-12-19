"""Version 1 stablecoin checkout API views for online stores and POS."""
import base64
import io
import logging
import uuid
from decimal import Decimal

import qrcode
from django.core import signing
from django.db.utils import OperationalError, ProgrammingError
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api import models as api_models
from api.functions import misc
from crypto_payments.models import CryptoPaymentV1Session
from crypto_payments.v1_services import (
    cancel_v1_session, create_v1_payment, expire_v1_session, get_catalogued_v1_routes,
    resolve_v1_underpayment_resume_token,
)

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
        except (OperationalError, ProgrammingError) as exc:
            logger.exception('Crypto payment database error during session creation.')
            error_text = str(exc).lower()
            if any(marker in error_text for marker in (
                'unknown column', 'no such column', 'undefined column',
                'does not exist', "doesn't exist",
            )):
                message = 'Crypto checkout database fields are out of date. Apply the pending Django migrations, then retry.'
            else:
                message = 'Crypto checkout storage is temporarily unavailable. Please retry shortly.'
            return Response({'success': False, 'message': message}, status=503)
        except Exception:
            error_reference = uuid.uuid4().hex[:12]
            logger.exception('Could not create v1 crypto payment session (reference=%s).', error_reference)
            return Response({
                'success': False,
                'message': 'Could not create crypto payment session. Check the server log using the displayed reference.',
                'error_reference': error_reference,
            }, status=503)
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
            'amount_received': str(session.received_amount),
            'amount_remaining': str(max(Decimal('0'), session.payment_amount - session.received_amount)),
            'amount_remaining_fiat': str(
                session.order_amount * max(Decimal('0'), session.payment_amount - session.received_amount) / session.payment_amount
                if session.payment_amount else Decimal('0')
            ),
            'tx_hash': session.tx_hash or None,
            'expires_at': session.expires_at.isoformat(),
            'explorer_url': session.route.explorer_url or None,
        })


class CryptoPaymentV1ResumeView(APIView):
    """Resolve a signed underpayment link into the original active session."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        token = str(request.data.get('token') or '')
        if not token or len(token) > 512:
            return Response({'success': False, 'message': 'This payment link is invalid or no longer active.'}, status=410)
        try:
            session = resolve_v1_underpayment_resume_token(token)
        except signing.SignatureExpired:
            return Response({'success': False, 'message': 'This payment link has expired.'}, status=410)
        except (signing.BadSignature, CryptoPaymentV1Session.DoesNotExist, ValueError):
            return Response({'success': False, 'message': 'This payment link is invalid or no longer active.'}, status=410)
        remaining = max(0, session.payment_amount - session.received_amount)
        remaining_fiat = (
            session.order_amount * remaining / session.payment_amount
            if session.payment_amount else 0
        )
        return Response({
            'success': True, 'version': 'v1', 'payment_id': session.payment_id,
            'status': session.status, 'asset': session.route.asset,
            'network': session.route.network, 'chain_id': session.route.chain_id,
            'token_decimals': session.route.token_decimals,
            'amount_expected': str(session.payment_amount),
            'amount_received': str(session.received_amount),
            'amount_remaining': str(remaining),
            'amount_remaining_fiat': str(remaining_fiat),
            'order_currency': session.order_currency,
            'deposit_address': session.deposit_address,
            'expires_at': session.expires_at.isoformat(),
            'explorer_url': session.route.explorer_url or None,
            'qr_code': _qr_base64(session.deposit_address),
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
