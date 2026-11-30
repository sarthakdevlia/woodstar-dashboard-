"""Birthday and anniversary wishes, sent by themselves on the day from the shop's number.

The dates are kept per customer, by phone number (models.Customer), entered on an order. The
morning run (manage.py send_daily_work) sends them once the owner's morning time has come,
every day of the week, once per customer, occasion and year, while the owner has them
switched on. WhatsApp counts wishes as marketing messages.
"""

import logging

from django.db import transaction
from django.utils import timezone

from . import services, whatsapp
from .catalog import SHOP
from .models import Customer, GreetingSent
from .services import Denied
from .whatsapp_client import WhatsAppSendError

log = logging.getLogger(__name__)
TRIES = 3
KINDS = (GreetingSent.BIRTHDAY, GreetingSent.ANNIVERSARY)


def clean_date(value):
    """"MM-DD" or "" — what the order form sends."""
    return (value or "").strip()


def save_customer(job, birthday=None, anniversary=None):
    """Keep the customer behind an order: their name and language from it, and the dates when
    given (None leaves a date as it was, "" clears it)."""
    customer, _ = Customer.objects.get_or_create(phone=job.customer_phone, defaults={"name": job.customer_name})
    customer.name, customer.lang = job.customer_name, job.lang
    if birthday is not None:
        customer.birthday = clean_date(birthday)
    if anniversary is not None:
        customer.anniversary = clean_date(anniversary)
    customer.save()
    return customer


def dates_for(phone):
    customer = Customer.objects.filter(phone=phone).first()
    return {"birthday": customer.birthday, "anniversary": customer.anniversary} if customer else {"birthday": "", "anniversary": ""}


def set_on(actor, on):
    if not actor.is_owner:
        raise Denied("Only the owner can switch the wishes on or off.")
    with transaction.atomic():
        plan = services.work_schedule()
        plan.greetings_on = on
        plan.save()


def _today_keys(day):
    """The "MM-DD" dates celebrated today: 29 February falls on the 28th in other years."""
    keys = [f"{day:%m-%d}"]
    if keys[0] == "02-28" and not (day.year % 4 == 0 and (day.year % 100 != 0 or day.year % 400 == 0)):
        keys.append("02-29")
    return keys


def send_greetings(now=None):
    """Send today's wishes, once each. Returns [(name, status)] for the run's log."""
    now = timezone.localtime(now or timezone.now())
    plan = services.work_schedule()
    if not plan.greetings_on:
        return [("wishes", "switched off")]
    if now.time() < plan.send_at:
        return [("wishes", "not time yet")]
    if not whatsapp.ready():
        return [("wishes", "WhatsApp sending is not set up yet.")]
    day, results = now.date(), []
    for kind in KINDS:
        if whatsapp.approved_row(kind, "en") is None and whatsapp.approved_row(kind, "hi") is None:
            results.append((kind, "not approved by WhatsApp yet"))
            continue
        for customer in Customer.objects.filter(**{f"{kind}__in": _today_keys(day)}).order_by("name"):
            done = GreetingSent.objects.filter(customer=customer, kind=kind, year=day.year).first()
            if done and (done.status == GreetingSent.SENT or done.attempts >= TRIES):
                continue
            status, detail = _send(customer, kind)
            GreetingSent.objects.update_or_create(customer=customer, kind=kind, year=day.year, defaults={
                "status": status, "detail": detail[:300], "at": timezone.now(),
                "attempts": (done.attempts if done else 0) + 1})
            results.append((f"{customer.name} ({kind})", status))
    return results


def _send(customer, kind):
    row = whatsapp.approved_row(kind, customer.lang)
    values = {"name": customer.name, "shop": SHOP["name"]}
    try:
        whatsapp.client().send_template(whatsapp.settings.WHATSAPP_APP_ID, "91" + customer.phone, row.element_name, row.lang,
                                        [whatsapp._param(values[name]) for name in row.params.split(",") if name])
    except WhatsAppSendError as exc:
        log.warning("%s wish to %s not sent: %s", kind, customer.phone[-4:], exc)
        return GreetingSent.FAILED, str(exc)
    return GreetingSent.SENT, ""
