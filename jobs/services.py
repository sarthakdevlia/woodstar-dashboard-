"""Every change goes through here: permission check, row lock, write, audit.
Views never touch the models directly for writes."""

import re
from datetime import time

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from .catalog import CATEGORY_BY_KEY, TEMPLATE_DEFAULTS, clean_unit
from .models import (AuditEntry, DailyWork, DeletedOrder, Duty, Job, JobItem, MessageWording, Purchase, RosterDay,
                     StageTick, WorkSchedule, WorkSent)
from .permissions import check_create, check_edit, check_tick
from .stages import OWNER, STAGE_KEYS, STAGE_LABELS, WORKER

WORDING_MIN, WORDING_MAX = 30, 700
BLANK = re.compile(r"\{(\w+)\}")


class Denied(Exception):
    """A rule stopped the change. The message is safe to show the user."""


def today():
    return timezone.localdate()


def _audit(job, user, action, stage="", detail=""):
    AuditEntry.objects.create(job=job, actor=user, actor_name=user.name, action=action, stage=stage, detail=detail)


def _require_owner(user, action):
    if not user.is_owner:
        raise Denied(f"Only the owner can {action}.")


# ---------------------------------------------------------------- duties

def _workers():
    from staff.models import User
    return User.objects.filter(role=WORKER, is_active=True)


def owners():
    from staff.models import User
    return User.objects.filter(role=OWNER, is_active=True)


def owner_steps(owner):
    """The steps whose waiting orders come in this owner's morning message, in floor order."""
    picked = set(filter(None, owner.message_steps.split(",")))
    return [k for k in STAGE_KEYS if k in picked]


def _ensure_roster(day):
    """A new day starts with the last decided day's duties, ready to change."""
    try:
        with transaction.atomic():
            _, created = RosterDay.objects.get_or_create(day=day)
            if not created:
                return
            last = RosterDay.objects.filter(day__lt=day).order_by("-day").first()
            if last:
                Duty.objects.bulk_create([
                    Duty(day=day, user_id=d.user_id, stage=d.stage)
                    for d in Duty.objects.filter(day=last.day, user__in=_workers())
                ])
    except IntegrityError:
        pass  # another request set the day up at the same moment


def roster_for(day):
    """{worker id: [steps, in floor order]} for every active worker with a duty that day."""
    _ensure_roster(day)
    roster = {}
    for duty in Duty.objects.filter(day=day, user__in=_workers()):
        roster.setdefault(duty.user_id, []).append(duty.stage)
    for steps in roster.values():
        steps.sort(key=STAGE_KEYS.index)
    return roster


def duties_of(user, day=None):
    if user.is_owner:
        return list(STAGE_KEYS)
    return roster_for(day or today()).get(user.id, [])


def _on_duty_names(stage, day):
    return list(_workers().filter(duties__day=day, duties__stage=stage).values_list("name", flat=True))


@transaction.atomic
def set_duty(actor, user_id, stage, on):
    _require_owner(actor, "change duties")
    owner = owners().select_for_update().filter(pk=user_id).first()
    if owner:  # an owner's steps only pick what their morning message lists
        steps = set(owner_steps(owner)) | {stage} if on else set(owner_steps(owner)) - {stage}
        owner.message_steps = ",".join(k for k in STAGE_KEYS if k in steps)
        owner.save(update_fields=["message_steps"])
        return
    day = today()
    _ensure_roster(day)
    worker = _workers().filter(pk=user_id).first()
    if not worker:
        raise Denied("That worker is not on the team.")
    if on:
        Duty.objects.get_or_create(day=day, user=worker, stage=stage)
    else:
        Duty.objects.filter(day=day, user=worker, stage=stage).delete()
    # Their message has changed, so it needs sending again.
    WorkSent.objects.filter(day=day, user=worker).delete()


@transaction.atomic
def mark_work_sent(actor, user_ids):
    _require_owner(actor, "send the day's work")
    day, now = today(), timezone.now()
    for worker in _workers().filter(pk__in=user_ids):
        WorkSent.objects.update_or_create(day=day, user=worker, defaults={"sent_by": actor, "sent_at": now})


def sent_for(day):
    return {s.user_id: s.sent_at for s in WorkSent.objects.filter(day=day)}


def workers():
    return _workers()


def waiting_at(steps):
    """Orders whose next step is one of `steps`, oldest first: what a worker on those steps
    has to do. The same rule as the page's "Orders waiting for" list on Today's team."""
    steps = [s for s in steps if s != STAGE_KEYS[0]]  # taking orders has no queue to work through
    if not steps:
        return []
    delivered = StageTick.objects.filter(job=OuterRef("pk"), stage=STAGE_KEYS[-1])
    waiting = []
    for job in Job.objects.exclude(Exists(delivered)).prefetch_related("ticks").order_by("number"):
        done = {t.stage for t in job.ticks.all()}
        following = next((k for k in STAGE_KEYS if k not in done), None)
        if following in steps:
            waiting.append(job)
    return waiting


# ---------------------------------------------------------------- the automatic morning message

def work_schedule():
    return WorkSchedule.objects.first() or WorkSchedule()


# The morning message goes between 8 and 11, on the hour or half hour. The Render Cron Job runs
# only from 7:30 to 11:15 India time, so a time outside these would go late or never.
WORK_TIMES = [time(hour, minute) for hour in range(8, 12) for minute in (0, 30) if (hour, minute) <= (11, 0)]


@transaction.atomic
def save_work_schedule(actor, on, send_at, days):
    _require_owner(actor, "set when the work messages go")
    if send_at not in WORK_TIMES:
        raise Denied("Pick a time between 8:00 and 11:00.")
    days = "".join(sorted({str(d) for d in days}))
    if on and not days:
        raise Denied("Pick at least one day.")
    plan = WorkSchedule.objects.select_for_update().first() or WorkSchedule()
    plan.on, plan.send_at, plan.days, plan.updated_by = on, send_at, days, actor
    plan.save()
    return plan


def daily_work_for(day):
    return {row.user_id: row for row in DailyWork.objects.filter(day=day)}


# ---------------------------------------------------------------- orders

def _locked(job_number):
    return Job.objects.select_for_update().get(number=job_number)


def _done(job):
    return set(job.ticks.values_list("stage", flat=True))


def next_job_number():
    last = max(Job.objects.order_by("-number").values_list("number", flat=True).first() or 0,
               DeletedOrder.objects.order_by("-number").values_list("number", flat=True).first() or 0)
    return max(settings.FIRST_JOB_NUMBER, last + 1)


def _clean_item(raw, position):
    """Keep only the details that category asks for."""
    fields = CATEGORY_BY_KEY[raw["category"]]["fields"]
    return JobItem(
        category=raw["category"], qty=raw["qty"], position=position, source=raw.get("source") or JobItem.UNCHECKED,
        unit=clean_unit(raw["category"], raw.get("unit") or ""),
        **{f: (raw.get(f) or "").strip() for f in ("brand", "thickness", "size", "pack") if f in fields},
    )


def create_job(user, fields, items):
    reason = check_create(user.is_owner, duties_of(user))
    if reason:
        raise Denied(reason)
    if not user.is_owner:  # money is the owner's to enter
        fields = {k: v for k, v in fields.items() if k not in ("amount", "advance")}
    for _ in range(5):  # two counters saving at once would otherwise both take the same number
        try:
            with transaction.atomic():
                now = timezone.now()
                job = Job.objects.create(number=next_job_number(), created_by=user, created_at=now,
                                         stage_changed_at=now, **fields)
                for position, raw in enumerate(items):
                    item = _clean_item(raw, position)
                    item.job = job
                    item.save()
                _audit(job, user, AuditEntry.CREATED)
                # Taking the order is the first step.
                StageTick.objects.create(job=job, stage=STAGE_KEYS[0], done_by=user, done_by_name=user.name, done_at=now)
                return job
        except IntegrityError:
            continue
    raise Denied("Could not save the order. Please try again.")


EDIT_NAMES = {"customer_name": "customer name", "customer_phone": "phone", "contractor": "carpenter",
              "mode": "pickup or delivery", "due": "promised date", "lang": "language", "amount": "order value"}
DETAILS = ("brand", "thickness", "size", "pack", "qty", "unit")


@transaction.atomic
def update_job(user, job_number, fields, items=None):
    """Change an order after it is taken: the owner, or whoever is on Order received today.
    Money stays the owner's. Ticked steps, the number and the tracking link never change."""
    reason = check_edit(user.is_owner, duties_of(user))
    if reason:
        raise Denied(reason)
    if not user.is_owner:
        fields = {k: v for k, v in fields.items() if k not in ("amount", "advance")}
    job = _locked(job_number)
    changed = [name for name, value in fields.items() if getattr(job, name) != value]
    for name in changed:
        setattr(job, name, fields[name])
    if changed:
        job.save()
    if items is not None and _edit_items(job, items):
        changed.append("items")
    if changed:
        _audit(job, user, AuditEntry.EDITED, detail=", ".join(EDIT_NAMES.get(c, c) for c in changed))
    return job


def _edit_items(job, items):
    """Make the order's items the list given. An item on a supplier purchase stays exactly as it
    is; an item whose details change goes back to not checked, so someone looks at it again.
    True when anything about the items changed."""
    current = {item.id: item for item in job.items.select_related("purchase")}
    kept, changed = set(), False
    for position, raw in enumerate(items):
        item = current.get(raw.get("id")) if raw.get("id") else None
        if raw.get("id") and item is None:
            raise Denied("Some of those items are no longer there. Refresh and try again.")
        if item is None:
            new = _clean_item(raw, position)
            new.job = job
            new.save()
            changed = True
            continue
        kept.add(item.id)
        update = {"position": position} if item.position != position else {}
        if not item.purchase_id:  # on a purchase: the supplier has it, so it stays as it is
            new = _clean_item({**raw, "category": item.category}, position)
            update.update({f: getattr(new, f) for f in DETAILS if getattr(item, f) != getattr(new, f)})
            source = raw.get("source", item.source) or JobItem.UNCHECKED
            if any(f in update for f in DETAILS) and source == item.source:
                source = JobItem.UNCHECKED
            if source != item.source:
                update["source"] = source
            changed = changed or any(f != "position" for f in update)
        if update:
            for name, value in update.items():
                setattr(item, name, value)
            item.save(update_fields=list(update))
    for item_id, item in current.items():
        if item_id in kept:
            continue
        if item.purchase_id:
            raise Denied(f"An item on {item.purchase.code} cannot be removed. Cancel that purchase first.")
        item.delete()
        changed = True
    return changed


@transaction.atomic
def delete_job(user, job_number):
    """Erase an order for good: its items, steps and history go with it. Items on a purchase
    still waiting come off it, and a purchase left with nothing on it is called off. Purchases
    already received are left as they are."""
    _require_owner(user, "delete an order")
    job = _locked(job_number)
    waiting = set(job.items.filter(purchase__status=Purchase.ORDERED).values_list("purchase_id", flat=True))
    DeletedOrder.objects.create(number=job.number, deleted_by_name=user.name)
    code = job.code
    job.delete()
    Purchase.objects.filter(id__in=waiting, items__isnull=True).delete()
    return code


@transaction.atomic
def set_stage(user, job_number, stage, complete):
    job = _locked(job_number)
    done = _done(job)
    if (stage in done) == complete:
        return job
    day = today()
    reason = check_tick(user.is_owner, duties_of(user, day), stage, done, _on_duty_names(stage, day))
    if reason:
        raise Denied(reason)
    now = timezone.now()
    if complete:
        StageTick.objects.create(job=job, stage=stage, done_by=user, done_by_name=user.name, done_at=now)
        _audit(job, user, AuditEntry.TICKED, stage)
    else:
        job.ticks.filter(stage=stage).delete()
        _audit(job, user, AuditEntry.REVERSED, stage)
    job.stage_changed_at = now
    job.save(update_fields=["stage_changed_at", "updated_at"])
    return job


def audit_text(entry):
    stage = STAGE_LABELS.get(entry.stage, "")
    return {
        AuditEntry.CREATED: f"created the order ({STAGE_LABELS[STAGE_KEYS[0]]})",
        AuditEntry.EDITED: f"edited {entry.detail}",
        AuditEntry.TICKED: f"marked {stage}",
        AuditEntry.REVERSED: f"undid {stage}",
        AuditEntry.MESSAGED: f"sent {entry.detail} on WhatsApp",
        AuditEntry.MESSAGE_FAILED: f"could not send {entry.detail}",
        AuditEntry.MATERIAL: entry.detail,
    }[entry.action]


# ---------------------------------------------------------------- message wording

def wordings():
    """{message: {language: text}} — the shop's own wording where set, else the standard one."""
    out = {key: {"en": t["en"], "hi": t["hi"]} for key, t in TEMPLATE_DEFAULTS.items()}
    for row in MessageWording.objects.all():
        if row.key in out and row.lang in out[row.key]:
            out[row.key][row.lang] = row.body
    return out


def check_wording(key, text):
    """Why WhatsApp would refuse this wording as a template, or '' if it is fine."""
    template = TEMPLATE_DEFAULTS[key]
    used = BLANK.findall(text)
    unknown = [b for b in used if b not in template["blanks"]]
    if unknown:
        return f"{{{unknown[0]}}} is not one of the blanks."
    missing = [b for b in template["required"] if b not in used]
    if missing:
        return f"It must include {{{missing[0]}}}."
    repeated = [b for b in template["blanks"] if used.count(b) > 1]
    if repeated:
        return f"Use {{{repeated[0]}}} only once — WhatsApp needs each blank to appear just once."
    stripped = text.strip()
    if stripped.startswith("{") or stripped.endswith("}"):
        return "It cannot begin or end with a blank — WhatsApp refuses that."
    if len(stripped) < WORDING_MIN:
        return f"Too short — at least {WORDING_MIN} characters."
    if len(stripped) > WORDING_MAX:
        return f"Too long — at most {WORDING_MAX} characters."
    return ""


@transaction.atomic
def save_wording(actor, key, lang, body):
    _require_owner(actor, "change the message wording")
    problem = check_wording(key, body)
    if problem:
        raise Denied(problem)
    MessageWording.objects.update_or_create(key=key, lang=lang, defaults={"body": body.strip(), "updated_by": actor})


@transaction.atomic
def reset_wording(actor, key, lang):
    _require_owner(actor, "change the message wording")
    MessageWording.objects.filter(key=key, lang=lang).delete()
