"""Migración `0007_order_shipments`: la guía única que tenía cada pedido pasa a
ser su primer `OrderShipment`, con su transportista y su fecha de despacho.

Corre la migración real contra la base de tests (`transaction=True`) y al final
deja el esquema en la última migración para los demás tests."""
import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("checkout", "0006_alter_order_carrier")]
AFTER = [("checkout", "0007_order_shipments")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_existing_tracking_numbers_become_the_first_package():
    try:
        old_apps = _migrate(BEFORE)
        Order = old_apps.get_model("checkout", "Order")
        shipped_at = timezone.now()
        Order.objects.create(
            id="ord_shipped",
            number="O90001",
            fulfillment_status="SHIPPED",
            carrier="FEDEX",
            tracking_number="123456789012",
            shipped_at=shipped_at,
        )
        Order.objects.create(id="ord_pending", number="O90002")

        new_apps = _migrate(AFTER)

        OrderShipment = new_apps.get_model("checkout", "OrderShipment")
        assert list(
            OrderShipment.objects.values_list(
                "order_id", "carrier", "tracking_number", "shipped_at"
            )
        ) == [("ord_shipped", "FEDEX", "123456789012", shipped_at)]
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
