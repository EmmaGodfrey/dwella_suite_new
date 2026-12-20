from django.core.management.base import BaseCommand

from apps.accounts.deletion import process_due


class Command(BaseCommand):
    help = "Delete or anonymise accounts whose waiting time is over."

    def handle(self, *args, **options):
        finished, held = process_due()
        self.stdout.write(f"Finished {finished}; waiting on {held}.")
