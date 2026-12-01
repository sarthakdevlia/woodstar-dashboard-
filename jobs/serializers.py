from django.utils import timezone
from rest_framework import serializers

from .catalog import CATEGORY_BY_KEY, CATEGORY_KEYS, UNITS, unit_of
from .models import Job, JobItem
from .services import audit_text
from .stages import LANG_CHOICES, ROLE_CHOICES, STAGE_KEYS

AUDIT_LIMIT = 100
PHONE = r"^[6-9]\d{9}$"
PHONE_ERROR = {"invalid": "Enter a 10-digit mobile number."}


class ItemSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=CATEGORY_KEYS)
    brand = serializers.CharField(max_length=60, required=False, allow_blank=True)
    thickness = serializers.CharField(max_length=60, required=False, allow_blank=True)
    size = serializers.CharField(max_length=60, required=False, allow_blank=True)
    pack = serializers.CharField(max_length=60, required=False, allow_blank=True)
    qty = serializers.IntegerField(min_value=1, max_value=100000)
    unit = serializers.ChoiceField(choices=UNITS, required=False, allow_blank=True)  # "Other" items only
    # Known when the order is taken: already in the godown, or to be bought. Blank: not checked.
    source = serializers.ChoiceField(choices=[c for c, _ in JobItem.SOURCE_CHOICES], required=False, allow_blank=True)


def _named(items):
    """An item outside the lists has nothing but its name to say what it is."""
    for item in items:
        if item["category"] == "other" and not (item.get("brand") or "").strip():
            raise serializers.ValidationError("Give every \"Other\" item a name.")
    return items


class JobFieldsMixin:
    def validate(self, attrs):
        for name, value in attrs.items():
            if isinstance(value, str):
                attrs[name] = value.strip()
        return attrs


# A birthday or anniversary: month and day, no year. Blank clears it.
DAY_OF_YEAR = r"^((0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01]))?$"
DAY_ERROR = {"invalid": "Pick both the day and the month."}


class JobCreateSerializer(JobFieldsMixin, serializers.ModelSerializer):
    customer_phone = serializers.RegexField(PHONE, error_messages=PHONE_ERROR)
    birthday = serializers.RegexField(DAY_OF_YEAR, error_messages=DAY_ERROR, required=False, allow_blank=True)
    anniversary = serializers.RegexField(DAY_OF_YEAR, error_messages=DAY_ERROR, required=False, allow_blank=True)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0, required=False)
    advance = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0, required=False)
    items = ItemSerializer(many=True, allow_empty=False, max_length=50)

    def validate_items(self, items):
        return _named(items)

    class Meta:
        model = Job
        fields = ["customer_name", "customer_phone", "site", "contractor", "mode", "due", "notes", "lang",
                  "amount", "advance", "items", "birthday", "anniversary"]


class EditItemSerializer(ItemSerializer):
    id = serializers.IntegerField(required=False)  # an item already on the order; none for a new one


class JobUpdateSerializer(JobFieldsMixin, serializers.ModelSerializer):
    customer_phone = serializers.RegexField(PHONE, error_messages=PHONE_ERROR, required=False)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0, required=False)
    advance = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0, required=False)
    items = EditItemSerializer(many=True, required=False, allow_empty=False, max_length=50)
    birthday = serializers.RegexField(DAY_OF_YEAR, error_messages=DAY_ERROR, required=False, allow_blank=True)
    anniversary = serializers.RegexField(DAY_OF_YEAR, error_messages=DAY_ERROR, required=False, allow_blank=True)

    def validate_items(self, items):
        # a partial update would otherwise let an item through without its kind or quantity
        if any("category" not in item or "qty" not in item for item in items):
            raise serializers.ValidationError("Every item needs a kind and a quantity.")
        return _named(items)

    class Meta:
        model = Job
        fields = ["customer_name", "customer_phone", "site", "contractor", "mode", "due", "notes", "lang", "amount", "advance",
                  "items", "birthday", "anniversary"]


def _stamp(dt):
    return timezone.localtime(dt).isoformat()


def _purchase_of(item):
    """The purchase bringing this item in, as the order shows it; None before one is placed."""
    p = item.purchase
    if p is None:
        return None
    return {"id": p.id, "code": p.code, "supplier": p.supplier.name, "status": p.status,
            "expected": p.expected.isoformat() if p.expected else None}


def job_to_dict(job, user, detail=False):
    ticks = {t.stage: {"by": t.done_by_name, "at": _stamp(t.done_at)} for t in job.ticks.all()}
    data = {
        "no": job.code,
        "number": job.number,
        "customer": {"name": job.customer_name, "phone": job.customer_phone},
        "site": job.site,
        "contractor": job.contractor,
        "mode": job.mode,
        "due": job.due.isoformat(),
        "notes": job.notes,
        "lang": job.lang,
        "items": [
            {"id": i.id, "cat": i.category, "qty": i.qty, "unit": unit_of(i), "source": i.source, "purchase": _purchase_of(i),
             "delivered": sum(line.qty for line in i.delivery_lines.all()),
             **{f: getattr(i, f) for f in CATEGORY_BY_KEY[i.category]["fields"] if f != "qty"}}
            for i in job.items.all()
        ],
        "stages": {key: ticks.get(key) for key in STAGE_KEYS},
        "createdAt": _stamp(job.created_at),
        "track": f"/t/{job.track_token}/",
    }
    if user.is_owner:
        data["amount"] = float(job.amount)
        data["advance"] = float(job.advance)
    if detail:
        data["deliveries"] = [
            {"id": d.id, "by": d.by_name, "at": _stamp(d.at),
             "lines": [{"item_id": line.item_id, "qty": line.qty} for line in d.lines.all()]}
            for d in job.deliveries.all()]
        entries = list(job.audit.all().order_by("-created_at", "-id")[:AUDIT_LIMIT])
        data["log"] = [{"txt": f"{e.actor_name} {audit_text(e)}", "at": _stamp(e.created_at)} for e in reversed(entries)]
    return data


class DutySerializer(serializers.Serializer):
    user_id = serializers.IntegerField(min_value=1)
    stage = serializers.ChoiceField(choices=STAGE_KEYS)
    on = serializers.BooleanField()


class WorkScheduleSerializer(serializers.Serializer):
    on = serializers.BooleanField()
    time = serializers.TimeField(input_formats=["%H:%M"])
    days = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6), max_length=7)


class SentSerializer(serializers.Serializer):
    user_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=200)


class MessageSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["thanks", "update"])


class CustomerSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    address = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class GreetingsSerializer(serializers.Serializer):
    on = serializers.BooleanField()


class DeliveryLineSerializer(serializers.Serializer):
    item_id = serializers.IntegerField(min_value=1)
    qty = serializers.IntegerField(min_value=0, max_value=100000)


class DeliverySerializer(serializers.Serializer):
    lines = DeliveryLineSerializer(many=True, allow_empty=False, max_length=50)
    notify = serializers.BooleanField(default=True)


class DeliveryEditSerializer(DeliverySerializer):
    # a correction does not message the customer again unless asked
    notify = serializers.BooleanField(default=False)


class SourceSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=[c for c, _ in JobItem.SOURCE_CHOICES], allow_blank=True)


class SupplierSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80, trim_whitespace=True)
    phone = serializers.RegexField(PHONE, error_messages=PHONE_ERROR, required=False, allow_blank=True, default="")


class PurchaseSerializer(serializers.Serializer):
    supplier_id = serializers.IntegerField(min_value=1)
    item_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=100)
    expected = serializers.DateField(required=False, allow_null=True, default=None)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="", trim_whitespace=True)


class ReplySerializer(serializers.Serializer):
    # 4096 is WhatsApp's own limit for a text message.
    body = serializers.CharField(max_length=4096, trim_whitespace=True)


class WordingSerializer(serializers.Serializer):
    body = serializers.CharField(max_length=2000, trim_whitespace=True)


class StaffCreateSerializer(serializers.Serializer):
    username = serializers.RegexField(r"^[a-zA-Z0-9_.-]{3,30}$", error_messages={
        "invalid": "3–30 letters, numbers, dots, dashes or underscores."})
    name = serializers.CharField(max_length=80, trim_whitespace=True)
    role = serializers.ChoiceField(choices=ROLE_CHOICES)
    phone = serializers.RegexField(PHONE, error_messages=PHONE_ERROR, required=False, allow_blank=True)
    lang = serializers.ChoiceField(choices=LANG_CHOICES, required=False)
    password = serializers.CharField(min_length=8, max_length=128, trim_whitespace=False)


class StaffUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80, trim_whitespace=True, required=False)
    role = serializers.ChoiceField(choices=ROLE_CHOICES, required=False)
    phone = serializers.RegexField(PHONE, error_messages=PHONE_ERROR, required=False, allow_blank=True)
    lang = serializers.ChoiceField(choices=LANG_CHOICES, required=False)
    is_active = serializers.BooleanField(required=False)
    password = serializers.CharField(min_length=8, max_length=128, trim_whitespace=False, required=False)


def staff_to_dict(user):
    return {"id": user.id, "username": user.username, "name": user.name, "role": user.role, "title": user.title,
            "phone": user.phone, "lang": user.lang, "is_active": user.is_active}


def worker_to_dict(user):
    return {"id": user.id, "name": user.name, "phone": user.phone, "lang": user.lang}


def me_to_dict(user):
    return {"id": user.id, "name": user.name, "role": user.role, "title": user.title, "is_owner": user.is_owner}
