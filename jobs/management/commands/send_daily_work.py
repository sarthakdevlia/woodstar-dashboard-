"""Send each worker their work for the day, at the owner's chosen time.

Run every 15 minutes by a Render Cron Job (README → "Automatic morning messages"). It does
nothing until the chosen time on a chosen day, then sends once per worker; later runs only
retry a send that failed. The dashboard's own web service sleeps on the free plan, so it
cannot keep the time itself.
"""

from django.core.management.base import BaseCommand

from jobs import whatsapp


class Command(BaseCommand):
    help = "Send each worker today's work on WhatsApp, if it is time."

    def handle(self, *args, **options):
        for name, status in whatsapp.send_daily_work():
            self.stdout.write(f"{name}: {status}")
