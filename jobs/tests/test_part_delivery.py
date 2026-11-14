from jobs import material, services
from jobs.models import AuditEntry, Job, JobItem
from jobs.tests.test_api import NEW_JOB

from .test_whatsapp import WhatsAppTestCase

LAMINATE = {"category": "laminate", "brand": "Hilaxe", "thickness": "0.8 mm", "qty": 7, "source": "supplier"}


class PartDeliveryTests(WhatsAppTestCase):
    """An order can go out in parts: items are marked delivered one by one, and the customer's
    update says what has come and what is still to come. From setUp: Aman takes orders, Ramesh
    orders material; nobody is on Dispatch or Delivered until a test says so."""

    def setUp(self):
        super().setUp()
        services.set_duty(self.owner, self.salim.id, "dispatch", True)

    def mark(self, user, item_id, delivered=True):
        return self.client_for(user).put(f"/api/v1/items/{item_id}/delivered/", {"delivered": delivered}, format="json")

    def three_items(self):
        return self.new_job(items=[*NEW_JOB["items"], LAMINATE])

    def test_dispatch_marks_items_and_the_order_says_partly_delivered(self):
        job = self.three_items()
        ids = [i["id"] for i in job["items"]]
        res = self.mark(self.salim, ids[0])
        self.assertEqual(res.status_code, 200, res.content)
        self.mark(self.salim, ids[1])
        item = res.json()["data"]["items"][0]
        self.assertEqual(item["delivered"]["by"], self.salim.name)
        saved = Job.objects.get(number=job["no"].split("-")[-1])
        said = material.part_delivered(saved)
        self.assertEqual(said, "Partly delivered: 2 of 3 items delivered. Still to come: Laminate: Hilaxe · 0.8 mm × 7 sheets (on order)")
        self.assertTrue(material.part_delivered(saved, hindi=True).startswith("आंशिक डिलीवरी: 3 में से 2 सामान पहुँच गए।"))
        # it never ticks the order's Delivered step by itself
        self.assertFalse(saved.ticks.filter(stage="delivered").exists())
        self.assertEqual(AuditEntry.objects.filter(job=saved, action=AuditEntry.MATERIAL, detail__startswith="delivered").count(), 2)

    def test_only_the_owner_or_dispatch_and_delivered_can_mark(self):
        job = self.three_items()
        item_id = job["items"][0]["id"]
        self.assertEqual(self.mark(self.ramesh, item_id).status_code, 403)
        self.assertEqual(self.mark(self.owner, item_id).status_code, 200)
        self.assertEqual(self.mark(self.owner, item_id, delivered=False).status_code, 200)
        self.assertIsNone(JobItem.objects.get(pk=item_id).delivered_at)

    def test_the_update_message_carries_the_part_delivery(self):
        self.approve("update")
        job = self.three_items()
        for item in job["items"][:2]:
            self.mark(self.salim, item["id"])
        res = self.client_for(self.owner).post(f"/api/v1/jobs/{job['no'].split('-')[-1]}/messages/", {"kind": "update"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        params = " ".join(self.gupshup.sent[-1]["params"])
        self.assertIn("Partly delivered: 2 of 3 items delivered. Still to come: Laminate", params)

    def test_nothing_or_everything_delivered_is_not_a_part_delivery(self):
        job = self.three_items()
        saved = Job.objects.get(number=job["no"].split("-")[-1])
        self.assertIsNone(material.part_delivered(saved))
        for item in job["items"]:
            self.mark(self.salim, item["id"])
        self.assertIsNone(material.part_delivered(saved))

    def test_the_tracking_page_shows_each_item(self):
        job = self.three_items()
        self.mark(self.salim, job["items"][0]["id"])
        res = self.client.get(job["track"])
        self.assertContains(res, "Partly delivered")
        self.assertContains(res, "✓ Delivered", count=1)
        self.assertContains(res, "Still to come", count=2)
