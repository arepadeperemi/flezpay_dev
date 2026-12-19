from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crypto_payments', '0017_add_solana_spl_v1_route')]

    operations = [
        migrations.AlterField(
            model_name='cryptopaymentv1route',
            name='protocol',
            field=models.CharField(
                choices=[
                    ('circle_wallet', 'Circle-managed USDC wallet'),
                    ('bitcoin', 'Bitcoin native'),
                    ('evm_native', 'EVM native coin'),
                    ('erc20', 'ERC-20 token'),
                    ('solana_native', 'Solana native coin'),
                    ('solana_spl', 'Solana SPL token'),
                    ('tron_native', 'TRON native coin'),
                    ('trc20', 'TRC-20 token'),
                ],
                max_length=20,
            ),
        ),
    ]
