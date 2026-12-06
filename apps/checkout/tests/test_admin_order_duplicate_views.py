"""`POST /api/admin/orders/<id>/duplicate/`: copia un pedido en uno nuevo,
con otro número, OPEN y UNPAID, para editarlo y cobrarlo. Sirve con pedidos
cancelados o reembolsados; el original no cambia y la historia del cobro no
se copia. Un test por regla.
"""
import pytest

from apps.checkout.models import Order
from tests.factories import activity_count, create_staff_user, session_client

CONTENT = {
    "customer": {"name": "Cesar Garcia", "email": "cesar@example.com"},
    "vehicle": {"vin": "92V09477"},
    "items": [{"title": "Oil Pump", "partNumber": "6I1346", "quantity": 1, "unitPrice": 202.05}],
    "shippingAddress": {"address1": "1 Main St", "city": "Orlando", "state": "FL", "zip": "32825"},
    "totals": {"subtotal": 202.05, "tax": 12.12, "total": 214.17},
}
HISTORY = {
    "payment": {"provider": "authorize_net", "transactionId": "60001"},
    "coreCase": {"status": "AWAITING CORE"},
    "internalNotes": [{"id": "n1", "body": "Paid by Zelle"}],
    "quoteNumber": "Q10005",
}


def _staff(*permissions):
    create_staff_user("usr_dup", permissions=list(permissions))
    return session_client("usr_dup")[0]


def _original():
    return Order.objects.create(
        id="ord_dup",
        number="O10003",
        status="CANCELLED",
        payment_status="REFUNDED",
        data={**CONTENT, **HISTORY},
    )


@pytest.mark.django_db
def test_duplicate_creates_a_new_unpaid_order_with_the_same_contents():
    original = _original()

    response = _staff("orders.status").post("/api/admin/orders/ord_dup/duplicate/")

    assert response.status_code == 201
    copy = Order.objects.get(pk=response.data["order"]["id"])
    assert response.data["order"]["number"] == copy.number != "O10003"
    assert (copy.status, copy.payment_status, copy.fulfillment_status) == (
        "OPEN",
        "UNPAID",
        "UNFULFILLED",
    )
    # El modelo normaliza las líneas al guardar (agrega `coreCharge`).
    assert {key: copy.data.get(key) for key in CONTENT if key != "items"} == {
        key: value for key, value in CONTENT.items() if key != "items"
    }
    (line,) = copy.data["items"]
    assert line.items() >= CONTENT["items"][0].items()
    assert not set(HISTORY) & set(copy.data)
    assert copy.data["duplicatedFrom"] == "O10003"
    assert activity_count(action="ORDER_DUPLICATED", entity_id=copy.pk) == 1
    original.refresh_from_db()
    assert (original.status, original.payment_status) == ("CANCELLED", "REFUNDED")
    assert set(original.data) == set(CONTENT) | set(HISTORY)


@pytest.mark.django_db
def test_duplicate_requires_orders_status_permission():
    _original()

    response = _staff("orders.view").post("/api/admin/orders/ord_dup/duplicate/")

    assert response.status_code == 403
    assert Order.objects.count() == 1


@pytest.mark.django_db
def test_duplicate_of_an_unknown_order_is_404():
    response = _staff("orders.status").post("/api/admin/orders/nope/duplicate/")

    assert response.status_code == 404
    assert response.data == {"error": "Order not found"}
