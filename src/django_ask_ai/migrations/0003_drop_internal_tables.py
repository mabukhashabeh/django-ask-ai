# Generated manually — drop internal cache/session tables (moved to Django cache).

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("django_ask_ai", "0002_certifiedquestion"),
    ]

    operations = [
        migrations.DeleteModel(
            name="AskAnalytics",
        ),
        migrations.DeleteModel(
            name="AskCache",
        ),
        migrations.DeleteModel(
            name="AskSession",
        ),
    ]
