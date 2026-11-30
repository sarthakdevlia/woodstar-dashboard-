from datetime import timedelta

from django.utils import timezone

from jobs import greetings, reports, services
from jobs.models import Customer, GreetingSent
from jobs.stages import STAGES
from jobs.tests.test_api import NEW_JOB

from .test_whatsapp import WhatsAppTestCase


class WishTests(WhatsAppTestCase):
    """Birthday and anniversary dates are kept per customer, by phone, and a wish goes by
    itself on the day once the owner switches it on and WhatsApp has approved it."""

    def at_eleven(self):
        return timezone.localtime().replace(hour=11, minute=0)

    def today(self):
        return f"{self.at_eleven():%m-%d}"

    def test_dates_are_kept_by_phone_and_offered_on_the_next_order(self):
        self.new_job(birthday="03-15", anniversary="")
        customer = Customer.objects.get(phone=NEW_JOB["customer_phone"])
        self.assertEqual((customer.birthday, customer.anniversary, customer.name), ("03-15", "", NEW_JOB["customer_name"]))
        res = self.client_for(self.aman).get(f"/api/v1/customers/{NEW_JOB['customer_phone']}/")
        self.assertEqual(res.json()["data"], {"birthday": "03-15", "anniversary": ""})
        # an order without dates leaves them as they were
        self.new_job()
        self.assertEqual(Customer.objects.get().birthday, "03-15")

    def test_half_a_date_is_refused(self):
        res = self.client_for(self.owner).post("/api/v1/jobs/", {**NEW_JOB, "birthday": "15"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_editing_an_order_changes_the_dates_and_shows_them(self):
        job = self.new_job()
        res = self.client_for(self.owner).patch(f"/api/v1/jobs/{job['no'].split('-')[-1]}/", {"anniversary": "11-30"}, format="json")
        self.assertEqual(res.json()["data"]["customer"]["anniversary"], "11-30")

    def test_a_wish_goes_once_on_the_day_when_switched_on(self):
        self.new_job(birthday=self.today())
        self.approve("birthday")
        self.assertEqual(greetings.send_greetings(self.at_eleven()), [("wishes", "switched off")])
        greetings.set_on(self.owner, True)
        greetings.send_greetings(self.at_eleven())
        greetings.send_greetings(self.at_eleven())
        wishes = [m for m in self.gupshup.sent if m.get("template", "").startswith("woodstar_birthday_")]
        self.assertEqual(len(wishes), 1)
        self.assertEqual(wishes[0]["to"], "91" + NEW_JOB["customer_phone"])
        self.assertEqual(GreetingSent.objects.get().status, GreetingSent.SENT)

    def test_nothing_before_the_morning_time_or_before_approval(self):
        self.new_job(birthday=self.today())
        greetings.set_on(self.owner, True)
        services.save_work_schedule(self.owner, False, services.WORK_TIMES[-1], [0])   # 11:00
        self.assertEqual(greetings.send_greetings(self.at_eleven() - timedelta(minutes=30)), [("wishes", "not time yet")])
        self.assertIn(("birthday", "not approved by WhatsApp yet"), greetings.send_greetings(self.at_eleven()))
        self.assertFalse(GreetingSent.objects.exists())

    def test_wishes_are_submitted_as_marketing(self):
        self.approve("anniversary")
        self.assertEqual(self.gupshup.submitted[-1]["category"], "MARKETING")

    def test_only_the_owner_switches_wishes(self):
        res = self.client_for(self.aman).put("/api/v1/whatsapp/greetings/", {"on": True}, format="json")
        self.assertEqual(res.status_code, 403)

    def test_a_leap_day_birthday_is_wished_on_the_28th(self):
        self.assertEqual(greetings._today_keys(timezone.datetime(2027, 2, 28).date()), ["02-28", "02-29"])
        self.assertEqual(greetings._today_keys(timezone.datetime(2028, 2, 28).date()), ["02-28"])


class ReportTests(WhatsAppTestCase):
    def deliver_all(self, job):
        for stage in [s["key"] for s in STAGES][1:]:
            self.tick(self.owner, job["no"].split("-")[-1], stage)

    def test_the_step_is_called_material_ready(self):
        self.assertEqual(STAGES[2]["label"], "Material ready")

    def test_a_week_counts_orders_and_messages(self):
        self.approve("update")
        job = self.new_job()
        self.press(self.owner, job["no"].split("-")[-1])
        self.deliver_all(job)
        res = self.client_for(self.owner).get("/api/v1/reports/?period=week")
        week = res.json()["data"]["rows"][0]
        self.assertEqual((week["taken"], week["delivered"], week["value"]), (1, 1, NEW_JOB["amount"]))
        self.assertEqual(week["messages"]["update"], 1)
        self.assertNotIn("cost", week)   # counts only: no rupees for messages on screen

    def test_the_csv_and_the_printable_page(self):
        job = self.new_job()
        self.deliver_all(job)
        start = reports.period_start(timezone.localdate(), "month").isoformat()
        res = self.client_for(self.owner).get(f"/reports/csv/?period=month&start={start}")
        self.assertEqual(res["Content-Type"], "text/csv; charset=utf-8")
        text = res.content.decode("utf-8-sig")
        self.assertIn("Order no.,Customer", text)
        self.assertIn(job["no"], text)
        page = self.client_for(self.owner).get(f"/reports/print/?period=month&start={start}")
        self.assertContains(page, job["no"])

    def test_reports_are_the_owners(self):
        start = timezone.localdate().isoformat()
        self.assertEqual(self.client_for(self.aman).get("/api/v1/reports/").status_code, 403)
        self.assertEqual(self.client_for(self.aman).get(f"/reports/csv/?period=week&start={start}").status_code, 404)


class DirectoryTests(WhatsAppTestCase):
    """Everyone the shop has taken an order from, one entry per phone, with all their orders."""

    def test_one_entry_per_phone_with_totals_and_latest_site(self):
        self.new_job()
        self.new_job(customer_name="Rajesh Meena (Meena Interiors)", site="Talwandi")
        self.new_job(customer_name="Sunita Jain", customer_phone="9829099999", site="Dadabari")
        res = self.client_for(self.owner).get("/api/v1/directory/")
        people = res.json()["data"]["results"]
        self.assertEqual([p["phone"] for p in people], [NEW_JOB["customer_phone"], "9829099999"])
        rajesh = people[0]
        self.assertEqual((rajesh["orders"], rajesh["address"], rajesh["name"]), (2, "Talwandi", "Rajesh Meena (Meena Interiors)"))
        self.assertEqual(rajesh["value"], 2 * NEW_JOB["amount"])

    def test_a_customer_page_lists_every_order_and_takes_an_address(self):
        first = self.new_job()
        second = self.new_job()
        url = f"/api/v1/directory/{NEW_JOB['customer_phone']}/"
        data = self.client_for(self.owner).get(url).json()["data"]
        self.assertEqual([o["no"] for o in data["orders"]], [second["no"], first["no"]])
        res = self.client_for(self.owner).patch(url, {"name": "Meena Interiors", "address": "12, Talwandi, Kota"}, format="json")
        self.assertEqual(res.json()["data"]["customer"]["address"], "12, Talwandi, Kota")
        listed = self.client_for(self.owner).get("/api/v1/directory/").json()["data"]["results"][0]
        self.assertEqual((listed["name"], listed["address"]), ("Meena Interiors", "12, Talwandi, Kota"))

    def test_the_directory_is_the_owners(self):
        self.new_job()
        self.assertEqual(self.client_for(self.aman).get("/api/v1/directory/").status_code, 403)
        self.assertEqual(self.client_for(self.owner).get("/api/v1/directory/9000000000/").status_code, 403)


class BoardExportTests(WhatsAppTestCase):
    def test_this_weeks_board_as_csv_and_printable(self):
        job = self.new_job()
        res = self.client_for(self.owner).get("/board/csv/?period=week")
        text = res.content.decode("utf-8-sig")
        self.assertIn("Order no.,Customer,Phone,Site,Items,Step reached", text)
        self.assertIn(f"{job['no']},{NEW_JOB['customer_name']}", text)
        page = self.client_for(self.owner).get("/board/print/?period=month")
        self.assertContains(page, "Plyboard · this month")
        self.assertContains(page, job["no"])

    def test_an_older_order_is_not_in_this_weeks_list(self):
        job = self.new_job()
        from jobs.models import Job
        Job.objects.filter(number=job["number"]).update(created_at=timezone.now() - timedelta(days=40))
        self.assertNotIn(job["no"], self.client_for(self.owner).get("/board/csv/?period=week").content.decode("utf-8-sig"))
        self.assertIn(job["no"], self.client_for(self.owner).get("/board/csv/?period=all").content.decode("utf-8-sig"))

    def test_saving_the_board_is_the_owners(self):
        self.assertEqual(self.client_for(self.aman).get("/board/csv/?period=week").status_code, 404)
