"""
Management command to set up the wallet monitoring periodic task in the database.
Run this once to create the periodic task for django-celery-beat.

Usage: python manage.py setup_wallet_monitor
"""
from django.core.management.base import BaseCommand
from django_celery_beat.models import PeriodicTask


class Command(BaseCommand):
    help = 'Set up the wallet monitoring periodic task in the database'

    def handle(self, *args, **options):
        disabled, _ = PeriodicTask.objects.filter(
            name='monitor-wallet-balances'
        ).update(enabled=False)
        self.stdout.write(
            self.style.SUCCESS(
                f'Disabled {disabled} legacy crypto wallet monitor task(s).'
            )
        )
