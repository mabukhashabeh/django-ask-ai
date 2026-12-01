from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_ask_ai", "0006_asklog_token_issuer"),
    ]

    operations = [
        migrations.AddField(
            model_name="asklog",
            name="receipt",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
