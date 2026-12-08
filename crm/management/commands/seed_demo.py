import time
from datetime import datetime, timezone as utc

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from crm.models import Client
from crm.services.demo_data import seed

# Emptying the clients table drags everything pointing at it along too.
CLEARED = ('crm_activity', 'crm_client')
ALSO_EMPTIED = ('crm_leadevent', 'crm_customfieldvalue')


class Command(BaseCommand):
    help = 'Fill the database with a realistic back catalogue for benchmarking.'

    def add_arguments(self, parser):
        parser.add_argument('--clients', type=int, default=1_000_000)
        parser.add_argument('--agents', type=int, default=250)
        parser.add_argument('--batch-size', type=int, default=5_000)
        parser.add_argument(
            '--random-seed',
            type=int,
            default=20261207,
            help='Fixed so the before and after numbers come from the same data',
        )
        parser.add_argument(
            '--as-of',
            help='Pin "today" as YYYY-MM-DD so an older run can be reproduced',
        )
        parser.add_argument(
            '--fresh',
            action='store_true',
            help='Empty the client and activity tables first',
        )
        parser.add_argument(
            '--yes',
            action='store_true',
            help='Skip the confirmation prompt for --fresh',
        )

    def handle(self, *args, **options):
        if options['fresh']:
            self._truncate(confirmed=options['yes'])
        elif Client.objects.exists():
            raise CommandError(
                'There are already clients in the database. Re-run with --fresh '
                'to empty it first, or point at an empty one.'
            )

        as_of = None
        if options['as_of']:
            as_of = datetime.strptime(options['as_of'], '%Y-%m-%d').replace(
                tzinfo=utc.utc
            )

        started = time.monotonic()

        def progress(clients, activities):
            elapsed = time.monotonic() - started
            self.stdout.write(
                f'\r  {clients:>9,} clients  {activities:>10,} activities  '
                f'{elapsed:>6.0f}s',
                ending='',
            )
            self.stdout.flush()

        self.stdout.write('')
        self.stdout.write(f'Seeding {options["clients"]:,} clients…')
        written = seed(
            clients=options['clients'],
            agents=options['agents'],
            batch_size=options['batch_size'],
            random_seed=options['random_seed'],
            as_of=as_of,
            progress=progress,
        )
        elapsed = time.monotonic() - started

        self.stdout.write('')
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('Seeded.'))
        self.stdout.write(f'  clients    : {written["clients"]:,}')
        self.stdout.write(f'  activities : {written["activities"]:,}')
        self.stdout.write(
            f'  per client : {written["activities"] / max(1, written["clients"]):.1f}'
        )
        self.stdout.write(f'  agents     : {options["agents"]:,}')
        self.stdout.write(f'  elapsed    : {elapsed:.0f}s')
        self.stdout.write('')

    def _truncate(self, *, confirmed):
        if not confirmed:
            self.stdout.write('')
            self.stdout.write(self.style.WARNING('--fresh will empty:'))
            for table in CLEARED + ALSO_EMPTIED:
                self.stdout.write(f'  {table}')
            self.stdout.write('')
            self.stdout.write(
                'The last two go because they point at clients — that includes '
                'any leads genuinely ingested through /v1/ingest.'
            )
            if input('Type "yes" to continue: ').strip().lower() != 'yes':
                raise CommandError('Stopped. Nothing was deleted.')

        with connection.cursor() as cursor:
            cursor.execute(f'TRUNCATE TABLE {", ".join(CLEARED)} CASCADE')

        self.stdout.write(self.style.SUCCESS('Tables emptied.'))
