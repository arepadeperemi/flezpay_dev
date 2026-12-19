from django.urls import path
from crypto_payments.views import (
    CryptoPaymentV1RoutesView,
    CryptoPaymentV1CreateView,
    CryptoPaymentV1StatusView,
    CryptoPaymentV1CancelView,
    CryptoPaymentV1ResumeView,
    PosCryptoPaymentV1CreateView,
)

urlpatterns = [
    path('api/v1/crypto-payments/routes/', CryptoPaymentV1RoutesView.as_view(), name='crypto-payment-v1-routes'),
    path('api/v1/pos/checkout/crypto/create/', PosCryptoPaymentV1CreateView.as_view(), name='crypto-pos-payment-v1-create'),
    path('api/v1/store/checkout/crypto/create/', CryptoPaymentV1CreateView.as_view(), name='crypto-payment-v1-create'),
    path('api/v1/store/checkout/crypto/<str:payment_id>/cancel/', CryptoPaymentV1CancelView.as_view(), name='crypto-payment-v1-cancel'),
    path('api/v1/store/checkout/crypto/resume/', CryptoPaymentV1ResumeView.as_view(), name='crypto-payment-v1-resume'),
    path('api/v1/store/checkout/crypto/<str:payment_id>/', CryptoPaymentV1StatusView.as_view(), name='crypto-payment-v1-status'),
]
