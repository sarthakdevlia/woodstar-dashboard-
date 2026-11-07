from datetime import date, time

from django.utils import timezone

from jobs import services, whatsapp
from jobs.models import DailyWork, JobItem, WorkSent
from jobs.services import Denied

from .test_whatsapp import WhatsAppTestCase

EVERY_DAY = list(range(7))


class MorningTestCase(WhatsAppTestCase):
    def plan(self, on=True, at=time(8, 0), days=EVERY_DAY):
        services.save_work_schedule(self.owner, on, at, days)

    def run_now(self):
        return whatsapp.send_daily_work(timezone.localtime().replace(hour=11, minute=0))

    def work_sent(self):
        return [m for m in self.gupshup.sent if m.get("template", "").startswith("woodstar_work_")]

    def status(self, worker):
        return DailyWork.objects.get(day=services.today(), user=worker).status


class DailyWorkTests(MorningTestCase):
    """Each worker's work goes to them by itself, from the shop's number, once a day at the
    owner's chosen time. From setUp: Aman takes orders, Ramesh orders material, Salim (no
    WhatsApp number) receives it — so a new order waits for Ramesh."""

    def test_a_worker_with_orders_waiting_gets_them_once(self):
        self.approve("work")
        job = self.new_job()
        self.plan()
        self.run_now()
        self.assertEqual(len(self.work_sent()), 1)
        sent = self.work_sent()[0]
        self.assertEqual(sent["to"], "91" + self.ramesh.phone)
        self.assertIn(f"WS-{job['no'].split('-')[-1]} {job['customer']['name']}", " ".join(sent["params"]))
        self.assertEqual(self.status(self.ramesh), DailyWork.SENT)
        self.assertIsNone(WorkSent.objects.get(day=services.today(), user=self.ramesh).sent_by)
        # A second run the same day sends nothing more, whatever changes in between.
        services.set_duty(self.owner, self.ramesh.id, "arrived", True)
        self.run_now()
        self.assertEqual(len(self.work_sent()), 1)

    def test_nothing_waiting_means_no_message(self):
        """A message saying there is nothing to do costs the same as one that helps."""
        self.approve("work")
        self.new_job()
        self.plan()
        self.run_now()
        self.assertEqual(self.status(self.aman), DailyWork.NOTHING)   # taking orders has no queue
        self.assertEqual(self.status(self.salim), DailyWork.NOTHING)  # nothing has reached his step
        self.assertEqual([m["to"] for m in self.work_sent()], ["91" + self.ramesh.phone])

    def test_before_the_time_on_the_wrong_day_or_switched_off_nothing_goes(self):
        self.approve("work")
        self.new_job()
        now = timezone.localtime().replace(hour=11, minute=0)
        self.plan(at=time(11, 0))
        whatsapp.send_daily_work(now.replace(hour=10, minute=45))
        self.plan(days=[d for d in EVERY_DAY if d != now.weekday()])
        whatsapp.send_daily_work(now)
        self.plan(on=False)
        whatsapp.send_daily_work(now)
        self.assertEqual(self.work_sent(), [])
        self.assertFalse(DailyWork.objects.exists())

    def test_nothing_goes_until_whatsapp_approves_the_wording(self):
        self.new_job()
        self.plan()
        self.run_now()
        self.assertEqual(self.work_sent(), [])
        self.assertFalse(DailyWork.objects.exists())  # so it still goes once approved, the same morning

    def test_a_missing_number_is_tried_again_once_it_is_added(self):
        self.approve("work")
        self.new_job()
        services.set_duty(self.owner, self.salim.id, "ordered", True)
        self.plan()
        self.run_now()
        self.assertEqual(self.status(self.salim), DailyWork.NO_PHONE)
        self.salim.phone = "9829033333"
        self.salim.save()
        self.run_now()
        self.assertEqual(self.status(self.salim), DailyWork.SENT)

    def test_a_failed_send_is_retried_three_times_then_left(self):
        self.approve("work")
        self.new_job()
        self.plan()
        self.gupshup.fail = "provider down"
        for _ in range(5):
            self.run_now()
        row = DailyWork.objects.get(day=services.today(), user=self.ramesh)
        self.assertEqual((row.status, row.attempts), (DailyWork.FAILED, whatsapp.WORK_TRIES))
        self.assertIn("provider down", row.detail)

    def test_a_long_list_is_cut_short(self):
        """A template blank has a length limit, and a worker reads the rest on the dashboard."""
        jobs = [self.new_job() for _ in range(whatsapp.WORK_LIST_MAX + 2)]
        self.ramesh.lang = "en"
        values = whatsapp.work_values(self.ramesh, ["ordered"], services.waiting_at(["ordered"]), date(2026, 11, 4))
        self.assertTrue(values["orders"].endswith("and 2 more"))
        self.assertIn(jobs[0]["customer"]["name"], values["orders"])
        self.assertEqual(values["date"], "4 November")

    def test_a_hindi_reader_is_told_in_hindi(self):
        self.ramesh.lang = "hi"
        values = whatsapp.work_values(self.ramesh, ["ordered", "arrived"], [], date(2026, 11, 4))
        self.assertEqual(values["date"], "4 नवंबर")
        self.assertIn(" और ", values["duty"])


class OwnerMessageTests(MorningTestCase):
    """The owner can have a morning message too, listing the orders at the steps they pick."""

    def setUp(self):
        super().setUp()
        self.owner.phone, self.owner.lang = "9829044444", "en"
        self.owner.save()

    def to_owner(self):
        return [m for m in self.work_sent() if m["to"] == "91" + self.owner.phone]

    def test_the_owner_gets_nothing_until_steps_are_picked(self):
        self.approve("work")
        self.new_job()
        self.plan()
        self.run_now()
        self.assertEqual(self.to_owner(), [])
        self.assertEqual(self.status(self.owner), DailyWork.NO_DUTY)

    def test_the_owner_gets_the_orders_at_the_picked_steps(self):
        self.approve("work")
        job = self.new_job()
        res = self.client_for(self.owner).put("/api/v1/roster/", {"user_id": self.owner.id, "stage": "ordered", "on": True}, format="json")
        team = res.json()["data"]
        self.assertEqual(team["roster"][str(self.owner.id)], ["ordered"])
        self.assertEqual([o["id"] for o in team["owners"]], [self.owner.id])
        self.plan()
        self.run_now()
        self.assertEqual(len(self.to_owner()), 1)
        self.assertIn(job["customer"]["name"], " ".join(self.to_owner()[0]["params"]))
        self.assertEqual(self.status(self.owner), DailyWork.SENT)

    def test_the_owners_steps_are_kept_and_change_nothing_for_staff(self):
        services.set_duty(self.owner, self.owner.id, "dispatch", True)
        services.set_duty(self.owner, self.owner.id, "ordered", True)
        services.set_duty(self.owner, self.owner.id, "dispatch", False)
        self.owner.refresh_from_db()
        self.assertEqual(services.owner_steps(self.owner), ["ordered"])
        self.assertNotIn(self.owner.id, services.roster_for(services.today()))
        self.assertEqual(services._on_duty_names("ordered", services.today()), [self.ramesh.name])

    def test_a_worker_cannot_pick_the_owners_steps(self):
        with self.assertRaises(Denied):
            services.set_duty(self.ramesh, self.owner.id, "ordered", True)


class WorkScheduleApiTests(WhatsAppTestCase):
    URL = "/api/v1/roster/auto/"

    def test_the_owner_sets_the_time_and_days(self):
        res = self.client_for(self.owner).put(self.URL, {"on": True, "time": "10:30", "days": [0, 2, 4]}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        auto = res.json()["data"]["auto"]
        self.assertEqual((auto["on"], auto["time"], auto["days"]), (True, "10:30", [0, 2, 4]))

    def test_only_a_time_from_8_to_11_is_taken(self):
        for bad in ("07:30", "11:30", "12:00", "09:15"):
            res = self.client_for(self.owner).put(self.URL, {"on": True, "time": bad, "days": [0]}, format="json")
            self.assertFalse(res.json()["success"], bad)
        res = self.client_for(self.owner).put(self.URL, {"on": True, "time": "11:00", "days": [0]}, format="json")
        auto = res.json()["data"]["auto"]
        self.assertEqual(auto["time"], "11:00")
        self.assertEqual(auto["times"], ["08:00", "08:30", "09:00", "09:30", "10:00", "10:30", "11:00"])

    def test_switching_on_needs_a_day(self):
        res = self.client_for(self.owner).put(self.URL, {"on": True, "time": "09:00", "days": []}, format="json")
        self.assertFalse(res.json()["success"])

    def test_a_worker_cannot_change_it(self):
        res = self.client_for(self.ramesh).put(self.URL, {"on": True, "time": "09:00", "days": [0]}, format="json")
        self.assertFalse(res.json()["success"])
        self.assertFalse(services.work_schedule().on)

    def test_the_owner_alone_saves_it_through_the_service(self):
        with self.assertRaises(Denied):
            services.save_work_schedule(self.ramesh, True, time(9, 0), [0])


class OnOrderWordingTests(WhatsAppTestCase):
    def test_an_item_from_a_supplier_is_called_on_order(self):
        self.assertEqual(dict(JobItem.SOURCE_CHOICES)[JobItem.SUPPLIER], "On order")
