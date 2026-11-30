"""Weekly and monthly reports: orders taken and delivered, money, and how many WhatsApp
messages the dashboard sent; and Plyboard's own list, to save as CSV or print. Made from the
database each time they are asked for, so nothing is stored and nothing can go missing
(Render's free plan keeps no files).
"""

import csv
import io
from datetime import date, timedelta

from django.utils import timezone

from .catalog import item_line
from .stages import STAGES
from .models import AuditEntry, DailyWork, GreetingSent, Job

KINDS = ("thanks", "update", "part", "work", "wishes")
KIND_NAMES = {"thanks": "Thank-you", "update": "Order update", "part": "Part delivery", "work": "Morning work", "wishes": "Wishes"}
PERIODS_MAX = {"week": 104, "month": 36}


def _day(dt):
    return timezone.localtime(dt).date()


def period_start(day, kind):
    return day - timedelta(days=day.weekday()) if kind == "week" else day.replace(day=1)


def _next(start, kind):
    if kind == "week":
        return start + timedelta(days=7)
    return date(start.year + start.month // 12, start.month % 12 + 1, 1)


def label(start, kind):
    if kind == "month":
        return f"{start:%B %Y}"
    end = start + timedelta(days=6)
    return f"{start.day} {start:%b} – {end.day} {end:%b %Y}"


def _delivered_on(job):
    tick = next((t for t in job.ticks.all() if t.stage == "delivered"), None)
    return _day(tick.done_at) if tick else None


def _message_kind(entry):
    detail = entry.detail
    return "thanks" if detail.startswith("the thank-you") else "part" if detail.startswith("the part-delivery") else "update"


def _messages():
    """[(day, kind)] for every WhatsApp message the dashboard sent from the shop's number."""
    sent = [(_day(e.created_at), _message_kind(e)) for e in AuditEntry.objects.filter(action=AuditEntry.MESSAGED)]
    sent += [(_day(w.at), "work") for w in DailyWork.objects.filter(status=DailyWork.SENT)]
    sent += [(_day(g.at), "wishes") for g in GreetingSent.objects.filter(status=GreetingSent.SENT)]
    return sent


def summary(kind):
    """Every week or month from the first order to now, newest first."""
    jobs = list(Job.objects.prefetch_related("ticks"))
    today = timezone.localdate()
    first = min([_day(j.created_at) for j in jobs], default=today)
    messages = _messages()
    rows, start = [], period_start(first, kind)
    while start <= today:
        end = _next(start, kind)
        inside = lambda d: d is not None and start <= d < end
        delivered = [j for j in jobs if inside(_delivered_on(j))]
        counts = {k: 0 for k in KINDS}
        for day, k in messages:
            if start <= day < end:
                counts[k] += 1
        rows.append({"start": start.isoformat(), "label": label(start, kind),
                     "taken": sum(1 for j in jobs if inside(_day(j.created_at))), "delivered": len(delivered),
                     "value": float(sum(j.amount for j in delivered)), "messages": counts,
                     "sent": sum(counts.values())})
        start = end
    rows.reverse()
    total = {k: sum(1 for _, m in messages if m == k) for k in KINDS}
    return {"kind": kind, "rows": rows[:PERIODS_MAX[kind]], "total": {"messages": total, "sent": sum(total.values())},
            "names": KIND_NAMES}


def orders_in(start, kind):
    """The orders delivered in one week or month, oldest delivery first."""
    end = _next(start, kind)
    jobs = Job.objects.prefetch_related("ticks", "items").order_by("number")
    found = [(d, j) for j in jobs if (d := _delivered_on(j)) and start <= d < end]
    return [j for _, j in sorted(found, key=lambda pair: (pair[0], pair[1].number))]


HEADER = ["Order no.", "Customer", "Phone", "Site", "Pickup / delivery", "Items", "Taken on", "Delivered on",
          "Order value", "Advance", "Balance"]


def row_for(job):
    return [job.code, job.customer_name, job.customer_phone, job.site, job.mode, "; ".join(item_line(i) for i in job.items.all()),
            f"{_day(job.created_at):%d %b %Y}", f"{_delivered_on(job):%d %b %Y}",
            f"{job.amount:.2f}", f"{job.advance:.2f}", f"{max(job.amount - job.advance, 0):.2f}"]


def as_csv(start, kind):
    out = io.StringIO()
    out.write("\ufeff")   # so Excel reads ₹ and Hindi names correctly
    writer = csv.writer(out)
    writer.writerow(HEADER)
    for job in orders_in(start, kind):
        writer.writerow(row_for(job))
    return out.getvalue()


# ---------------------------------------------------------------- Plyboard, saved

BOARD_LABELS = {"week": "this week", "month": "this month", "all": "everything on the board"}
BOARD_RECENT = timedelta(days=31)   # what "everything" shows of finished orders, as the board does
BOARD_HEADER = ["Order no.", "Customer", "Phone", "Site", "Items", "Step reached", "Taken on", "Promised by",
                "Delivered on", "Order value", "Advance", "Balance"]


def reached(job):
    done = {t.stage for t in job.ticks.all()}
    return next((s for s in reversed(STAGES) if s["key"] in done), STAGES[0])


def board_orders(kind):
    """The orders Plyboard shows: taken this week or this month, or everything (open orders and
    the last month's deliveries). Grouped by the step reached, oldest order first."""
    today = timezone.localdate()
    jobs = Job.objects.prefetch_related("ticks", "items").order_by("number")
    if kind in ("week", "month"):
        start = period_start(today, kind)
        chosen = [j for j in jobs if _day(j.created_at) >= start]
    else:
        chosen = [j for j in jobs if (d := _delivered_on(j)) is None or d >= today - BOARD_RECENT]
    order = {s["key"]: i for i, s in enumerate(STAGES)}
    return sorted(chosen, key=lambda j: (order[reached(j)["key"]], j.number))


def board_row(job):
    delivered = _delivered_on(job)
    return [job.code, job.customer_name, job.customer_phone, job.site, "; ".join(item_line(i) for i in job.items.all()),
            reached(job)["label"], f"{_day(job.created_at):%d %b %Y}", f"{job.due:%d %b %Y}",
            f"{delivered:%d %b %Y}" if delivered else "",
            f"{job.amount:.2f}", f"{job.advance:.2f}", f"{max(job.amount - job.advance, 0):.2f}"]


def board_csv(kind):
    out = io.StringIO()
    out.write("\ufeff")
    writer = csv.writer(out)
    writer.writerow(BOARD_HEADER)
    for job in board_orders(kind):
        writer.writerow(board_row(job))
    return out.getvalue()
