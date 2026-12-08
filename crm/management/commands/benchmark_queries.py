import json
from dataclasses import asdict
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from crm.services.benchmarks import DISCARDED, RUNS, run

RESULTS_DIR = 'benchmarks'


class Command(BaseCommand):
    help = 'Time the five benchmark queries and save the result for comparison.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--label',
            default='baseline',
            help='Names the saved file, e.g. baseline, after-index-1',
        )
        parser.add_argument(
            '--no-save',
            action='store_true',
            help='Print the table without writing a results file',
        )

    def handle(self, *args, **options):
        self.stdout.write('')
        self.stdout.write(
            f'Warm cache, {RUNS} runs each, first {DISCARDED} discarded, median '
            f'of the rest.'
        )
        self.stdout.write('')

        def progress(query):
            self.stdout.write(f'  {query.key} {query.label}…', ending='')
            self.stdout.flush()

        results = run(progress=progress)

        self.stdout.write('')
        self.stdout.write('')
        width = max(len(result.label) for result in results)
        for result in results:
            cached = result.shared_hit + result.shared_read
            warm = 100 * result.shared_hit / cached if cached else 100
            self.stdout.write(
                f'  {result.key}  {result.label:<{width}}  '
                f'{result.median_ms:>9,.1f} ms  '
                f'{result.rows:>3} rows  '
                f'{result.node:<22} {warm:>5.1f}% in memory'
            )
        self.stdout.write('')

        if options['no_save']:
            return

        path = Path(settings.BASE_DIR) / RESULTS_DIR / f'{options["label"]}.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(
            {'label': options['label'], 'results': [asdict(r) for r in results]},
            indent=2,
            default=str,
        ))
        self.stdout.write(self.style.SUCCESS(f'Saved {path.name}'))
        self.stdout.write('')
