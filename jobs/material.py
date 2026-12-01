"""Material for customer orders: which items are already in the godown, which are bought
from a supplier, and the purchases that bring them in.

An item starts "not checked". Whoever takes the order, orders from suppliers or receives
material marks it in stock or from a supplier; a purchase gathers items for one supplier,
is ordered, then received. Nothing here ticks an order's steps — "Material ordered" and
"Material ready" stay the staff's own ticks.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .catalog import CATEGORY_BY_KEY, item_line, item_name, unit_of
from .models import AuditEntry, Delivery, DeliveryLine, Job, JobItem, Purchase, Supplier
from .permissions import check_delivery, check_material
from .services import Denied, duties_of

SUPPLIERS_MAX = 200
PURCHASE_ITEMS_MAX = 100
# A received purchase stays on the screen this long, then only its orders remember it.
RECEIVED_VISIBLE = timedelta(days=14)
SOURCE_SAID = {JobItem.UNCHECKED: "not checked", JobItem.STOCK: "in stock", JobItem.SUPPLIER: "on order"}


def allowed(user):
    return check_material(user.is_owner, duties_of(user)) is None


def _require(user):
    reason = check_material(user.is_owner, duties_of(user))
    if reason:
        raise Denied(reason)


def _audit(item, user, detail):
    AuditEntry.objects.create(job_id=item.job_id, actor=user, actor_name=user.name,
                              action=AuditEntry.MATERIAL, detail=detail[:255])


# ---------------------------------------------------------------- items

@transaction.atomic
def set_source(user, item_id, source):
    """Mark one item in stock, from a supplier, or back to not checked. Returns its order's number."""
    _require(user)
    item = JobItem.objects.select_for_update().get(pk=item_id)
    if item.source == source:
        return item.job.number
    if item.purchase_id:
        raise Denied(f"It is on {item.purchase.code} already. Cancel that purchase first.")
    item.source = source
    item.save(update_fields=["source"])
    _audit(item, user, f"marked {item_line(item)} as {SOURCE_SAID[source]}")
    return item.job.number


# ---------------------------------------------------------------- deliveries, in parts

LISTED = 5  # items named in one sentence to the customer; the tracking page shows them all


def delivered_of(item):
    """How many of this item have reached the customer, over all deliveries."""
    return sum(line.qty for line in item.delivery_lines.all())


_unit = unit_of


@transaction.atomic
def record_delivery(user, job_number, lines):
    """Record what is going to the customer now: `lines` is [{"item_id", "qty"}]. Each quantity
    is at most what is still to come. Never ticks the order's "Delivered" step."""
    reason = check_delivery(user.is_owner, duties_of(user))
    if reason:
        raise Denied(reason)
    job = Job.objects.select_for_update().get(number=job_number)
    items = {item.id: item for item in job.items.prefetch_related("delivery_lines")}
    going = []
    for line in lines:
        if not line["qty"]:
            continue
        item = items.get(line["item_id"])
        if item is None:
            raise Denied("Some of those items are no longer on the order. Refresh and try again.")
        left = item.qty - delivered_of(item)
        if line["qty"] > left:
            raise Denied(f"Only {left} {_unit(item)} of {item_name(item)} are left to deliver.")
        going.append((item, line["qty"]))
    if not going:
        raise Denied("Enter how many of each item are going now.")
    delivery = Delivery.objects.create(job=job, by=user, by_name=user.name)
    DeliveryLine.objects.bulk_create([DeliveryLine(delivery=delivery, item=item, qty=qty) for item, qty in going])
    said = "; ".join(f"{item_name(item)} — {qty} of {item.qty} {_unit(item)}" for item, qty in going)
    AuditEntry.objects.create(job=job, actor=user, actor_name=user.name, action=AuditEntry.MATERIAL, detail=f"delivered {said}"[:255])
    return delivery


def _when(delivery):
    when = timezone.localtime(delivery.at)
    return f"{when.day} {when:%b}, {when:%I:%M %p}"


@transaction.atomic
def edit_delivery(user, delivery_id, lines):
    """Correct a delivery already saved: `lines` is [{"item_id", "qty"}], the new quantity of
    each item in this delivery (0 takes it off). Anyone who may record a delivery may correct
    one. Returns (order number, the delivery, or None when nothing was left on it)."""
    reason = check_delivery(user.is_owner, duties_of(user))
    if reason:
        raise Denied(reason)
    found = Delivery.objects.filter(pk=delivery_id).values_list("job_id", flat=True).first()
    if found is None:
        raise Denied("That delivery is no longer there. Refresh and try again.")
    job = Job.objects.select_for_update().get(pk=found)
    delivery = Delivery.objects.get(pk=delivery_id)
    items = {item.id: item for item in job.items.prefetch_related("delivery_lines")}
    mine = {line.item_id: line for line in delivery.lines.all()}
    said = []
    for line in lines:
        item = items.get(line["item_id"])
        if item is None:
            raise Denied("Some of those items are no longer on the order. Refresh and try again.")
        had = mine[item.id].qty if item.id in mine else 0
        if line["qty"] == had:
            continue
        most = item.qty - delivered_of(item) + had
        if line["qty"] > most:
            raise Denied(f"At most {most} {_unit(item)} of {item_name(item)} can be in this delivery.")
        if item.id in mine and line["qty"]:
            mine[item.id].qty = line["qty"]
            mine[item.id].save(update_fields=["qty"])
        elif item.id in mine:
            mine.pop(item.id).delete()
        else:
            mine[item.id] = DeliveryLine.objects.create(delivery=delivery, item=item, qty=line["qty"])
        said.append(f"{item_name(item)} {had} → {line['qty']} {_unit(item)}")
    if not said:
        raise Denied("Nothing was changed.")
    detail = f"changed the delivery of {_when(delivery)}: " + "; ".join(said)
    AuditEntry.objects.create(job=job, actor=user, actor_name=user.name, action=AuditEntry.MATERIAL, detail=detail[:255])
    if not mine:  # every quantity set to 0: there is no delivery left
        delivery.delete()
        return job.number, None
    return job.number, delivery


@transaction.atomic
def remove_delivery(user, delivery_id):
    """Take back a delivery recorded by mistake. Returns its order's number."""
    if not user.is_owner:
        raise Denied("Only the owner can remove a delivery.")
    delivery = Delivery.objects.select_related("job").get(pk=delivery_id)
    AuditEntry.objects.create(job=delivery.job, actor=user, actor_name=user.name, action=AuditEntry.MATERIAL,
                              detail=f"removed the delivery of {_when(delivery)}")
    number = delivery.job.number
    delivery.delete()
    return number


def _listed(parts, hindi):
    more = len(parts) - LISTED
    text = "; ".join(parts[:LISTED])
    if more > 0:
        text += f" और {more} और" if hindi else f" and {more} more"
    return text


def delivery_words(job, delivery=None, hindi=False):
    """{"delivered", "pending"} as the customer reads them: what went in `delivery` (or, with
    none, everything so far), e.g. "Plywood: Excelent · 12 mm · 7 × 3 ft — 40 of 70 sheets",
    and what is still to come, e.g. "… — 30 sheets; Laminate: … — 50 sheets (on order)"."""
    items = list(job.items.all())
    if delivery is not None:
        went = [(line.item, line.qty) for line in delivery.lines.select_related("item")]
    else:
        went = [(item, delivered_of(item)) for item in items if delivered_of(item)]
    of = (lambda i, q: f"{item_name(i)} — {i.qty} में से {q} {_unit(i)}") if hindi else (lambda i, q: f"{item_name(i)} — {q} of {i.qty} {_unit(i)}")

    def still(item):
        left = item.qty - delivered_of(item)
        on_order = item.source == JobItem.SUPPLIER and not (item.purchase and item.purchase.status == Purchase.RECEIVED)
        return f"{item_name(item)} — {left} {_unit(item)}" + ((" (ऑर्डर पर)" if hindi else " (on order)") if on_order else "")

    pending = [still(i) for i in items if i.qty > delivered_of(i)]
    nothing = "कुछ नहीं, आपका पूरा ऑर्डर पहुँच गया" if hindi else "nothing, your whole order has reached you"
    return {"delivered": _listed([of(i, q) for i, q in went], hindi), "pending": _listed(pending, hindi) or nothing}


def is_part_delivered(job):
    """Some of the order has reached the customer, some has not, and the Delivered step is not ticked."""
    items = list(job.items.all())
    gone = sum(delivered_of(i) for i in items)
    return 0 < gone < sum(i.qty for i in items) and not any(t.stage == "delivered" for t in job.ticks.all())


def part_delivered(job, hindi=False):
    """The order's status while it goes in parts, for an order update or a customer who asks:
    "Partly delivered. Delivered so far: …. Still to come: …". None otherwise."""
    if not is_part_delivered(job):
        return None
    words = delivery_words(job, hindi=hindi)
    if hindi:
        return f"आंशिक डिलीवरी। अब तक पहुँचा: {words['delivered']}। बाकी: {words['pending']}"
    return f"Partly delivered. Delivered so far: {words['delivered']}. Still to come: {words['pending']}"


# ---------------------------------------------------------------- suppliers

def save_supplier(user, name, phone, supplier_id=None):
    _require(user)
    if supplier_id is None:
        if Supplier.objects.count() >= SUPPLIERS_MAX:
            raise Denied(f"The list holds {SUPPLIERS_MAX} suppliers.")
        if Supplier.objects.filter(name__iexact=name).exists():
            raise Denied(f"{name} is already on the list.")
        return Supplier.objects.create(name=name, phone=phone)
    supplier = Supplier.objects.get(pk=supplier_id)
    if Supplier.objects.filter(name__iexact=name).exclude(pk=supplier.pk).exists():
        raise Denied(f"{name} is already on the list.")
    supplier.name, supplier.phone = name, phone
    supplier.save(update_fields=["name", "phone"])
    return supplier


# ---------------------------------------------------------------- purchases

@transaction.atomic
def place(user, supplier_id, item_ids, expected=None, note=""):
    """Order these items from one supplier. Each item may be on one purchase at a time."""
    _require(user)
    supplier = Supplier.objects.get(pk=supplier_id)
    ids = list(dict.fromkeys(item_ids))
    if not ids:
        raise Denied("Choose the items to order.")
    if len(ids) > PURCHASE_ITEMS_MAX:
        raise Denied(f"One purchase holds at most {PURCHASE_ITEMS_MAX} items.")
    items = list(JobItem.objects.select_for_update().filter(pk__in=ids).select_related("job"))
    if len(items) != len(ids):
        raise Denied("Some of those items are no longer there. Refresh and try again.")
    taken = [i for i in items if i.purchase_id]
    if taken:
        raise Denied(f"{item_line(taken[0])} for {taken[0].job.code} has been ordered already.")
    purchase = Purchase.objects.create(supplier=supplier, expected=expected, note=note, created_by_name=user.name)
    for item in items:
        item.source, item.purchase = JobItem.SUPPLIER, purchase
        item.save(update_fields=["source", "purchase"])
        _audit(item, user, f"ordered {item_line(item)} from {supplier.name} ({purchase.code})")
    return purchase


def _open_purchase(purchase_id):
    purchase = Purchase.objects.select_for_update().select_related("supplier").get(pk=purchase_id)
    if purchase.status != Purchase.ORDERED:
        raise Denied(f"{purchase.code} has been received already.")
    return purchase


@transaction.atomic
def receive(user, purchase_id):
    """The material is in. The orders' own "Material ready" ticks stay with the staff."""
    _require(user)
    purchase = _open_purchase(purchase_id)
    purchase.status, purchase.received_at, purchase.received_by_name = Purchase.RECEIVED, timezone.now(), user.name
    purchase.save(update_fields=["status", "received_at", "received_by_name"])
    for item in purchase.items.all():
        _audit(item, user, f"received {item_line(item)} from {purchase.supplier.name} ({purchase.code})")
    return purchase


@transaction.atomic
def cancel(user, purchase_id):
    """Call off a purchase still waiting: its items go back on the to-order list."""
    _require(user)
    purchase = _open_purchase(purchase_id)
    for item in purchase.items.all():
        _audit(item, user, f"cancelled {purchase.code} for {item_line(item)}")
    purchase.items.update(purchase=None)
    purchase.delete()


# ---------------------------------------------------------------- what the screen shows

def _stamp(dt):
    return timezone.localtime(dt).isoformat() if dt else None


def supplier_to_dict(supplier):
    return {"id": supplier.id, "name": supplier.name, "phone": supplier.phone}


def purchase_to_dict(purchase):
    return {
        "id": purchase.id, "code": purchase.code, "status": purchase.status,
        "supplier": supplier_to_dict(purchase.supplier),
        "expected": purchase.expected.isoformat() if purchase.expected else None,
        "note": purchase.note,
        "created_by": purchase.created_by_name, "created_at": _stamp(purchase.created_at),
        "received_by": purchase.received_by_name, "received_at": _stamp(purchase.received_at),
        "items": [{"id": i.id, "line": item_line(i), "job": i.job.code} for i in purchase.items.all()],
    }


def state(user):
    """The Material screen: the supplier list and the purchases still worth showing."""
    if not allowed(user):
        return {"allowed": False, "suppliers": [], "purchases": []}
    recent = timezone.now() - RECEIVED_VISIBLE
    purchases = (Purchase.objects.filter(status=Purchase.ORDERED) | Purchase.objects.filter(received_at__gte=recent))
    purchases = purchases.select_related("supplier").prefetch_related("items__job").order_by("-created_at", "-id")[:200]
    return {
        "allowed": True,
        "suppliers": [supplier_to_dict(s) for s in Supplier.objects.all()[:SUPPLIERS_MAX]],
        "purchases": [purchase_to_dict(p) for p in purchases],
    }
