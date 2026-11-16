from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_ask_ai", "0004_anomaly_sentinel"),
    ]

    operations = [
        migrations.AddField(
            model_name="asklog",
            name="client_id",
            field=models.CharField(blank=True, db_index=True, max_length=200),
        ),
        migrations.AddField(
            model_name="asklog",
            name="token_subject",
            field=models.CharField(blank=True, max_length=255),
        ),
    ]
