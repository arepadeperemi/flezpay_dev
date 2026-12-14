from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crypto_payments', '0006_crypto_payment_v1_routes'),
    ]

    operations = [
        migrations.CreateModel(
            name='CryptoPaymentV1AddressCounter',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('scope', models.CharField(default='global', max_length=32, unique=True)),
                ('next_index', models.PositiveIntegerField(default=0)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
