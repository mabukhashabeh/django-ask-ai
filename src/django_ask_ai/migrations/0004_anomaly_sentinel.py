import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_ask_ai", "0003_drop_internal_tables"),
    ]

    operations = [
        migrations.AddField(
            model_name="certifiedquestion",
            name="watched",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text="When True, periodic snapshots feed the anomaly sentinel.",
            ),
        ),
        migrations.CreateModel(
            name="MetricSnapshot",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("value", models.FloatField()),
                ("captured_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "certified_question",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="snapshots",
                        to="django_ask_ai.certifiedquestion",
                    ),
                ),
            ],
            options={
                "verbose_name": "metric snapshot",
                "ordering": ["-captured_at"],
            },
        ),
        migrations.AddIndex(
            model_name="metricsnapshot",
            index=models.Index(
                fields=["certified_question", "captured_at"],
                name="django_ask__certifi_7f2a1b_idx",
            ),
        ),
    ]
