from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crypto_payments', '0013_remove_stale_arc_beat_task'),
    ]

    operations = [
        migrations.AlterField(
            model_name='cryptopaymentsession',
            name='chain_id',
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='cryptopaymentsession',
            name='circle_wallet_id',
            field=models.CharField(blank=True, db_index=True, default='', max_length=80),
        ),
        migrations.AddField(
            model_name='cryptopaymentsession',
            name='circle_wallet_set_id',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
        migrations.AlterField(
            model_name='cryptopaymentsession',
            name='wallet_identifier',
            field=models.CharField(default='circle-wallet-api', help_text='Wallet account identifier', max_length=100),
        ),
        migrations.AlterField(
            model_name='cryptopaymentv1route',
            name='protocol',
            field=models.CharField(choices=[('circle_wallet', 'Circle-managed USDC wallet'), ('bitcoin', 'Bitcoin native'), ('evm_native', 'EVM native coin'), ('erc20', 'ERC-20 token'), ('trc20', 'TRC-20 token'), ('tron_native', 'TRON native coin')], max_length=20),
        ),
        migrations.AlterField(
            model_name='cryptopaymentv1session',
            name='derivation_index',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='cryptopaymentv1session',
            name='circle_wallet_id',
            field=models.CharField(blank=True, db_index=True, default='', max_length=80),
        ),
        migrations.AddField(
            model_name='cryptopaymentv1session',
            name='circle_wallet_set_id',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
        migrations.AlterField(
            model_name='cryptopaymentv1quarantine',
            name='private_key',
            field=models.BinaryField(blank=True, help_text='Fernet-encrypted private key; never store plaintext.', null=True),
        ),
        migrations.AlterField(
            model_name='cryptopaymentv1quarantine',
            name='derivation_index',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='cryptopaymentv1quarantine',
            name='circle_wallet_id',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
        migrations.AddField(
            model_name='cryptopaymentv1quarantine',
            name='circle_wallet_set_id',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
        migrations.AddField(
            model_name='cryptopaymentv1transfer',
            name='circle_token_id',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
        migrations.AddField(
            model_name='cryptopaymentv1sweep',
            name='provider_transaction_id',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
    ]
