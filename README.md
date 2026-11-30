# WoodStar Plylam — order dashboard

Every order is an order that moves through five steps:
**Order received → Material ordered → Material ready → Dispatch → Delivered.**
Each day the owner gives every worker a duty; each worker ticks only the steps of their duty; the
customer follows the card from a link.

Django app with staff logins. Built on the same pattern as the Delta Designs workshop dashboard.

## What's here

| Path | What it is |
|---|---|
| `config/` | Settings and URLs. |
| `staff/` | Accounts (owner / worker), the first-owner bootstrap, sample data for local use. |
| `jobs/` | Orders, steps, daily duties, message wording, audit trail, the API and the customer tracking page. |
| `jobs/stages.py`, `jobs/catalog.py` | **The lists to edit**: the five steps, the product categories and their brands/sizes, the shop's details, the standard message wording. |
| `templates/`, `static/` | Sign-in page, the dashboard page and its script, the customer tracking page. |
| `demo/index.html` | The original clickable demo (browser-only). Not served. |

## Rules it enforces (server-side, `jobs/permissions.py`)

- Two kinds of account: **owner** and **worker**. The owner picks each worker's duty for the day in
  *Today's team*; a new day starts with the previous day's duties.
- A worker ticks only the steps of today's duty, only in order, and can never undo.
- Orders are created by the owner or by whoever is on *Order received* that day.
- Only the owner undoes a step (latest first), sets duties, manages accounts, changes message wording,
  and sees or edits order value and payments. Money is never sent to a worker's browser.
- Every change to an order is written to its audit trail.
- Only the owner deletes an order (*Delete order* at the bottom of the order). It is erased for good:
  items, steps and audit trail go with it, and its items come off any purchase still waiting (an empty
  one is called off). Its number is kept in `deleted_orders` so no later order reuses it, and the
  customer's link then says the order is no longer available.
- Material (*Material ordered* menu, `jobs/material.py`) is handled by the owner and by whoever is on
  *Order received*, *Material ordered* or *Material ready* that day. It never ticks an order's steps.
- Five failed sign-ins lock that username out for 15 minutes.
- The customer's link (`/t/<token>/`) needs no login, shows only that order, and is not guessable.

## Material ordered

Each item on an order is **not checked**, **in stock**, or **from a supplier** (set on the New order
form, on the order, or under *Check stock*). Items from a supplier wait under *To order* until they
are ticked onto a **purchase** (`PO-<n>`) with one supplier, an optional expected date and a note.
A purchase is *ordered*, then *received*; one still waiting can be cancelled, which puts its items
back on the list. "Send order" / "Send reminder" open WhatsApp on the phone with the item list
written — no customer names, nothing sent from the shop's number, no template needed. Received
purchases stay on the screen for two weeks. Stock counts are not kept: "in stock" is yes or no.

## WhatsApp

With the shop's own number connected (see the environment variables below), four things go from
that number through SD Ventures' Gupshup partner account — and nothing else, ever:

- **A thank-you**, by itself, the moment an order is saved.
- **An order update**, only when someone presses the WhatsApp button on an order.
- **Each worker's work for the day**, by itself, at the time and on the days the owner sets on
  *Today's team* — only to a worker with orders waiting at their step. See *Automatic morning
  messages* below.
- **A reply** to any customer who messages the number: the step their order has reached, found by
  their phone number. The owner switches this on once, under *WhatsApp messages*.

The first three reach people who have not written first, so WhatsApp has to approve each wording, per
language, as a template. The owner submits them under *WhatsApp messages*, which shows where each
approval stands; a changed wording is a new template, and the approved one keeps going out until the
new one is approved. Every send, and every failure, is written to the order's audit trail.

Without the number connected, the buttons open WhatsApp on the user's own phone with the message
written, and no thank-you is sent. The *Send to … on WhatsApp* button on *Today's team* always works
that way, as a backup to the automatic message.

### Automatic morning messages

The owner switches it on in *Today's team*: a time (8:00 to 11:00) and the days it goes. At that
time each worker on duty is sent their steps and the orders waiting at them, in their language, from
the shop's number — once a day. Nothing goes to a worker with nothing waiting, nor to one without a
WhatsApp number (the card says so). A duty changed after the message went does not send a second one;
use the manual button for that. *Today's team* shows what happened for each worker.

The owner can have one too: their card at the top of *Today's team* has the same step buttons,
which only pick the steps whose waiting orders their message lists (they can still tick every step).
Kept on the account (`message_steps`) until changed; none picked means no message. Same template,
time and rules as the workers'; the number is set under *Staff & logins*.

Before the first one can go, the owner submits *Worker's daily work* under *WhatsApp messages* for
WhatsApp's approval (usually a day). A blank cannot hold a line break, so the orders are one line,
"WS-1002 Rajiv Sharma; WS-1005 …", cut at eight with "and N more".

**It needs a Render Cron Job**, because the web service sleeps on the free plan and cannot keep time:

1. Render → **New** → **Cron Job** → this repo, branch `main`.
2. Name `woodstar-daily-work`, same region as the web service, runtime **Python 3**.
3. Build command: `pip install -r requirements.txt`
4. Command: `python manage.py send_daily_work`
5. Schedule: `*/15 2-5 * * *` — every 15 minutes from 02:00 to 05:45 UTC, which is 7:30 to 11:15
   India time. That covers every time the owner can pick (8:00 to 11:00) plus a retry or two, and
   keeps the job's billed minutes small. Each run does nothing until the owner's time, read in India
   time. If the times on offer change (`WORK_TIMES` in `jobs/services.py`), change this schedule too.
6. Environment: the same values as the web service for `DATABASE_URL`, `DJANGO_SECRET_KEY`,
   `PYTHON_VERSION`, `WHATSAPP_APP_ID`, `GUPSHUP_UNIVERSAL_TOKEN`, and `WHATSAPP_PARTNER_EMAIL` /
   `WHATSAPP_PARTNER_SECRET`. When the token or the client secret is replaced, replace it here too.

Its log lists, for each run, every worker and what happened — or why nothing did ("not time yet",
"switched off", "WhatsApp has not approved the work message yet").

Each message is charged by WhatsApp and Gupshup. Replies to people who write in are spaced out (one a
minute per phone; "no order found" at most twice a day) so a chatty number cannot run up a bill.

**Who answers the number.** WoodStar's number is answered by the SD Ventures assistant (the AI-SaaS
platform), so the dashboard must not answer it as well. Instead the assistant asks the dashboard:
with `ORDER_STATUS_SECRET` set, `POST /hooks/order-status/` returns the words to send for a phone
number, and the *Switch on* button is replaced by "On". The dashboard's own incoming-message handler
(`/webhooks/whatsapp/`, switched on from *WhatsApp messages*) is only for a number nothing else answers.

Not verified against a live number at the time of writing: the calls follow the clinic platform's
client, parts of which are themselves marked unconfirmed there. The first real submission and send
are the test.

## Part deliveries

An order can go out in parts, by quantity. On the order, the owner or whoever is on *Dispatch* or *Delivered*
that day presses *Record delivery* and enters how many of each item go now (never more than is left). Each
save is a `Delivery` with its `DeliveryLine`s, listed on the order; the owner can remove one entered by mistake.
Under each item's quantity the order shows "25 of 40 delivered" or "All delivered ✓", and the tracking page
does the same.

With the WhatsApp tick on, the customer gets the *Part delivery* message (`part`, submitted for approval like
the others): what went in this delivery and what is still to come, items still with a supplier marked
"(on order)" (`material.delivery_words`). Until it is approved, the order update goes instead, its status
reading "Partly delivered. Delivered so far: …. Still to come: …" (`material.part_delivered`). The delivery is
saved whether or not the message goes. Deliveries never tick the *Delivered* step; staff tick it once
everything has gone.

## Birthday and anniversary wishes

New order and Edit order take an optional birthday and anniversary (day and month), kept per customer by
phone (`Customer`), and filled in again when that number places another order. The same Cron Job
(`send_daily_work`) sends the *Birthday wish* / *Anniversary wish* templates (`jobs/greetings.py`) on the day,
once the morning time has come, every day of the week, once per customer and year (`GreetingSent`), while the
owner has them switched on under *WhatsApp messages*. They are submitted to WhatsApp as **MARKETING**
(the order messages are UTILITY), which costs more per message.

## Reports, Plyboard periods, Directory

**Plyboard** has *This week · This month · Everything*. A week or month is a fresh board of the orders taken
in it (every column starts at zero); older orders still in progress are offered by a line above the board,
never hidden silently. *Everything* is the full board (the *Orders* menu, once "All orders", lists every order), its Delivered column limited to this week or month.
The owner gets *Save as CSV* (`/board/csv/`) and *Save as PDF* (`/board/print/`, grouped by step) for the
chosen view.

**Reports** (owner): weekly or monthly — orders taken, delivered, value delivered, and how many WhatsApp
messages the dashboard sent by kind (counts only; no rupee costs on screen). Each period has *Download CSV*
(`/reports/csv/`) and *Print / PDF* (`/reports/print/`). Made from the database on request; nothing stored.

**Customers** (owner; menu was "Directory", `jobs/directory.py`): one entry per phone number, built from every order, with name,
phone, address (set by the owner, else the latest order's site), order count, last order, total value and
balance due; searchable. A customer's page lists every order, their wish dates, *Edit name / address* and
*+ New order for them*.

## Customer chats

The shop's WhatsApp conversations live on the SD Ventures platform, which answers the number. The
dashboard shows them under *Customer chats* and sends a person's reply, without keeping a second copy:
`jobs/chats.py` calls the platform's own API (`/api/v1/conversations/`) signed in as one of the shop's
users there (`PLATFORM_EMAIL` / `PLATFORM_PASSWORD`). A reply is recorded on the platform like any staff
reply and quietens the assistant on that chat for a while. Each chat shows that customer's orders, found
by phone number, and can start a new order for them.

Open to the owner and to whoever has *Order received* as their duty that day. WhatsApp allows a free
reply only within 24 hours of the customer's last message; after that the reply box is replaced by a note.

## Run locally

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
$env:DJANGO_DEBUG="1"; .venv\Scripts\python manage.py migrate
$env:DJANGO_DEBUG="1"; .venv\Scripts\python manage.py test
$env:DJANGO_DEBUG="1"; .venv\Scripts\python manage.py runserver
```

Locally it uses SQLite. For sample people and orders, set `DEMO_PASSWORD` (8+ characters) and run
`manage.py seed_demo`; every sample account gets that password. It refuses to run on a database that
already has orders.

## Deploy (Render web service)

**Before anything else:** free web services share 750 hours a month across the workspace. With the
clinic API and the Delta Designs dashboard already there, a third free service can exhaust it, and
Render then suspends *all* of them. Either put this service on a paid instance, or host it in a
workspace of WoodStar's own.

1. **Database** — nothing to do by hand. `DATABASE_URL` (step 3) names a database `woodstar` on the
   Postgres instance, and the app creates it itself the first time it starts (`ensure_database`).
   Never point this app at another business's database.
2. **Web service** — New → Web Service → this repo, branch `main`:
   - Runtime: Python · same region as the database · Health check path: `/healthz`
   - Build command: `pip install -r requirements.txt && python manage.py collectstatic --noinput`
   - Start command: `python manage.py boot && gunicorn config.wsgi --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120 --access-logfile -`
     (`boot` is `ensure_database`, `migrate` and `bootstrap_owner` in one process: on the free plan every wake from sleep runs this again, and loading Django once instead of three times shortens it.)
   - One worker on purpose: the login lockout counter lives in memory.
3. **Environment variables**

   | Name | Value |
   |---|---|
   | `DJANGO_SECRET_KEY` | long random string (Render → Generate) |
   | `ALLOWED_HOSTS` | the dashboard's domain, e.g. `dashboard.example.in` |
   | `DATABASE_URL` | the instance's **Internal** Database URL with its last part changed to `/woodstar` |
   | `OWNER_USERNAME` / `OWNER_NAME` / `OWNER_PASSWORD` | the owner's first login |
   | `PYTHON_VERSION` | `3.12.10` |
   | `FIRST_JOB_NUMBER` | optional; the first order's number (default `1001`) |
   | `WHATSAPP_PARTNER_EMAIL` / `WHATSAPP_PARTNER_SECRET` | the Gupshup partner login, same values as on `sdventures-api` |
   | `GUPSHUP_UNIVERSAL_TOKEN` | optional; the same Universal Token as on `sdventures-api`. When set, every Gupshup call uses it instead of the partner login, which Gupshup retires on 1 Apr 2027. It lasts at most 60 days, so it is replaced on both services together |
   | `WHATSAPP_APP_ID` | the Gupshup app ID of WoodStar's WhatsApp number |
   | `PLATFORM_EMAIL` / `PLATFORM_PASSWORD` | a login of the shop's own on the SD Ventures platform; switches on *Customer chats* |
   | `PLATFORM_URL` | optional; the platform's address (default `https://www.sdventure.in`) |
   | `ORDER_STATUS_SECRET` | a long random string (Generate); the same value goes on `sdventures-api` |
   | `WHATSAPP_WEBHOOK_SECRET` | only if the dashboard itself answers the number; not needed with the assistant |

   Once the owner has signed in, **delete `OWNER_PASSWORD`** — the account already exists and the
   command never overwrites it.
4. **Domain** — Settings → Custom Domains → add the dashboard's domain, then add the CNAME Render shows
   at the registrar.
5. **First day** — the owner signs in, adds each worker under *Staff & logins*, then gives them their
   duty in *Today's team*.

Site and dashboard by SD Ventures.
