from jobs.models import AuditEntry, DeletedOrder, Job, JobItem, Purchase, StageTick
from jobs.tests.test_api import ApiTestCase


class DeleteOrderTests(ApiTestCase):
    """The owner can erase an order for good. Its number is never handed to another order."""

    def delete(self, user, job):
        return self.client_for(user).delete(f"/api/v1/jobs/{job['no'].split('-')[-1]}/")

    def add_purchase(self, item_ids):
        if not hasattr(self, "supplier_id"):
            res = self.client_for(self.owner).post("/api/v1/suppliers/", {"name": "Sharma Traders", "phone": "9829033333"}, format="json")
            self.supplier_id = res.json()["data"]["suppliers"][0]["id"]
        res = self.client_for(self.owner).post("/api/v1/purchases/", {"supplier_id": self.supplier_id, "item_ids": item_ids}, format="json")
        return res.json()["data"]["placed"]

    def test_the_owner_deletes_an_order_and_everything_on_it(self):
        job = self.new_job()
        res = self.delete(self.owner, job)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["message"], f"{job['no']} deleted.")
        self.assertFalse(Job.objects.exists())
        self.assertFalse(JobItem.objects.exists() or StageTick.objects.exists() or AuditEntry.objects.exists())
        self.assertEqual(self.client_for(self.owner).get(f"/api/v1/jobs/{job['no'].split('-')[-1]}/").status_code, 404)

    def test_a_worker_cannot_delete(self):
        job = self.new_job()
        for worker in (self.aman, self.ramesh):
            self.assertEqual(self.delete(worker, job).status_code, 403)
        self.assertTrue(Job.objects.exists())

    def test_the_number_is_never_given_again(self):
        first = self.new_job()
        last = self.new_job()
        self.delete(self.owner, last)
        after = self.new_job()
        self.assertNotEqual(after["no"], last["no"])
        self.assertEqual(int(after["no"].split("-")[-1]), int(last["no"].split("-")[-1]) + 1)
        self.assertTrue(DeletedOrder.objects.filter(number=int(last["no"].split("-")[-1]), deleted_by_name=self.owner.name).exists())
        self.assertNotEqual(first["no"], after["no"])

    def test_a_waiting_purchase_loses_the_items_and_is_called_off_when_empty(self):
        job = self.new_job()
        other = self.new_job()
        mine = [i["id"] for i in job["items"]]
        shared = self.add_purchase([mine[0], other["items"][0]["id"]])
        alone = self.add_purchase(mine[1:])
        self.delete(self.owner, job)
        self.assertFalse(Purchase.objects.filter(pk=alone).exists())
        self.assertEqual(list(Purchase.objects.get(pk=shared).items.values_list("id", flat=True)), [other["items"][0]["id"]])

    def test_a_received_purchase_is_left_as_it_is(self):
        job = self.new_job()
        po = self.add_purchase([job["items"][0]["id"]])
        self.assertEqual(self.client_for(self.owner).post(f"/api/v1/purchases/{po}/received/").status_code, 200)
        self.delete(self.owner, job)
        self.assertEqual(Purchase.objects.get(pk=po).status, Purchase.RECEIVED)

    def test_the_customer_link_says_the_order_is_no_longer_available(self):
        job = self.new_job()
        link = job["track"]
        self.assertEqual(self.client.get(link).status_code, 200)
        self.delete(self.owner, job)
        res = self.client.get(link)
        self.assertEqual(res.status_code, 404)
        self.assertContains(res, "no longer available", status_code=404)
