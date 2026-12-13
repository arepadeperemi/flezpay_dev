from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0188_alter_authenticationpin_create_time_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='poskitorder',
            name='components',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
