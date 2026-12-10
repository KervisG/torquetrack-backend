import django.db.models.deletion
import django.db.models.functions.datetime
import django.utils.timezone
from django.db import migrations, models

CARRIER_CHOICES = [
    ("DHL", "DHL"),
    ("UPS", "UPS"),
    ("FEDEX", "FedEx"),
    ("USPS", "USPS"),
    ("GOFO", "GoFo"),
    ("OTHER", "Other"),
]


def copy_tracking_to_shipments(apps, schema_editor):
    """Cada pedido con guía pasa a tener un `OrderShipment` con su guía, su
    transportista y la fecha de despacho que ya tenía."""
    Order = apps.get_model("checkout", "Order")
    OrderShipment = apps.get_model("checkout", "OrderShipment")
    orders = Order.objects.exclude(tracking_number="").exclude(carrier="")
    OrderShipment.objects.bulk_create(
        OrderShipment(
            order_id=order.pk,
            carrier=order.carrier,
            tracking_number=order.tracking_number,
            shipped_at=order.shipped_at or order.updated_at,
        )
        for order in orders.iterator()
    )


def copy_first_shipment_back(apps, schema_editor):
    """Al revertir, el pedido vuelve a una sola guía: la del primer paquete."""
    Order = apps.get_model("checkout", "Order")
    OrderShipment = apps.get_model("checkout", "OrderShipment")
    seen = set()
    for shipment in OrderShipment.objects.order_by("order_id", "shipped_at", "id"):
        if shipment.order_id in seen:
            continue
        seen.add(shipment.order_id)
        Order.objects.filter(pk=shipment.order_id).update(
            carrier=shipment.carrier, tracking_number=shipment.tracking_number
        )


class Migration(migrations.Migration):

    dependencies = [
        ("checkout", "0006_alter_order_carrier"),
    ]

    operations = [
        migrations.CreateModel(
            name="OrderShipment",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("carrier", models.TextField(choices=CARRIER_CHOICES)),
                ("tracking_number", models.TextField()),
                (
                    "shipped_at",
                    models.DateTimeField(
                        db_default=django.db.models.functions.datetime.Now(),
                        default=django.utils.timezone.now,
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="shipments",
                        to="checkout.order",
                    ),
                ),
            ],
            options={
                "db_table": "order_shipments",
                "ordering": ["shipped_at", "id"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("order", "carrier", "tracking_number"),
                        name="order_shipments_tracking",
                    )
                ],
            },
        ),
        migrations.RunPython(copy_tracking_to_shipments, copy_first_shipment_back),
        migrations.RemoveField(model_name="order", name="carrier"),
        migrations.RemoveField(model_name="order", name="tracking_number"),
    ]
