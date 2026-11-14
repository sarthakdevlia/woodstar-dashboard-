import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def items_marked_to_deliveries(apps, schema_editor):
    """An item marked delivered (the earlier, all-or-nothing way) becomes a delivery of all of it."""
    JobItem = apps.get_model("jobs", "JobItem")
    Delivery = apps.get_model("jobs", "Delivery")
    DeliveryLine = apps.get_model("jobs", "DeliveryLine")
    for item in JobItem.objects.exclude(delivered_at=None):
        delivery = Delivery.objects.create(job_id=item.job_id, by_name=item.delivered_by_name or "Staff", at=item.delivered_at)
        DeliveryLine.objects.create(delivery=delivery, item=item, qty=item.qty)


class Migration(migrations.Migration):

    dependencies = [
        ("jobs", "0010_item_delivered"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Delivery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("by_name", models.CharField(max_length=80)),
                ("at", models.DateTimeField(default=django.utils.timezone.now)),
                ("by", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("job", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="deliveries", to="jobs.job")),
            ],
            options={"db_table": "deliveries", "ordering": ["at", "id"]},
        ),
        migrations.CreateModel(
            name="DeliveryLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("qty", models.PositiveIntegerField()),
                ("delivery", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="jobs.delivery")),
                ("item", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="delivery_lines", to="jobs.jobitem")),
            ],
            options={"db_table": "delivery_lines", "ordering": ["id"]},
        ),
        migrations.RunPython(items_marked_to_deliveries, migrations.RunPython.noop),
        migrations.RemoveField(model_name="jobitem", name="delivered_at"),
        migrations.RemoveField(model_name="jobitem", name="delivered_by_name"),
    ]
