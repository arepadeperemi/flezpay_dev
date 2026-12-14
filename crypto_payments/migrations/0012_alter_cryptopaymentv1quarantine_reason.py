from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crypto_payments', '0011_remove_cryptopaymentv1route_treasury_address'),
    ]

    operations = [
        migrations.AlterField(
            model_name='cryptopaymentv1quarantine',
            name='reason',
            field=models.CharField(
                choices=[
                    ('expired_unpaid', 'Expired without payment'),
                    ('expired_underpaid', 'Expired underpaid'),
                    ('late_payment', 'Payment verified after expiry'),
                    ('cancelled_for_network_change', 'Cancelled for network change'),
                ],
                max_length=32,
            ),
        ),
    ]
