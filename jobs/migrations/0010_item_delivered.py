from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("jobs", "0009_work_time_8_to_11"),
    ]

    operations = [
        migrations.AddField(
            model_name="jobitem",
            name="delivered_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="jobitem",
            name="delivered_by_name",
            field=models.CharField(blank=True, max_length=80),
        ),
    ]
