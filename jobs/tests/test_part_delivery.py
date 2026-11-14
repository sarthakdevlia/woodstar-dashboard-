from jobs import material, services
from jobs.models import AuditEntry, Delivery, Job
from jobs.tests.test_api import NEW_JOB

from .test_whatsapp import WhatsAppTestCase

LAMINATE = {"category": "laminate", "brand": "Hilaxe", "thickness": "0.8 mm", "qty": 50, "source": "supplier"}


class PartDeliveryTests(WhatsAppTestCase):
    """An order can go out in parts: each delivery records how many of each item went, and the
    customer is told what came and what is still to come. From setUp: Aman takes orders, Ramesh
    orders material; Salim is put on Dispatch here."""

    def setUp(self):
        super().setUp()
        services.set_duty(self.owner, self.salim.id, "dispatch", True)
        self.job = self.new_job(items=[NEW_JOB["items"][0], LAMINATE])   # 24 sheets of ply, 50 of laminate
        self.ply, self.lam = (i["id"] for i in self.job["items"])
        self.number = self.job["no"].split("-")[-1]

    def deliver(self, user, lines, notify=False):
        return self.client_for(user).post(f"/api/v1/jobs/{self.number}/deliveries/",
                                          {"lines": [{"item_id": i, "qty": q} for i, q in lines], "notify": notify}, format="json")

    def saved(self):
        return Job.objects.prefetch_related("ticks", "items__purchase", "items__delivery_lines").get(number=self.number)

    def test_dispatch_records_part_of_an_item(self):
        res = self.deliver(self.salim, [(self.ply, 10)])
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()["data"]
        self.assertEqual([i["delivered"] for i in data["items"]], [10, 0])
        self.assertEqual(data["deliveries"][0]["by"], self.salim.name)
        self.assertEqual(material.part_delivered(self.saved()),
                         "Partly delivered. Delivered so far: Plywood: Austin Marine · 19 mm · 8 × 4 ft — 10 of 24 sheets. "
                         "Still to come: Plywood: Austin Marine · 19 mm · 8 × 4 ft — 14 sheets; Laminate: Hilaxe · 0.8 mm — 50 sheets (on order)")
        # never ticks the order's Delivered step by itself
        self.assertFalse(self.saved().ticks.filter(stage="delivered").exists())
        self.assertTrue(AuditEntry.objects.filter(action=AuditEntry.MATERIAL, detail__startswith="delivered Plywood").exists())

    def test_cannot_deliver_more_than_is_left(self):
        self.deliver(self.salim, [(self.ply, 20)])
        res = self.deliver(self.salim, [(self.ply, 5)])
        self.assertEqual(res.status_code, 403)
        self.assertIn("Only 4 sheets", res.json()["message"])
        self.assertEqual(self.deliver(self.salim, [(self.ply, 0)]).status_code, 403)

    def test_who_may_record_and_remove(self):
        self.assertEqual(self.deliver(self.ramesh, [(self.ply, 1)]).status_code, 403)
        self.deliver(self.owner, [(self.ply, 1)])
        delivery = Delivery.objects.get()
        self.assertEqual(self.client_for(self.salim).delete(f"/api/v1/deliveries/{delivery.id}/").status_code, 403)
        self.assertEqual(self.client_for(self.owner).delete(f"/api/v1/deliveries/{delivery.id}/").status_code, 200)
        self.assertFalse(Delivery.objects.exists())

    def test_the_part_delivery_message_names_this_trip_and_what_is_left(self):
        self.approve("part")
        res = self.deliver(self.salim, [(self.ply, 24), (self.lam, 30)], notify=True)
        self.assertTrue(res.json()["data"]["notice"]["sent"], res.content)
        sent = self.gupshup.sent[-1]
        self.assertTrue(sent["template"].startswith("woodstar_part_"))
        params = " | ".join(sent["params"])
        self.assertIn("Plywood: Austin Marine · 19 mm · 8 × 4 ft — 24 of 24 sheets; Laminate: Hilaxe · 0.8 mm — 30 of 50 sheets", params)
        self.assertIn("Laminate: Hilaxe · 0.8 mm — 20 sheets (on order)", params)

    def test_until_it_is_approved_the_order_update_carries_it(self):
        self.approve("update")
        res = self.deliver(self.salim, [(self.ply, 10)], notify=True)
        self.assertTrue(res.json()["data"]["notice"]["sent"], res.content)
        self.assertIn("Partly delivered. Delivered so far:", " ".join(self.gupshup.sent[-1]["params"]))

    def test_the_delivery_is_kept_when_the_message_cannot_go(self):
        res = self.deliver(self.salim, [(self.ply, 10)], notify=True)   # nothing approved yet
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()["data"]["notice"]["sent"])
        self.assertTrue(Delivery.objects.exists())

    def test_the_tracking_page_shows_how_much_has_come(self):
        self.deliver(self.salim, [(self.ply, 24), (self.lam, 30)])
        res = self.client.get(self.job["track"])
        self.assertContains(res, "Partly delivered")
        self.assertContains(res, "All delivered ✓")
        self.assertContains(res, "30 of 50 delivered")

    def test_everything_delivered_is_not_a_part_delivery(self):
        self.deliver(self.salim, [(self.ply, 24), (self.lam, 50)])
        self.assertIsNone(material.part_delivered(self.saved()))
