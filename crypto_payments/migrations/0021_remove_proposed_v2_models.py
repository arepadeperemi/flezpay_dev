from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('crypto_payments', '0020_v1_underpayment_email_sent')]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.DeleteModel(name='CryptoPaymentSettlement'),
                migrations.DeleteModel(name='WalletSettlement'),
                migrations.DeleteModel(name='CryptoPaymentTransfer'),
                migrations.DeleteModel(name='CryptoPaymentSession'),
                migrations.DeleteModel(name='CryptoPaymentIndexerState'),
                migrations.DeleteModel(name='CryptoWalletTransfer'),
            ],
        ),
    ]
