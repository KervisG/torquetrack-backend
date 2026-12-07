from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("checkout", "0003_refund_provider_refund_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="surcharge_total",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
        ),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.CheckConstraint(
                condition=models.Q(("surcharge_total__gte", 0)),
                name="orders_surcharge_total_non_negative",
            ),
        ),
    ]
