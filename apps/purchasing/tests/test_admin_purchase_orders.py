"""`/api/admin/purchase-orders/` (permisos `purchase_orders.view` y
`purchase_orders.manage`).

Mocking: el correo sale por `resend.send_email` falseado con `tests/fakes.py`;
el PDF se reemplaza por bytes fijos (WeasyPrint no está en todas las máquinas)
y `run_in_background` corre en línea.
"""
import pytest
from django.utils import timezone

from apps.checkout.models import Order
from apps.purchasing.models import PurchaseOrder, PurchaseOrderStatus
from tests.factories import activity_count, create_staff_user, session_client
from tests.fakes import forbid_resend, install_resend

pytestmark = pytest.mark.django_db

URL = "/api/admin/purchase-orders/"
PDF = "apps.purchasing.services.documents.render_purchase_order_pdf"
BACKGROUND = "apps.purchasing.services.documents.run_in_background"
MANAGE = ("purchase_orders.view", "purchase_orders.manage")

ADDRESS = {
    "name": "Main warehouse",
    "address1": "1 Dock St",
    "city": "Sarasota",
    "state": "FL",
    "zip": "34236",
}
CUSTOMER_ADDRESS = {
    "name": "Ana Buyer",
    "address1": "9 Ranch Rd",
    "city": "Austin",
    "state": "TX",
    "zip": "78701",
    "email": "ana@example.com",
}


@pytest.fixture(autouse=True)
def _inline_background(monkeypatch):
    monkeypatch.setattr(BACKGROUND, lambda func, *args, **kwargs: func(*args, **kwargs))


def _client(user_id="usr_po", permissions=MANAGE):
    create_staff_user(user_id, permissions=list(permissions))
    client, _ = session_client(user_id)
    return client


def _payload(**overrides):
    payload = {
        "supplierName": "Diesel Supply Co",
        "supplierEmail": "orders@dieselsupply.example",
        "supplierPhone": "555-0100",
        "shipToType": "WAREHOUSE",
        "shipTo": ADDRESS,
        "items": [{"partNumber": "INJ-6.7", "title": "Injector", "quantity": 6}],
    }
    payload.update(overrides)
    return payload


def _create(client, **overrides):
    response = client.post(URL, _payload(**overrides), format="json")
    assert response.status_code == 201, response.json()
    return response.json()


def _set_status(po_id, status):
    PurchaseOrder.objects.filter(pk=po_id).update(status=status)


def test_create_numbers_the_po_and_stores_parts_without_prices():
    client = _client()
    now = timezone.now()
    order = Order.objects.create(
        id="ord_po", number="O40001", data={}, created_at=now, updated_at=now
    )

    first = _create(client, orderId=order.pk)
    second = _create(client)

    assert first["number"].startswith("PO")
    assert int(second["number"][2:]) == int(first["number"][2:]) + 1
    assert first["status"] == "DRAFT"
    assert first["orderNumber"] == "O40001"
    assert first["items"] == [{"partNumber": "INJ-6.7", "title": "Injector", "quantity": 6}]
    assert "unitPrice" not in first["items"][0]
    assert activity_count(action="PURCHASE_ORDER_CREATED") == 2


def test_view_permission_reads_but_cannot_create():
    client = _client(permissions=("purchase_orders.view",))

    assert client.get(URL).status_code == 200
    assert client.post(URL, _payload(), format="json").status_code == 403
    assert PurchaseOrder.objects.count() == 0


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"supplierName": " "}, "supplier_name"),
        ({"supplierEmail": "not-an-email"}, "supplier_email"),
        ({"shipToType": "MOON"}, "ship_to_type"),
        ({"shipTo": {"address1": "1 Dock St"}}, "ship_to"),
        ({"items": []}, "items"),
        ({"items": [{"title": "Injector", "quantity": 0}]}, "items"),
        ({"orderId": "ord_missing"}, "order_id"),
    ],
)
def test_create_rejects_invalid_input(overrides, field):
    response = _client().post(URL, _payload(**overrides), format="json")

    assert response.status_code == 400
    assert response.json()["field"] == field
    assert PurchaseOrder.objects.count() == 0


def test_list_searches_by_part_number_and_filters_by_status():
    client = _client()
    turbo = _create(client, items=[{"partNumber": "TURBO-1", "title": "Turbo", "quantity": 1}])
    _create(client)
    _set_status(turbo["id"], PurchaseOrderStatus.SENT)

    found = client.get(URL, {"q": "turbo-1"}).json()
    sent = client.get(URL, {"status": "SENT"}).json()

    assert [po["id"] for po in found] == [turbo["id"]]
    assert [po["id"] for po in sent] == [turbo["id"]]


def test_edit_replaces_fields_while_open_and_is_refused_once_received():
    client = _client()
    po = _create(client)

    edited = client.put(
        f"{URL}{po['id']}/",
        _payload(supplierName="New Supplier", items=[{"title": "Lift pump", "quantity": 2}]),
        format="json",
    )
    _set_status(po["id"], PurchaseOrderStatus.RECEIVED)
    refused = client.put(f"{URL}{po['id']}/", _payload(supplierName="Late"), format="json")

    assert edited.status_code == 200
    assert edited.json()["supplierName"] == "New Supplier"
    assert edited.json()["items"] == [{"partNumber": "", "title": "Lift pump", "quantity": 2}]
    assert refused.status_code == 409
    assert PurchaseOrder.objects.get(pk=po["id"]).supplier_name == "New Supplier"


def test_only_drafts_can_be_deleted():
    client = _client()
    draft = _create(client)
    sent = _create(client)
    _set_status(sent["id"], PurchaseOrderStatus.SENT)

    assert client.delete(f"{URL}{draft['id']}/").status_code == 200
    assert client.delete(f"{URL}{sent['id']}/").status_code == 409
    assert list(PurchaseOrder.objects.values_list("pk", flat=True)) == [sent["id"]]


@pytest.mark.parametrize(
    ("current", "target", "status_code"),
    [
        ("DRAFT", "CANCELLED", 200),
        ("DRAFT", "RECEIVED", 409),
        ("DRAFT", "SENT", 409),
        ("SENT", "RECEIVED", 200),
        ("SENT", "CANCELLED", 200),
        ("RECEIVED", "CANCELLED", 409),
    ],
)
def test_status_transitions(current, target, status_code):
    client = _client()
    po = _create(client)
    _set_status(po["id"], current)

    response = client.post(f"{URL}{po['id']}/status/", {"status": target}, format="json")

    assert response.status_code == status_code
    expected = target if status_code == 200 else current
    assert PurchaseOrder.objects.get(pk=po["id"]).status == expected


def test_send_emails_the_pdf_to_the_supplier_and_marks_it_sent(monkeypatch):
    client = _client()
    sent = install_resend(monkeypatch).sent
    monkeypatch.setattr(PDF, lambda po: b"%PDF-po")
    po = _create(client)

    response = client.post(f"{URL}{po['id']}/send/")

    assert response.status_code == 200
    assert response.json()["status"] == "SENT"
    assert response.json()["sentAt"]
    [email] = sent
    assert email["to"] == ["orders@dieselsupply.example"]
    assert po["number"] in email["subject"]
    assert email["attachments"][0]["filename"] == f"TorqueTrack-{po['number']}.pdf"
    assert email["attachments"][0]["contentType"] == "application/pdf"
    assert activity_count(action="PURCHASE_ORDER_SENT") == 1


def test_send_without_supplier_email_is_refused(monkeypatch):
    client = _client()
    forbid_resend(monkeypatch)
    po = _create(client, supplierEmail="")

    response = client.post(f"{URL}{po['id']}/send/")

    assert response.status_code == 400
    assert response.json()["field"] == "supplier_email"
    assert PurchaseOrder.objects.get(pk=po["id"]).status == "DRAFT"


def test_tracking_to_the_customer_emails_them_once(monkeypatch):
    client = _client()
    sent = install_resend(monkeypatch).sent
    po = _create(client, shipToType="CUSTOMER", shipTo=CUSTOMER_ADDRESS)
    _set_status(po["id"], PurchaseOrderStatus.SENT)
    tracking = {"carrier": "GOFO", "trackingNumber": "GF123456789"}

    first = client.put(f"{URL}{po['id']}/tracking/", tracking, format="json")
    again = client.put(f"{URL}{po['id']}/tracking/", tracking, format="json")

    assert first.status_code == 200
    assert first.json()["customerNotified"] is True
    assert first.json()["trackingUrl"] == "https://t.17track.net/en#nums=GF123456789"
    assert again.json()["customerNotified"] is False
    [email] = sent
    assert email["to"] == ["ana@example.com"]
    assert "Your parts have been shipped to: <b>9 Ranch Rd, Austin, TX 78701</b>" in email["html"]
    assert "GF123456789" in email["html"]


def test_tracking_to_the_warehouse_does_not_email(monkeypatch):
    client = _client()
    forbid_resend(monkeypatch)
    po = _create(client)
    _set_status(po["id"], PurchaseOrderStatus.SENT)

    response = client.put(
        f"{URL}{po['id']}/tracking/",
        {"carrier": "DHL", "trackingNumber": "1234567890"},
        format="json",
    )

    assert response.status_code == 200
    assert response.json()["customerNotified"] is False
    assert response.json()["trackingUrl"].startswith("https://www.dhl.com/")


def test_tracking_needs_a_sent_po():
    client = _client()
    po = _create(client)

    response = client.put(
        f"{URL}{po['id']}/tracking/", {"carrier": "UPS", "trackingNumber": "1Z999"}, format="json"
    )

    assert response.status_code == 409
    assert PurchaseOrder.objects.get(pk=po["id"]).tracking_number is None


def test_suggestions_list_used_suppliers_once_and_the_last_warehouse():
    client = _client()
    _create(client, supplierName="Diesel Supply Co")
    _create(client, supplierName="diesel supply co")
    _create(client, supplierName="Turbo World", shipToType="CUSTOMER", shipTo=CUSTOMER_ADDRESS)

    data = client.get(f"{URL}suggestions/").json()

    names = [supplier["name"] for supplier in data["suppliers"]]
    assert names == ["Turbo World", "diesel supply co"]
    assert data["warehouseAddress"]["address1"] == "1 Dock St"
