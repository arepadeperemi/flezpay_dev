from django.urls import path
from crypto_payments.views import (
    CryptoPaymentCreateView,
    CryptoPaymentStatusView,
    CryptoPaymentHealthView,
    PosCryptoPaymentCreateView,
    CryptoPaymentRoutesView,
    CryptoPaymentV1RoutesView,
    CryptoPaymentV1CreateView,
    CryptoPaymentV1StatusView,
    CryptoPaymentV1CancelView,
    PosCryptoPaymentV1CreateView,
)

urlpatterns = [
    path('api/v1/crypto-payments/routes/', CryptoPaymentV1RoutesView.as_view(), name='crypto-payment-v1-routes'),
    path('api/v1/pos/checkout/crypto/create/', PosCryptoPaymentV1CreateView.as_view(), name='crypto-pos-payment-v1-create'),
    path('api/v1/store/checkout/crypto/create/', CryptoPaymentV1CreateView.as_view(), name='crypto-payment-v1-create'),
    path('api/v1/store/checkout/crypto/<str:payment_id>/cancel/', CryptoPaymentV1CancelView.as_view(), name='crypto-payment-v1-cancel'),
    path('api/v1/store/checkout/crypto/<str:payment_id>/', CryptoPaymentV1StatusView.as_view(), name='crypto-payment-v1-status'),
    path('api/v2/crypto-payments/routes/', CryptoPaymentRoutesView.as_view(), name='crypto-payment-v2-routes'),
    path('api/v2/pos/checkout/crypto/create/', PosCryptoPaymentCreateView.as_view(), name='crypto-pos-payment-v2-create'),
    # Create or retrieve a payment session
    path(
        'api/v2/store/checkout/crypto/create/',
        CryptoPaymentCreateView.as_view(),
        name='crypto-payment-v2-create',
    ),
    # Poll payment status (REST fallback)
    path(
        'api/v2/store/checkout/crypto/<str:payment_id>/',
        CryptoPaymentStatusView.as_view(),
        name='crypto-payment-v2-status',
    ),
    # Health check
    path(
        'api/v2/crypto-payments/health/',
        CryptoPaymentHealthView.as_view(),
        name='crypto-payment-v2-health',
    ),
]
