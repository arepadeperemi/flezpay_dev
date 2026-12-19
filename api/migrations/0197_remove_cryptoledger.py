from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0196_alter_authenticationpin_create_time_and_more"),
    ]

    operations = [
        migrations.DeleteModel(name="CryptoLedger"),
    ]
