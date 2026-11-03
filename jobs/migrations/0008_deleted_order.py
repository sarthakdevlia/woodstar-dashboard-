from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("jobs", "0007_daily_work_messages"),
    ]

    operations = [
        migrations.CreateModel(
            name="DeletedOrder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.PositiveIntegerField(unique=True)),
                ("deleted_by_name", models.CharField(max_length=80)),
                ("deleted_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={"db_table": "deleted_orders"},
        ),
    ]
