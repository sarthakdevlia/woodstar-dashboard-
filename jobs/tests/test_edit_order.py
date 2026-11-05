from jobs.models import AuditEntry, Job, JobItem, StageTick
from jobs.tests.test_api import NEW_JOB, ApiTestCase


class EditOrderTests(ApiTestCase):
    """An order taken down wrong is corrected by the owner or by whoever is on Order received
    today. From setUp: Aman takes orders, Ramesh orders material."""

    def number(self, job):
        return job["no"].split("-")[-1]

    def patch(self, user, job, body):
        return self.client_for(user).patch(f"/api/v1/jobs/{self.number(job)}/", body, format="json")

    def items_of(self, job, **change):
        """The order's items as the edit form sends them back, with `change` applied by kind."""
        out = []
        for item in job["items"]:
            sent = {"id": item["id"], "category": item["cat"], "qty": item["qty"], "source": item["source"],
                    **{f: item.get(f, "") for f in ("brand", "thickness", "size", "pack")}}
            out.append({**sent, **change.get(item["cat"], {})})
        return out

    def test_the_counter_corrects_the_customer_and_the_date(self):
        job = self.new_job(self.aman)
        res = self.patch(self.aman, job, {"customer_name": "Rajesh Kumar Meena", "due": "2026-10-25", "site": "Talwandi"})
        self.assertEqual(res.status_code, 200, res.content)
        saved = Job.objects.get(number=self.number(job))
        self.assertEqual((saved.customer_name, saved.due.isoformat(), saved.site), ("Rajesh Kumar Meena", "2026-10-25", "Talwandi"))
        entry = AuditEntry.objects.filter(job=saved, action=AuditEntry.EDITED).get()
        self.assertEqual((entry.actor_name, entry.detail), (self.aman.name, "customer name, site, promised date"))

    def test_someone_not_at_the_counter_cannot_edit(self):
        job = self.new_job()
        res = self.patch(self.ramesh, job, {"customer_name": "Someone else"})
        self.assertEqual(res.status_code, 403)
        self.assertIn("Order received", res.json()["message"])

    def test_money_stays_the_owners(self):
        job = self.new_job()
        self.patch(self.aman, job, {"amount": 1, "advance": 1, "notes": "call first"})
        saved = Job.objects.get(number=self.number(job))
        self.assertEqual((int(saved.amount), int(saved.advance), saved.notes), (NEW_JOB["amount"], NEW_JOB["advance"], "call first"))

    def test_items_are_changed_added_and_removed(self):
        job = self.new_job(items=[{**NEW_JOB["items"][0], "source": "stock"}, {**NEW_JOB["items"][1], "source": "stock"}])
        items = self.items_of(job, ply={"qty": 30})
        items = [items[0], {"category": "laminate", "brand": "Greenlam", "thickness": "1.0 mm", "qty": 4}]   # adhesive out, laminate in
        res = self.patch(self.owner, job, {"items": items})
        self.assertEqual(res.status_code, 200, res.content)
        saved = list(JobItem.objects.filter(job__number=self.number(job)).order_by("position"))
        self.assertEqual([(i.category, i.qty) for i in saved], [("ply", 30), ("laminate", 4)])
        self.assertEqual(saved[0].id, job["items"][0]["id"])
        self.assertEqual(saved[0].source, JobItem.UNCHECKED)        # changed, so it is checked again
        self.assertIn("items", AuditEntry.objects.get(action=AuditEntry.EDITED).detail)

    def test_an_unchanged_item_keeps_its_marking(self):
        job = self.new_job(items=[{**NEW_JOB["items"][0], "source": "stock"}, NEW_JOB["items"][1]])
        self.patch(self.owner, job, {"items": self.items_of(job), "notes": "x"})
        self.assertEqual(JobItem.objects.get(pk=job["items"][0]["id"]).source, JobItem.STOCK)
        self.assertEqual(AuditEntry.objects.get(action=AuditEntry.EDITED).detail, "notes")

    def test_an_item_on_a_purchase_stays_as_it_is(self):
        job = self.new_job()
        res = self.client_for(self.owner).post("/api/v1/suppliers/", {"name": "Sharma Traders", "phone": "9829033333"}, format="json")
        supplier_id = res.json()["data"]["suppliers"][0]["id"]
        ply = job["items"][0]["id"]
        self.client_for(self.owner).post("/api/v1/purchases/", {"supplier_id": supplier_id, "item_ids": [ply]}, format="json")
        # a change to it is ignored
        self.patch(self.owner, job, {"items": self.items_of(job, ply={"qty": 99})})
        self.assertEqual(JobItem.objects.get(pk=ply).qty, NEW_JOB["items"][0]["qty"])
        # and it cannot be taken off the order
        res = self.patch(self.owner, job, {"items": [i for i in self.items_of(job) if i["id"] != ply]})
        self.assertEqual(res.status_code, 403)
        self.assertIn("Cancel that purchase first", res.json()["message"])
        self.assertTrue(JobItem.objects.filter(pk=ply).exists())

    def test_steps_number_and_link_stay(self):
        job = self.new_job()
        self.tick(self.owner, self.number(job), "ordered")
        self.patch(self.owner, job, {"customer_phone": "9829099999", "items": self.items_of(job, ply={"brand": "Murphy"})})
        saved = Job.objects.get(number=self.number(job))
        self.assertEqual(f"/t/{saved.track_token}/", job["track"])
        self.assertEqual(set(StageTick.objects.filter(job=saved).values_list("stage", flat=True)), {"received", "ordered"})
        self.assertEqual(saved.customer_phone, "9829099999")

    def test_an_item_needs_its_kind_and_quantity(self):
        job = self.new_job()
        res = self.patch(self.owner, job, {"items": [{"id": job["items"][0]["id"], "category": "ply"}]})
        self.assertEqual(res.status_code, 400)
        res = self.patch(self.owner, job, {"items": []})
        self.assertEqual(res.status_code, 400)
