from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crypto_payments', '0018_add_solana_native_v1_route')]

    operations = [
        migrations.AlterField(
            model_name='cryptopaymentv1sweep',
            name='provider_transaction_id',
            field=models.CharField(blank=True, default='', max_length=128),
        ),
        migrations.AddField(
            model_name='cryptopaymentv1sweep',
            name='operation_stage',
            field=models.CharField(blank=True, default='', max_length=32),
        ),
        migrations.AddField(
            model_name='cryptopaymentv1sweep',
            name='signed_transaction_encrypted',
            field=models.BinaryField(blank=True, editable=False, null=True),
        ),
    ]
