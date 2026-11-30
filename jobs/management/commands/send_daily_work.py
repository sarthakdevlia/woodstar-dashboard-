"""Send each worker their work for the day, at the owner's chosen time, and the day's
birthday and anniversary wishes (jobs.greetings) once that time has come.

Run every 15 minutes by a Render Cron Job (README → "Automatic morning messages"). It does
nothing until the chosen time on a chosen day, then sends once per worker; later runs only
retry a send that failed. The dashboard's own web service sleeps on the free plan, so it
cannot keep the time itself.
"""

from django.core.management.base import BaseCommand

from jobs import greetings, whatsapp


class Command(BaseCommand):
    help = "Send each worker today's work on WhatsApp, if it is time."

    def handle(self, *args, **options):
        for name, status in whatsapp.send_daily_work() + greetings.send_greetings():
            self.stdout.write(f"{name}: {status}")
