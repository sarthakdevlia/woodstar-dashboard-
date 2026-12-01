import secrets
from datetime import time

from django.conf import settings
from django.db import models
from django.utils import timezone

from .catalog import CATEGORIES
from .stages import LANG_CHOICES, STAGE_CHOICES


def new_track_token():
    # 96 random bits: the tracking link is the only thing a customer needs, so it must not be guessable.
    return secrets.token_urlsafe(12)


class Job(models.Model):
    PICKUP, DELIVERY = "Pickup", "Delivery"
    MODE_CHOICES = [(PICKUP, PICKUP), (DELIVERY, DELIVERY)]

    number = models.PositiveIntegerField(unique=True)
    customer_name = models.CharField(max_length=120)
    customer_phone = models.CharField(max_length=10)
    site = models.CharField(max_length=120, blank=True)
    contractor = models.CharField(max_length=80, blank=True)
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default=PICKUP)
    due = models.DateField()
    notes = models.CharField(max_length=500, blank=True)
    # The language this customer's WhatsApp messages go in.
    lang = models.CharField(max_length=2, choices=LANG_CHOICES, default="en")
    # Owner-only. Never serialised for workers or shown on the tracking page.
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    advance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    track_token = models.CharField(max_length=32, unique=True, default=new_track_token)
    # Moves whenever a step is ticked or undone.
    stage_changed_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "jobs"
        ordering = ["number"]

    @property
    def code(self):
        return f"WS-{self.number}"

    def __str__(self):
        return f"{self.code} {self.customer_name}"


class DeletedOrder(models.Model):
    """An order the owner deleted for good. Only its number is kept, so no later order is given
    a number a customer has already been sent."""

    number = models.PositiveIntegerField(unique=True)
    deleted_by_name = models.CharField(max_length=80)
    deleted_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "deleted_orders"


class Supplier(models.Model):
    """Someone WoodStar buys from. Kept by name so a purchase still reads after an edit."""

    name = models.CharField(max_length=80)
    # 10-digit mobile, for the WhatsApp button; optional.
    phone = models.CharField(max_length=10, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "suppliers"
        ordering = ["name"]


class Purchase(models.Model):
    """Material ordered from one supplier for one or more customer orders' items. It is
    ordered, then received; a purchase still waiting can be cancelled (deleted), which puts
    its items back on the to-order list."""

    ORDERED, RECEIVED = "ordered", "received"
    STATUS_CHOICES = [(ORDERED, "Ordered"), (RECEIVED, "Received")]

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="purchases")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=ORDERED)
    expected = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    created_by_name = models.CharField(max_length=80)
    created_at = models.DateTimeField(default=timezone.now)
    received_by_name = models.CharField(max_length=80, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "purchases"
        ordering = ["-created_at", "-id"]

    @property
    def code(self):
        return f"PO-{self.id}"


class JobItem(models.Model):
    # Where the item comes from: not decided yet, already in the godown, or bought from a supplier.
    UNCHECKED, STOCK, SUPPLIER = "", "stock", "supplier"
    SOURCE_CHOICES = [(UNCHECKED, "Not checked"), (STOCK, "In stock"), (SUPPLIER, "On order")]

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="items")
    category = models.CharField(max_length=20, choices=[(c["key"], c["label"]) for c in CATEGORIES])
    brand = models.CharField(max_length=60, blank=True)
    thickness = models.CharField(max_length=60, blank=True)
    size = models.CharField(max_length=60, blank=True)
    pack = models.CharField(max_length=60, blank=True)
    qty = models.PositiveIntegerField()
    # What an "Other" item is counted in (kg, metres, …). Blank: its category's own unit.
    unit = models.CharField(max_length=20, blank=True)
    position = models.PositiveSmallIntegerField(default=0)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default=UNCHECKED, blank=True)
    # The purchase bringing it in, once one has been placed. Only for items from a supplier.
    purchase = models.ForeignKey(Purchase, null=True, blank=True, on_delete=models.SET_NULL, related_name="items")

    class Meta:
        db_table = "job_items"
        ordering = ["position", "id"]


class Delivery(models.Model):
    """One trip's worth of an order handed to the customer: which items, how many of each. An
    order may go in several; the order's own "Delivered" step is still ticked by staff."""

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="deliveries")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    by_name = models.CharField(max_length=80)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "deliveries"
        ordering = ["at", "id"]


class DeliveryLine(models.Model):
    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(JobItem, on_delete=models.CASCADE, related_name="delivery_lines")
    qty = models.PositiveIntegerField()

    class Meta:
        db_table = "delivery_lines"
        ordering = ["id"]


class StageTick(models.Model):
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="ticks")
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES)
    done_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    done_by_name = models.CharField(max_length=80)
    done_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "stage_ticks"
        constraints = [models.UniqueConstraint(fields=["job", "stage"], name="one_tick_per_stage")]


class AuditEntry(models.Model):
    """Append-only. Nothing in the app updates or deletes these rows."""

    CREATED, EDITED, TICKED, REVERSED = "created", "edited", "ticked", "reversed"
    # A WhatsApp message to the customer went out, or could not; `detail` says which and why.
    MESSAGED, MESSAGE_FAILED = "messaged", "message_failed"
    # Material for one of its items: marked in stock, ordered from a supplier, received… `detail` says what.
    MATERIAL = "material"
    ACTION_CHOICES = [(a, a) for a in (CREATED, EDITED, TICKED, REVERSED, MESSAGED, MESSAGE_FAILED, MATERIAL)]

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="audit")
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES, blank=True)
    detail = models.CharField(max_length=255, blank=True)
    # Name is copied so the trail still reads correctly after a staff account is removed.
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    actor_name = models.CharField(max_length=80)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "audit_entries"
        ordering = ["created_at", "id"]


class RosterDay(models.Model):
    """A day whose duties have been set. Its existence, even with no Duty rows, means
    'decided for this day', so a new day copies the last decided one exactly once."""

    day = models.DateField(unique=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "roster_days"


class Duty(models.Model):
    """One worker is on one step for one day."""

    day = models.DateField(db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="duties")
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES)

    class Meta:
        db_table = "duties"
        constraints = [models.UniqueConstraint(fields=["day", "user", "stage"], name="one_duty_per_worker_step_day")]


class WorkSent(models.Model):
    """The owner sent this worker their work message for this day."""

    day = models.DateField(db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    sent_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "work_sent"
        constraints = [models.UniqueConstraint(fields=["day", "user"], name="one_work_message_per_worker_day")]


class Customer(models.Model):
    """A customer, known by their phone number across all their orders: the dates the shop
    sends wishes on. Name and language follow their latest order."""

    phone = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=120)
    lang = models.CharField(max_length=2, choices=LANG_CHOICES, default="en")
    birthday = models.CharField(max_length=5, blank=True)      # "MM-DD", no year
    anniversary = models.CharField(max_length=5, blank=True)   # "MM-DD"
    # Set by the owner in the Directory; until then the Directory shows their latest order's site.
    address = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "customers"


class GreetingSent(models.Model):
    """A birthday or anniversary wish, at most one per customer, occasion and year."""

    BIRTHDAY, ANNIVERSARY = "birthday", "anniversary"
    SENT, FAILED = "sent", "failed"
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="greetings")
    kind = models.CharField(max_length=12, choices=[(BIRTHDAY, "Birthday"), (ANNIVERSARY, "Anniversary")])
    year = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=[(SENT, "Sent"), (FAILED, "Failed")])
    detail = models.CharField(max_length=300, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "greetings_sent"
        constraints = [models.UniqueConstraint(fields=["customer", "kind", "year"], name="one_wish_per_occasion_year")]


class WorkSchedule(models.Model):
    """When each worker's work goes to them by itself, from the shop's number. One row; the
    owner sets it on Today's team. `days` holds the weekdays as digits, Monday = 0."""

    on = models.BooleanField(default=False)
    send_at = models.TimeField(default=time(9, 0))
    days = models.CharField(max_length=7, default="012345")
    # Birthday and anniversary wishes, at the same morning time, every day of the week.
    greetings_on = models.BooleanField(default=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "work_schedule"


class DailyWork(models.Model):
    """What the automatic morning message did for one worker on one day. Its row is what
    stops a second message the same day, whatever the duties do after it went."""

    SENT, NOTHING, NO_DUTY, NO_PHONE, FAILED = "sent", "nothing", "no_duty", "no_phone", "failed"
    STATUS_CHOICES = [(SENT, "Sent"), (NOTHING, "Nothing waiting"), (NO_DUTY, "No duty"),
                      (NO_PHONE, "No WhatsApp number"), (FAILED, "Could not send")]

    day = models.DateField(db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    detail = models.CharField(max_length=300, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "daily_work"
        constraints = [models.UniqueConstraint(fields=["day", "user"], name="one_daily_work_per_worker_day")]


class MessageWording(models.Model):
    """The shop's own wording for one message in one language. No row means the standard
    wording from catalog.TEMPLATE_DEFAULTS."""

    key = models.CharField(max_length=20)
    lang = models.CharField(max_length=2, choices=LANG_CHOICES)
    body = models.CharField(max_length=700)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "message_wordings"
        constraints = [models.UniqueConstraint(fields=["key", "lang"], name="one_wording_per_message_language")]


class WhatsAppTemplate(models.Model):
    """One message wording submitted to WhatsApp for approval, and where that stands.

    `key` is the message ("thanks", "update"); `element_name` is the name it was submitted
    under. One row per language and version: an approved template's words cannot be edited,
    so new wording is a new template (version 2, 3…) and the approved one stays in use until
    the new one is approved too."""

    PENDING, APPROVED, REJECTED, FAILED = "pending", "approved", "rejected", "failed"
    STATUS_CHOICES = [
        (PENDING, "Waiting for WhatsApp's approval"), (APPROVED, "Approved"), (REJECTED, "Rejected"),
        (FAILED, "Not submitted"),  # the provider refused the submission itself
    ]

    key = models.CharField(max_length=20)
    lang = models.CharField(max_length=2, choices=LANG_CHOICES)
    version = models.PositiveSmallIntegerField(default=1)
    element_name = models.CharField(max_length=120)
    # The wording as submitted, blanks as {{1}}, {{2}}…, and which blank each number is
    # ("name,job,status,link,shop"), in the order they first appear.
    content = models.CharField(max_length=1024)
    params = models.CharField(max_length=80)
    provider_id = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING)
    # WhatsApp's reason for a rejection, or the provider's error on a failed submission.
    reason = models.CharField(max_length=500, blank=True)
    checked_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "whatsapp_templates"
        ordering = ["key", "lang", "version"]
        constraints = [models.UniqueConstraint(fields=["key", "lang", "version"], name="one_template_per_message_language_version")]


class IncomingMessage(models.Model):
    """A WhatsApp message a customer sent to the shop's number. Kept so a delivery that
    Gupshup repeats is answered once, and so replies to one phone can be spaced out."""

    wa_message_id = models.CharField(max_length=200, unique=True)
    phone = models.CharField(max_length=20, db_index=True)
    text = models.CharField(max_length=500, blank=True)
    # What was sent back: "status", "not_found", or "" when no reply went (spaced out, or it failed).
    replied = models.CharField(max_length=20, blank=True)
    received_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "incoming_messages"


class IncomingLink(models.Model):
    """Set once the shop's number has been told to deliver its incoming messages here."""

    callback_url = models.CharField(max_length=300)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "incoming_links"
