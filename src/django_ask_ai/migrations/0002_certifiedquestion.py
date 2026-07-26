# Generated manually for CertifiedQuestion

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("django_ask_ai", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CertifiedQuestion",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("question", models.TextField()),
                ("question_norm", models.CharField(db_index=True, max_length=64)),
                ("expression", models.TextField()),
                ("scope", models.CharField(blank=True, db_index=True, max_length=100)),
                ("model_label", models.CharField(blank=True, db_index=True, max_length=200)),
                ("language_hint", models.CharField(blank=True, max_length=32)),
                ("schema_hash", models.CharField(db_index=True, max_length=64)),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "certified_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="certified_questions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "source_log",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="certified_questions",
                        to="django_ask_ai.asklog",
                    ),
                ),
            ],
            options={
                "verbose_name": "certified question",
                "ordering": ["-updated_at"],
            },
        ),
        migrations.AddIndex(
            model_name="certifiedquestion",
            index=models.Index(
                fields=["scope", "active", "question_norm"],
                name="django_ask__scope_a9f1c2_idx",
            ),
        ),
        migrations.CreateModel(
            name="AskAnalytics",
            fields=[],
            options={
                "verbose_name": "ask analytics",
                "verbose_name_plural": "ask analytics",
                "proxy": True,
                "indexes": [],
                "constraints": [],
            },
            bases=("django_ask_ai.asklog",),
        ),
    ]
