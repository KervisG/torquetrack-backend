"""`/api/admin/suppliers/`: lista de proveedores para las órdenes de compra.
Leer pide `purchase_orders.view`; crear, editar y borrar, `purchase_orders.manage`.
"""
import importlib
from datetime import timedelta

import pytest
from django.apps import apps as django_apps
from django.utils import timezone

from apps.purchasing.models import PurchaseOrder, Supplier
from tests.factories import create_staff_user, session_client

pytestmark = pytest.mark.django_db

URL = "/api/admin/suppliers/"
MANAGE = ("purchase_orders.view", "purchase_orders.manage")


def _client(user_id="usr_sup", permissions=MANAGE):
    create_staff_user(user_id, permissions=list(permissions))
    client, _ = session_client(user_id)
    return client


def _supplier(**overrides):
    payload = {
        "name": "Kervis Parts",
        "email": "orders@kervis.example",
        "phone": "555-0199",
        "contactName": "Kervis",
    }
    payload.update(overrides)
    return payload


def test_create_and_list_suppliers_by_name():
    client = _client()

    created = client.post(URL, _supplier(), format="json")
    client.post(URL, _supplier(name="Alpha Diesel", email=""), format="json")

    assert created.status_code == 201
    assert created.json()["contactName"] == "Kervis"
    names = [supplier["name"] for supplier in client.get(URL).json()]
    assert names == ["Alpha Diesel", "Kervis Parts"]


@pytest.mark.parametrize(
    ("overrides", "field"),
    [({"name": "  "}, "name"), ({"email": "not-an-email"}, "email")],
)
def test_create_rejects_invalid_input(overrides, field):
    response = _client().post(URL, _supplier(**overrides), format="json")

    assert response.status_code == 400
    assert response.json()["field"] == field
    assert Supplier.objects.count() == 0


def test_name_is_unique_ignoring_case():
    client = _client()
    client.post(URL, _supplier(), format="json")

    response = client.post(URL, _supplier(name="KERVIS parts"), format="json")

    assert response.status_code == 409
    assert response.json()["field"] == "name"
    assert Supplier.objects.count() == 1


def test_edit_and_delete_a_supplier():
    client = _client()
    supplier = client.post(URL, _supplier(), format="json").json()

    edited = client.put(f"{URL}{supplier['id']}/", _supplier(phone="555-0000"), format="json")
    deleted = client.delete(f"{URL}{supplier['id']}/")

    assert edited.status_code == 200
    assert edited.json()["phone"] == "555-0000"
    assert deleted.status_code == 200
    assert not Supplier.objects.exists()


def test_view_permission_reads_but_cannot_create():
    client = _client(permissions=("purchase_orders.view",))

    assert client.get(URL).status_code == 200
    assert client.post(URL, _supplier(), format="json").status_code == 403


def test_migration_copies_suppliers_already_used_in_purchase_orders():
    now = timezone.now()
    PurchaseOrder.objects.create(
        id="POID1",
        number="PO1",
        supplier_name="Diesel Supply Co",
        created_at=now - timedelta(days=1),
    )
    PurchaseOrder.objects.create(
        id="POID2",
        number="PO2",
        supplier_name="diesel supply co",
        supplier_phone="2",
        created_at=now,
    )
    migration = importlib.import_module("apps.purchasing.migrations.0002_supplier")

    migration.copy_used_suppliers(django_apps, None)

    # Un proveedor por nombre (sin distinguir mayúsculas), con los datos de su orden más reciente.
    assert list(Supplier.objects.values_list("name", "phone")) == [("diesel supply co", "2")]
