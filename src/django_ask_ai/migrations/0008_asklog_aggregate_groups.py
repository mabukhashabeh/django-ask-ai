from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_ask_ai", "0007_asklog_receipt"),
    ]

    operations = [
        migrations.AddField(
            model_name="asklog",
            name="aggregate_groups",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
