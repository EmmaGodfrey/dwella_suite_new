from django.core.management.base import BaseCommand

from apps.notifications.push import push_ready, run_push


class Command(BaseCommand):
    help = "Send new alerts to phones signed in to the Dwella app."

    def handle(self, *args, **options):
        if not push_ready():
            self.stdout.write("Phone notifications are off.")
            return
        checked, sent = run_push()
        self.stdout.write(f"Checked {checked}; sent {sent}.")
