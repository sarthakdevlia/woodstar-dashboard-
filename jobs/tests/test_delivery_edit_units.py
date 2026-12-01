from jobs import catalog, services
from jobs.models import AuditEntry, Delivery, JobItem
from jobs.tests.test_api import NEW_JOB

from . import test_part_delivery
from .test_whatsapp import WhatsAppTestCase


class DeliveryEditTests(WhatsAppTestCase):
    """A delivery already saved can be corrected by whoever may record one. Same set-up as the
    part-delivery tests: 24 sheets of ply and 50 of laminate, Salim on Dispatch."""

    def setUp(self):
        super().setUp()
        services.set_duty(self.owner, self.salim.id, "dispatch", True)
        self.job = self.new_job(items=[NEW_JOB["items"][0], test_part_delivery.LAMINATE])
        self.ply, self.lam = (i["id"] for i in self.job["items"])
        self.number = self.job["no"].split("-")[-1]

    deliver = test_part_delivery.PartDeliveryTests.deliver

    def change(self, user, delivery_id, lines, notify=None):
        body = {"lines": [{"item_id": i, "qty": q} for i, q in lines]}
        if notify is not None:
            body["notify"] = notify
        return self.client_for(user).patch(f"/api/v1/deliveries/{delivery_id}/", body, format="json")

    def first(self):
        self.deliver(self.salim, [(self.ply, 20)])
        return Delivery.objects.get().id

    def test_quantities_are_corrected_and_written_down(self):
        delivery = self.first()
        res = self.change(self.salim, delivery, [(self.ply, 15), (self.lam, 10)])
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()["data"]
        self.assertEqual([i["delivered"] for i in data["items"]], [15, 10])
        self.assertEqual(len(data["deliveries"]), 1)
        self.assertFalse(data["notice"]["asked"])   # a correction is not messaged unless asked
        self.assertEqual(self.gupshup.sent, [])
        log = AuditEntry.objects.filter(detail__startswith="changed the delivery").get().detail
        self.assertIn("Plywood: Austin Marine · 19 mm · 8 × 4 ft 20 → 15 sheets", log)
        self.assertIn("Laminate: Hilaxe · 0.8 mm 0 → 10 sheets", log)

    def test_the_limit_counts_what_this_delivery_already_had(self):
        delivery = self.first()
        self.deliver(self.salim, [(self.ply, 2)])          # 22 of 24 gone over two deliveries
        self.assertEqual(self.change(self.salim, delivery, [(self.ply, 22)]).status_code, 200)
        res = self.change(self.salim, delivery, [(self.ply, 23)])
        self.assertEqual(res.status_code, 403)
        self.assertIn("At most 22 sheets", res.json()["message"])

    def test_all_zero_removes_the_delivery(self):
        delivery = self.first()
        res = self.change(self.salim, delivery, [(self.ply, 0)])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["data"]["deliveries"], [])
        self.assertFalse(Delivery.objects.exists())

    def test_who_may_correct(self):
        delivery = self.first()
        self.assertEqual(self.change(self.ramesh, delivery, [(self.ply, 1)]).status_code, 403)
        self.assertEqual(self.change(self.owner, delivery, [(self.ply, 1)]).status_code, 200)
        self.assertEqual(self.change(self.owner, delivery, [(self.ply, 1)]).status_code, 403)   # nothing changed

    def test_the_corrected_figures_can_be_sent(self):
        self.approve("part")
        delivery = self.first()
        res = self.change(self.salim, delivery, [(self.ply, 12)], notify=True)
        self.assertTrue(res.json()["data"]["notice"]["sent"], res.content)
        self.assertIn("12 of 24 sheets", " | ".join(self.gupshup.sent[-1]["params"]))


OTHER = {"category": "other", "brand": "Edgeband tape", "size": "22 mm", "qty": 50, "unit": "metres"}


class OtherUnitTests(WhatsAppTestCase):
    def test_an_other_item_keeps_its_unit_everywhere(self):
        job = self.new_job(items=[NEW_JOB["items"][0], OTHER])
        item = job["items"][1]
        self.assertEqual(item["unit"], "metres")
        self.assertEqual(job["items"][0]["unit"], "sheets")
        self.assertEqual(catalog.item_line(JobItem.objects.get(pk=item["id"])), "Edgeband tape · 22 mm × 50 metres")
        page = self.client.get(f"/t/{JobItem.objects.get(pk=item['id']).job.track_token}/")
        self.assertContains(page, "× 50 metres")

    def test_pcs_is_the_default_and_other_categories_ignore_a_unit(self):
        job = self.new_job(items=[{**NEW_JOB["items"][0], "unit": "kg"}, {**OTHER, "unit": ""}])
        self.assertEqual([i["unit"] for i in job["items"]], ["sheets", "pcs"])
        self.assertEqual(list(JobItem.objects.values_list("unit", flat=True)), ["", ""])

    def test_an_unknown_unit_is_refused(self):
        res = self.client_for(self.owner).post("/api/v1/jobs/", {**NEW_JOB, "items": [{**OTHER, "unit": "tonnes"}]}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_editing_changes_the_unit(self):
        job = self.new_job(items=[OTHER])
        item = job["items"][0]
        res = self.client_for(self.owner).patch(f"/api/v1/jobs/{job['no'].split('-')[-1]}/",
                                                {"items": [{**OTHER, "id": item["id"], "unit": "kg"}]}, format="json")
        self.assertEqual(res.json()["data"]["items"][0]["unit"], "kg")
        self.assertTrue(AuditEntry.objects.filter(action=AuditEntry.EDITED, detail__contains="items").exists())
