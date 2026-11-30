"""The Customers list (the "Directory"): everyone the shop has taken an order from, one entry per phone number, with
every order they have placed. Built from the orders themselves, so past customers are in it
from the start; the Customer row adds an address the owner corrects, and the wish dates.
"""

from django.db import transaction

from .models import Customer, Job
from .services import Denied


def _require_owner(user):
    if not user.is_owner:
        raise Denied("The customer list is for the owner.")


def entries(user):
    """[{name, phone, address, orders, last, value, due}], by name."""
    _require_owner(user)
    known = {c.phone: c for c in Customer.objects.all()}
    found = {}
    for job in Job.objects.order_by("-created_at", "-number"):          # newest first: its name and site lead
        entry = found.get(job.customer_phone)
        if entry is None:
            customer = known.get(job.customer_phone)
            entry = found[job.customer_phone] = {
                "phone": job.customer_phone, "name": customer.name if customer else job.customer_name,
                "address": (customer.address if customer else "") or job.site,
                "orders": 0, "last": job.created_at.isoformat(), "value": 0.0, "due": 0.0}
        entry["orders"] += 1
        entry["value"] += float(job.amount)
        entry["due"] += float(max(job.amount - job.advance, 0))
        entry["address"] = entry["address"] or job.site
    return sorted(found.values(), key=lambda e: e["name"].lower())


def detail(user, phone):
    """(customer dict, their orders newest first) or Denied when the number is unknown."""
    _require_owner(user)
    jobs = list(Job.objects.filter(customer_phone=phone)
                .prefetch_related("ticks", "items__purchase__supplier", "items__delivery_lines").order_by("-number"))
    customer = Customer.objects.filter(phone=phone).first()
    if not jobs and customer is None:
        raise Denied("No orders on that number.")
    latest = jobs[0] if jobs else None
    return {
        "phone": phone, "name": customer.name if customer else latest.customer_name,
        "address": (customer.address if customer else "") or next((j.site for j in jobs if j.site), ""),
        "birthday": customer.birthday if customer else "", "anniversary": customer.anniversary if customer else "",
        "orders": len(jobs), "value": float(sum(j.amount for j in jobs)),
        "due": float(sum(max(j.amount - j.advance, 0) for j in jobs)),
    }, jobs


@transaction.atomic
def update(user, phone, name, address):
    _require_owner(user)
    if not Job.objects.filter(customer_phone=phone).exists() and not Customer.objects.filter(phone=phone).exists():
        raise Denied("No orders on that number.")
    customer, _ = Customer.objects.get_or_create(phone=phone, defaults={"name": name})
    customer.name, customer.address = name, address
    customer.save()
