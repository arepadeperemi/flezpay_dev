from django.db import migrations


def remove_stale_arc_task(apps, schema_editor):
    PeriodicTask = apps.get_model('django_celery_beat', 'PeriodicTask')
    PeriodicTask.objects.filter(
        task='arc_payments.tasks.scan_arc_usdc_blocks',
    ).delete()
    PeriodicTask.objects.filter(name='scan-arc-usdc-blocks').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('crypto_payments', '0012_alter_cryptopaymentv1quarantine_reason'),
        ('django_celery_beat', '0019_alter_periodictasks_options'),
    ]

    operations = [
        migrations.RunPython(remove_stale_arc_task, migrations.RunPython.noop),
    ]
