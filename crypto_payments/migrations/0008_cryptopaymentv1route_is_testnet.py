from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crypto_payments', '0007_crypto_payment_v1_address_counter'),
    ]

    operations = [
        migrations.AddField(
            model_name='cryptopaymentv1route',
            name='is_testnet',
            field=models.BooleanField(db_index=True, default=False),
        ),
    ]
