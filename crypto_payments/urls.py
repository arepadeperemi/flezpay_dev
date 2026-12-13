from django.urls import path
from crypto_payments.views import (
    CryptoPaymentCreateView,
    CryptoPaymentStatusView,
    CryptoPaymentHealthView,
    PosCryptoPaymentCreateView,
    CryptoPaymentRoutesView,
)

urlpatterns = [
    path('api/crypto-payments/routes/', CryptoPaymentRoutesView.as_view(), name='crypto-payment-routes'),
    path('api/pos/checkout/crypto/create/', PosCryptoPaymentCreateView.as_view(), name='crypto-pos-payment-create'),
    # Create or retrieve a payment session
    path(
        'api/store/checkout/crypto/create/',
        CryptoPaymentCreateView.as_view(),
        name='crypto-payment-create',
    ),
    # Poll payment status (REST fallback)
    path(
        'api/store/checkout/crypto/<str:payment_id>/',
        CryptoPaymentStatusView.as_view(),
        name='crypto-payment-status',
    ),
    # Health check
    path(
        'api/crypto-payments/health/',
        CryptoPaymentHealthView.as_view(),
        name='crypto-payment-health',
    ),
]
