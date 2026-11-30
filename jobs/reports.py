"""Weekly and monthly reports: orders taken and delivered, money, and the WhatsApp messages
the dashboard sent with their estimated cost. Made from the database each time they are asked
for, so nothing is stored and nothing can go missing (Render's free plan keeps no files).
"""

import csv
import io
from datetime import date, timedelta

from django.utils import timezone

from .catalog import item_line
from .models import AuditEntry, DailyWork, GreetingSent, Job

# Estimates for the owner to eyeball, not an invoice — Gupshup's bill is the truth. Meta's India
# rates plus Gupshup's 5% markup, and Gupshup's own fee of ₹0.05 on every message (the SD Ventures
# platform's apps/billing/pricing.py uses the same figures).
GUPSHUP_FEE = 0.05
UTILITY_RUPEES = 0.1150 * 1.05 + GUPSHUP_FEE
MARKETING_RUPEES = 0.7846 * 1.05 + GUPSHUP_FEE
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


def cost(counts):
    return round(sum(n for k, n in counts.items() if k != "wishes") * UTILITY_RUPEES + counts.get("wishes", 0) * MARKETING_RUPEES, 2)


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
                     "sent": sum(counts.values()), "cost": cost(counts)})
        start = end
    rows.reverse()
    total = {k: sum(1 for _, m in messages if m == k) for k in KINDS}
    return {"kind": kind, "rows": rows[:PERIODS_MAX[kind]], "total": {"messages": total, "sent": sum(total.values()), "cost": cost(total)},
            "names": KIND_NAMES, "rates": {"utility": round(UTILITY_RUPEES, 2), "marketing": round(MARKETING_RUPEES, 2)}}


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
