from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crypto_payments', '0019_v1_sweep_signed_transaction')]

    operations = [
        migrations.AddField(
            model_name='cryptopaymentv1session',
            name='underpayment_email_sent_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
