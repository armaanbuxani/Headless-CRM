from django.core.management.base import BaseCommand

from crm.constants import ApiKeyScope
from crm.models import ApiKey


class Command(BaseCommand):
    help = 'Issue an API key. The key is printed once and cannot be recovered.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--name',
            required=True,
            help='What this key is for, e.g. "Widget — agency intranet"',
        )
        parser.add_argument(
            '--scope',
            default=ApiKeyScope.READ,
            choices=ApiKeyScope.values,
            help='READ for the widget, WRITE for anything that logs activity',
        )

    def handle(self, *args, **options):
        api_key, raw_key = ApiKey.issue(
            name=options['name'],
            scope=options['scope'],
        )

        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS(f'Key issued: {api_key.name}'))
        self.stdout.write(f'  scope  : {api_key.scope}')
        self.stdout.write(f'  prefix : {api_key.key_prefix}')
        self.stdout.write('')
        self.stdout.write(self.style.WARNING('  Shown once. Store it now:'))
        self.stdout.write('')
        self.stdout.write(f'  {raw_key}')
        self.stdout.write('')
