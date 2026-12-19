from django.db import migrations


def disable_ethereum_usdc_routes(apps, schema_editor):
    Route = apps.get_model('crypto_payments', 'CryptoPaymentV1Route')
    Route.objects.filter(asset__iexact='USDC', network__in=[
        'ETH', 'ETH-SEPOLIA', 'ETHEREUM', 'ETHEREUM-SEPOLIA',
    ]).update(enabled=False)


class Migration(migrations.Migration):

    dependencies = [
        ('crypto_payments', '0014_circle_managed_usdc_checkout'),
    ]

    operations = [
        migrations.RunPython(disable_ethereum_usdc_routes, migrations.RunPython.noop),
    ]
