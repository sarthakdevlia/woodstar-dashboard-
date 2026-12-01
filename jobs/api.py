from datetime import timedelta

from django.db.models import Exists, OuterRef
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view

from staff import services as staff_services
from staff.models import User

from . import chats, directory, greetings, material, reports, services, whatsapp
from .catalog import TEMPLATE_DEFAULTS
from .models import Job, StageTick
from .permissions import check_chats
from .responses import fail, ok
from .serializers import (
    DutySerializer, JobCreateSerializer, JobUpdateSerializer, MessageSerializer, PurchaseSerializer, ReplySerializer,
    CustomerSerializer, DeliveryEditSerializer, DeliverySerializer, GreetingsSerializer, SentSerializer, SourceSerializer, StaffCreateSerializer, StaffUpdateSerializer, SupplierSerializer,
    WordingSerializer, WorkScheduleSerializer, job_to_dict, me_to_dict, staff_to_dict, worker_to_dict,
)
from .stages import STAGE_KEYS, WORKER

# Delivered orders stay on the board for two weeks, then only show with scope=all.
DELIVERED_VISIBLE_DAYS = 31   # enough for Plyboard's "This month"; older ones via "Show them" and Reports
JOBS_MAX = 500
STAFF_MAX = 200


def _validated(serializer_class, data, **kwargs):
    serializer = serializer_class(data=data, **kwargs)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


@api_view(["GET"])
def report_summary(request):
    if not request.user.is_owner:
        return fail("Reports are for the owner.", code=status.HTTP_403_FORBIDDEN)
    return ok(reports.summary("month" if request.query_params.get("period") == "month" else "week"))


@api_view(["GET"])
def directory_list(request):
    return ok({"results": directory.entries(request.user)})


@api_view(["GET", "PATCH"])
def directory_entry(request, phone):
    if request.method == "PATCH":
        data = _validated(CustomerSerializer, request.data)
        directory.update(request.user, phone, data["name"].strip(), data["address"].strip())
    customer, jobs = directory.detail(request.user, phone)
    return ok({"customer": customer, "orders": [job_to_dict(j, request.user) for j in jobs]},
              "Saved." if request.method == "PATCH" else "OK")


@api_view(["GET"])
def customer(request, phone):
    """The dates already known for a phone number, to fill in a new order's form."""
    return ok(greetings.dates_for(phone))


@api_view(["PUT"])
def whatsapp_greetings(request):
    greetings.set_on(request.user, _validated(GreetingsSerializer, request.data)["on"])
    on = services.work_schedule().greetings_on
    return ok(_whatsapp_state(), "Wishes switched on: they go by themselves on the day." if on else "Wishes switched off.")


def _job_detail(request, number):
    job = Job.objects.prefetch_related("ticks", "items__purchase__supplier", "items__delivery_lines",
                                       "deliveries__lines").get(number=number)
    data = job_to_dict(job, request.user, detail=True)
    data["customer"].update(greetings.dates_for(job.customer_phone))   # for the edit form
    return data


def _team():
    """Who is on the team today, their duties, who has been sent their work, and when the
    morning message goes by itself."""
    day = services.today()
    roster = services.roster_for(day)
    sent = services.sent_for(day)
    plan = services.work_schedule()
    workers = User.objects.filter(role=WORKER, is_active=True)[:STAFF_MAX]
    owners = services.owners()[:STAFF_MAX]
    return {
        "workers": [worker_to_dict(w) for w in workers],
        "owners": [worker_to_dict(o) for o in owners],
        # an owner's "duties" here are the steps of their own morning message
        "roster": {**{str(uid): steps for uid, steps in roster.items()},
                   **{str(o.id): services.owner_steps(o) for o in owners}},
        "sent": {str(uid): {"at": timezone.localtime(at).isoformat()} for uid, at in sent.items()},
        "auto": {
            "on": plan.on, "time": plan.send_at.strftime("%H:%M"), "days": [int(d) for d in plan.days],
            "times": [t.strftime("%H:%M") for t in services.WORK_TIMES],
            "approved": bool(whatsapp.approved_row("work", "en") or whatsapp.approved_row("work", "hi")),
            "today": {str(row.user_id): {"status": row.status, "detail": row.detail,
                                         "at": timezone.localtime(row.at).isoformat()}
                      for row in services.daily_work_for(day).values()},
        },
    }


def _jobs(request):
    qs = Job.objects.prefetch_related("ticks", "items__purchase__supplier", "items__delivery_lines")
    if request.query_params.get("scope") != "all":
        cutoff = timezone.now() - timedelta(days=DELIVERED_VISIBLE_DAYS)
        old = StageTick.objects.filter(job=OuterRef("pk"), stage=STAGE_KEYS[-1], done_at__lt=cutoff)
        qs = qs.exclude(Exists(old))
    return [job_to_dict(j, request.user) for j in qs.order_by("-number")[:JOBS_MAX]]


@api_view(["GET"])
def state(request):
    """Everything one screen needs, in one call: the page polls this to stay in step
    with the other phones and the counter computer."""
    me = me_to_dict(request.user)
    me["duties"] = services.duties_of(request.user)
    return ok({"me": me, **_team(), "templates": services.wordings(), "whatsapp": whatsapp.status_view(),
               "chats": {"ready": chats.ready(), "allowed": check_chats(request.user.is_owner, me["duties"]) is None},
               "material": material.state(request.user), "jobs": _jobs(request)})


@api_view(["POST"])
def jobs(request):
    data = _validated(JobCreateSerializer, request.data)
    items = data.pop("items")
    dates = {k: data.pop(k, None) for k in ("birthday", "anniversary")}
    job = services.create_job(request.user, data, items)
    greetings.save_customer(job, **dates)
    # The thank-you goes by itself; the order is saved whether or not it could be sent.
    sent, reason = whatsapp.send_thanks(job)
    detail = _job_detail(request, job.number)
    detail["thanks"] = {"sent": sent, "reason": reason}
    return ok(detail, f"{job.code} created.", status.HTTP_201_CREATED)


@api_view(["GET", "PATCH", "DELETE"])
def job(request, number):
    if request.method == "DELETE":
        return ok({"deleted": services.delete_job(request.user, number)}, f"WS-{number} deleted.")
    if request.method == "PATCH":
        fields = _validated(JobUpdateSerializer, request.data, partial=True)
        items = fields.pop("items", None)
        dates = {k: fields.pop(k, None) for k in ("birthday", "anniversary")}
        job = services.update_job(request.user, number, fields, items)
        greetings.save_customer(job, **dates)
        return ok(_job_detail(request, number), "Saved.")
    return ok(_job_detail(request, number))


@api_view(["PUT", "DELETE"])
def job_stage(request, number, stage):
    if stage not in STAGE_KEYS:
        return fail("Unknown step.", code=status.HTTP_404_NOT_FOUND)
    services.set_stage(request.user, number, stage, complete=request.method == "PUT")
    return ok(_job_detail(request, number))


@api_view(["POST"])
def job_message(request, number):
    """The WhatsApp button on an order: send the customer the message now, from the shop's number."""
    kind = _validated(MessageSerializer, request.data)["kind"]
    job = Job.objects.prefetch_related("ticks").get(number=number)
    what = whatsapp.send_to_customer(job, kind, actor=request.user)
    return ok(_job_detail(request, number), f"Sent {what} to {job.customer_name}.")


@api_view(["POST"])
def job_deliveries(request, number):
    """Record part of the order going to the customer, and by default tell them on WhatsApp.
    The delivery is kept whether or not the message could go."""
    data = _validated(DeliverySerializer, request.data)
    delivery = material.record_delivery(request.user, number, data["lines"])
    return _delivery_saved(request, number, delivery, data["notify"], "Delivery saved.")


def _delivery_saved(request, number, delivery, notify, message):
    """The order as it now stands, saying whether the customer was told on WhatsApp."""
    asked = notify and delivery is not None
    sent, reason = False, ""
    if asked:
        if not whatsapp.ready():
            reason = "WhatsApp sending is not set up yet."
        else:
            job = Job.objects.prefetch_related("ticks", "items__purchase", "items__delivery_lines").get(number=number)
            try:
                whatsapp.send_part_delivery(job, delivery, request.user)
                sent = True
            except services.Denied as exc:
                reason = str(exc)
    detail = _job_detail(request, number)
    detail["notice"] = {"sent": sent, "reason": reason, "asked": asked}
    return ok(detail, message)


@api_view(["PATCH", "DELETE"])
def delivery(request, delivery_id):
    if request.method == "PATCH":  # correct the quantities of a delivery already saved
        data = _validated(DeliveryEditSerializer, request.data)
        number, saved = material.edit_delivery(request.user, delivery_id, data["lines"])
        return _delivery_saved(request, number, saved, data["notify"], "Delivery changed." if saved else "Delivery removed.")
    number = material.remove_delivery(request.user, delivery_id)
    return ok(_job_detail(request, number), "Delivery removed.")


@api_view(["PUT"])
def item_source(request, item_id):
    """Mark one item of an order in stock, from a supplier, or not checked."""
    source = _validated(SourceSerializer, request.data)["source"]
    number = material.set_source(request.user, item_id, source)
    return ok(_job_detail(request, number))


@api_view(["POST"])
def suppliers(request):
    data = _validated(SupplierSerializer, request.data)
    supplier = material.save_supplier(request.user, data["name"], data["phone"])
    return ok(material.state(request.user), f"{supplier.name} added.", status.HTTP_201_CREATED)


@api_view(["PATCH"])
def supplier(request, supplier_id):
    data = _validated(SupplierSerializer, request.data)
    material.save_supplier(request.user, data["name"], data["phone"], supplier_id)
    return ok(material.state(request.user), "Saved.")


@api_view(["POST"])
def purchases(request):
    data = _validated(PurchaseSerializer, request.data)
    purchase = material.place(request.user, data["supplier_id"], data["item_ids"], data["expected"], data["note"])
    return ok({**material.state(request.user), "placed": purchase.id},
              f"{purchase.code} placed with {purchase.supplier.name}.", status.HTTP_201_CREATED)


@api_view(["POST"])
def purchase_received(request, purchase_id):
    purchase = material.receive(request.user, purchase_id)
    return ok(material.state(request.user), f"{purchase.code} received.")


@api_view(["DELETE"])
def purchase(request, purchase_id):
    material.cancel(request.user, purchase_id)
    return ok(material.state(request.user), "Purchase cancelled.")


@api_view(["PUT"])
def roster(request):
    data = _validated(DutySerializer, request.data)
    services.set_duty(request.user, data["user_id"], data["stage"], data["on"])
    return ok(_team())


@api_view(["PUT"])
def roster_auto(request):
    data = _validated(WorkScheduleSerializer, request.data)
    services.save_work_schedule(request.user, data["on"], data["time"], data["days"])
    return ok(_team(), "Saved.")


@api_view(["POST"])
def roster_sent(request):
    data = _validated(SentSerializer, request.data)
    services.mark_work_sent(request.user, data["user_ids"])
    return ok(_team())


@api_view(["PUT", "DELETE"])
def template(request, key, lang):
    if key not in TEMPLATE_DEFAULTS or lang not in ("en", "hi"):
        return fail("Unknown message.", code=status.HTTP_404_NOT_FOUND)
    if request.method == "DELETE":
        services.reset_wording(request.user, key, lang)
        return ok(services.wordings(), "Back to the standard wording.")
    body = _validated(WordingSerializer, request.data)["body"]
    services.save_wording(request.user, key, lang, body)
    return ok(services.wordings(), "Wording saved.")


def _whatsapp_state():
    return {"templates": services.wordings(), "whatsapp": whatsapp.status_view()}


@api_view(["POST"])
def whatsapp_submit(request, key, lang):
    if key not in whatsapp.TEMPLATE_KEYS or lang not in whatsapp.LANGS:
        return fail("Unknown message.", code=status.HTTP_404_NOT_FOUND)
    whatsapp.submit(request.user, key, lang)
    return ok(_whatsapp_state(), "Sent to WhatsApp for approval. It usually answers within a few hours.")


@api_view(["POST"])
def whatsapp_refresh(request):
    if not request.user.is_owner:
        return fail("Only the owner can check approvals.", code=status.HTTP_403_FORBIDDEN)
    whatsapp.refresh()
    return ok(_whatsapp_state())


@api_view(["POST"])
def whatsapp_replies(request):
    whatsapp.connect_incoming(request.user)
    return ok(_whatsapp_state(), "Customers who message the number will now be told where their order is.")


def _chats_open_to(user):
    reason = check_chats(user.is_owner, services.duties_of(user))
    if reason:
        raise services.Denied(reason)
    if not chats.ready():
        raise services.Denied("Customer chats are not connected yet.")


def _chat_call(action, *args):
    try:
        return action(*args)
    except chats.ChatError as exc:
        raise services.Denied(str(exc)) from exc


@api_view(["GET"])
def chats_list(request):
    _chats_open_to(request.user)
    return ok({"results": _chat_call(chats.list_chats)})


@api_view(["GET"])
def chat_detail(request, chat_id):
    _chats_open_to(request.user)
    return ok(_chat_call(chats.get_chat, chat_id))


@api_view(["POST"])
def chat_reply(request, chat_id):
    _chats_open_to(request.user)
    body = _validated(ReplySerializer, request.data)["body"]
    return ok(_chat_call(chats.send_reply, chat_id, body), "Reply sent.")


@api_view(["GET", "POST"])
def staff(request):
    if not request.user.is_owner:
        return fail("Only the owner can manage staff.", code=status.HTTP_403_FORBIDDEN)
    if request.method == "POST":
        data = _validated(StaffCreateSerializer, request.data)
        user = staff_services.create_staff(request.user, **data)
        return ok(staff_to_dict(user), f"{user.name} can now sign in.", status.HTTP_201_CREATED)
    return ok({"results": [staff_to_dict(u) for u in User.objects.all()[:STAFF_MAX]]})


@api_view(["PATCH"])
def staff_member(request, user_id):
    data = _validated(StaffUpdateSerializer, request.data)
    user = staff_services.update_staff(request.user, user_id, **data)
    return ok(staff_to_dict(user), "Saved.")
