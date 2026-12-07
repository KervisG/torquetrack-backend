from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("quotes", "0002_db_on_delete"),
    ]

    operations = [
        migrations.AddField(
            model_name="quote",
            name="surcharge_total",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
        ),
        migrations.AddConstraint(
            model_name="quote",
            constraint=models.CheckConstraint(
                condition=models.Q(("surcharge_total__gte", 0)),
                name="quotes_surcharge_total_non_negative",
            ),
        ),
    ]
