from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_ask_ai", "0005_asklog_client_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="asklog",
            name="token_issuer",
            field=models.CharField(blank=True, max_length=255),
        ),
    ]
