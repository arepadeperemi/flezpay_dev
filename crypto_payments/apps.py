from django.apps import AppConfig


class CryptoPaymentsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'crypto_payments'
    label = 'crypto_payments'
    verbose_name = 'Crypto Checkout Payments'
