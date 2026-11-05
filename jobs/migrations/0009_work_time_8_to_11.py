from datetime import time

from django.db import migrations


def into_the_window(apps, schema_editor):
    """The morning message now goes between 8:00 and 11:00; a time saved outside that moves to 9:00."""
    WorkSchedule = apps.get_model("jobs", "WorkSchedule")
    WorkSchedule.objects.exclude(send_at__gte=time(8, 0), send_at__lte=time(11, 0)).update(send_at=time(9, 0))


class Migration(migrations.Migration):

    dependencies = [
        ("jobs", "0008_deleted_order"),
    ]

    operations = [
        migrations.RunPython(into_the_window, migrations.RunPython.noop),
    ]
