import hmac
import json
import logging
from datetime import datetime

from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import material, reports, whatsapp
from .catalog import CATEGORIES, SHOP, TEMPLATE_DEFAULTS, item_line
from .models import Job
from .serializers import me_to_dict
from .stages import LANG_CHOICES, ROLE_CHOICES, STAGES

log = logging.getLogger(__name__)

MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 15 * 60


def _client_ip(request):
    # Render's proxy puts the real client first in X-Forwarded-For.
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return forwarded.split(",")[0].strip() or request.META.get("REMOTE_ADDR", "")


class LoginView(auth_views.LoginView):
    """Stops password guessing: five failures for one username from one address locks
    that pair out for fifteen minutes."""

    template_name = "login.html"
    redirect_authenticated_user = True

    def _key(self):
        username = self.request.POST.get("username", "").lower()[:150]
        return f"login-fail:{_client_ip(self.request)}:{username}"

    def post(self, request, *args, **kwargs):
        if cache.get(self._key(), 0) >= MAX_FAILED_LOGINS:
            # An unbound form, so the password is never even checked while locked out.
            context = self.get_context_data(form=self.form_class(request), locked_out=True)
            return self.render_to_response(context, status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = self._key()
        cache.set(key, cache.get(key, 0) + 1, LOCKOUT_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(self._key())
        return super().form_valid(form)


@login_required
def app(request):
    return render(request, "app.html", {
        "bootstrap": {
            "me": me_to_dict(request.user), "stages": STAGES, "categories": CATEGORIES, "shop": SHOP,
            "templateDefaults": TEMPLATE_DEFAULTS, "roles": ROLE_CHOICES, "langs": LANG_CHOICES,
        },
    })


def _owner_report(request):
    """(kind, start) from the query, or a 404 — reports are the owner's."""
    if not request.user.is_owner:
        raise Http404
    kind = request.GET.get("period") if request.GET.get("period") in ("week", "month") else "week"
    try:
        day = datetime.strptime(request.GET.get("start", ""), "%Y-%m-%d").date()
    except ValueError:
        raise Http404
    return kind, reports.period_start(day, kind)


@login_required
def report_csv(request):
    kind, start = _owner_report(request)
    response = HttpResponse(reports.as_csv(start, kind), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="woodstar-orders-{kind}-{start.isoformat()}.csv"'
    return response


@login_required
def report_print(request):
    kind, start = _owner_report(request)
    orders = reports.orders_in(start, kind)
    return render(request, "report_print.html", {
        "label": reports.label(start, kind), "orders": orders, "header": reports.HEADER,
        "rows": [reports.row_for(job) for job in orders], "value": sum(job.amount for job in orders)})


def _board_kind(request):
    if not request.user.is_owner:
        raise Http404
    kind = request.GET.get("period")
    return kind if kind in reports.BOARD_LABELS else "all"


@login_required
def board_csv(request):
    kind = _board_kind(request)
    response = HttpResponse(reports.board_csv(kind), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="woodstar-plyboard-{kind}-{timezone.localdate().isoformat()}.csv"'
    return response


@login_required
def board_print(request):
    kind = _board_kind(request)
    jobs = reports.board_orders(kind)
    header = [h for h in reports.BOARD_HEADER if h != "Step reached"]
    groups = [{"label": stage["label"], "rows": [[c for i, c in enumerate(reports.board_row(j)) if i != 5] for j in jobs
                                                  if reports.reached(j)["key"] == stage["key"]]} for stage in STAGES]
    return render(request, "board_print.html", {"label": reports.BOARD_LABELS[kind], "groups": groups,
                                                "header": header, "total": len(jobs)})


def _how_much(item):
    gone = material.delivered_of(item)
    return "All delivered ✓" if gone >= item.qty else f"{gone} of {item.qty} delivered" if gone else "Still to come"


def track(request, token):
    """What the customer's link opens: no login, their order only, always the live status."""
    job = Job.objects.prefetch_related("ticks", "items__purchase", "items__delivery_lines").filter(track_token=token).first()
    if not job:  # a wrong link, or an order the shop has deleted
        response = render(request, "track_gone.html", {"shop": SHOP}, status=404)
        response["Cache-Control"] = "no-store"
        return response
    ticks = {t.stage: t for t in job.ticks.all()}
    steps, now_found = [], False
    for stage in STAGES:
        tick = ticks.get(stage["key"])
        state = "done" if tick else "coming"
        if not tick and not now_found:
            state, now_found = "now", True
        steps.append({"label": stage["label"], "said": stage["said"], "state": state,
                      "at": timezone.localtime(tick.done_at) if tick else None})
    reached = [s for s in steps if s["state"] == "done"]
    items = list(job.items.all())
    part = material.is_part_delivered(job)
    response = render(request, "track.html", {
        "job": job, "steps": steps, "shop": SHOP,
        "complete": len(reached) == len(STAGES),
        "status": "Partly delivered" if part else reached[-1]["label"] if reached else STAGES[0]["label"],
        "part": part,
        "next": next((s["label"] for s in steps if s["state"] == "now"), ""),
        # while it goes in parts, each item says how much of it has reached the customer
        "lines": [{"text": item_line(i), "said": _how_much(i) if part else ""} for i in items],
    })
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_http_methods(["GET", "POST"])
def whatsapp_webhook(request):
    """Where Gupshup delivers messages customers send to the shop's number. Public, so it
    answers only deliveries carrying the secret header registered with the subscription."""
    if request.method == "GET":
        return HttpResponse("", content_type="text/plain")      # Gupshup checks the address answers
    if not whatsapp.is_from_provider(request):
        return HttpResponse("forbidden", status=403, content_type="text/plain")
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        payload = {}
    try:
        whatsapp.handle_incoming(payload)
    except Exception:  # noqa: BLE001 — never make Gupshup retry over our own bug
        log.exception("Incoming WhatsApp delivery could not be handled")
    return HttpResponse("", content_type="text/plain")


@csrf_exempt
@require_http_methods(["POST"])
def order_status_hook(request):
    """Asked by the assistant that answers the shop's WhatsApp number: "this phone has
    written in — where is their order?". Answers with the words to send back, or that no
    order is known for that number. Public, so it speaks only to a caller with the secret."""
    secret, given = settings.ORDER_STATUS_SECRET, request.headers.get("X-Order-Status-Secret")
    if not secret or given is None or not hmac.compare_digest(given, secret):
        return JsonResponse({"found": False}, status=403)
    try:
        phone = "".join(c for c in str(json.loads(request.body or b"{}").get("phone", "")) if c.isdigit())
    except (ValueError, AttributeError):
        phone = ""
    if len(phone) < 10:
        return JsonResponse({"found": False}, status=400)
    kind, text = whatsapp.reply_for(phone)
    return JsonResponse({"found": True, "text": text} if kind == "status" else {"found": False})


def healthz(request):
    return HttpResponse("ok", content_type="text/plain")
