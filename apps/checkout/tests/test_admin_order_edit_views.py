"""`PUT /api/admin/orders/<id>/contents/`: edición de un pedido sin cobrar.

Reemplaza cliente, vehículo, líneas y `shippingAddress`; el envío y el
descuento guardados se conservan y el impuesto se recalcula con la regla de
las cotizaciones. Un pedido cobrado, despachado o cerrado responde 409 sin
tocar nada. Editar cancela los pagos PENDING y devuelve `PENDING_PAYMENT` a
`OPEN`: un link viejo cobraría el total anterior.

Mocking: TaxJar en el adaptador (`apps.integrations.tax.taxjar.calculate_tax`);
los caminos que no deben calcular impuesto lo parchean para que lance excepción.
"""
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.checkout.models import Order, Payment
from tests.factories import activity_count, create_staff_user, session_client

TAXJAR = "apps.integrations.tax.taxjar.calculate_tax"
FL_ADDRESS = {"address1": "100 Main St", "city": "Tampa", "state": "FL", "zip": "33701"}
NOT_EDITABLE = {"error": "Only unpaid orders that have not shipped can be edited"}


@pytest.fixture
def taxjar_seven(monkeypatch, settings):
    settings.TAXJAR_API_KEY = "tj_test_fake"
    calls = []

    def _fake(**kwargs):
        calls.append(kwargs)
        return {"amount_to_collect": 7.0, "rate": 0.07}

    monkeypatch.setattr(TAXJAR, _fake)
    return calls


@pytest.fixture
def forbid_taxjar(monkeypatch):
    def _boom(**kwargs):
        raise AssertionError("TaxJar must not be called")

    monkeypatch.setattr(TAXJAR, _boom)


def _staff(user_id, *permissions):
    create_staff_user(user_id, permissions=list(permissions))
    client, _ = session_client(user_id)
    return client


def _insert_order(order_id="ord_edit", **fields):
    data = {
        "customer": {"name": "Old Name", "email": "old@example.com", "id": "CUS_KEEP"},
        "vehicle": {"vin": "OLDVIN", "details": {"engine": "C15"}},
        "items": [{"title": "Old part", "partNumber": "OLD-1", "quantity": 1, "unitPrice": 50}],
        "shipping": {"method": "NEXT_DAY_AIR", "rate": 25},
        "quoteNumber": "Q10005",
        "taxSource": "manual",
        "taxOverride": {"amount": 1, "reason": "old"},
        "totals": {"subtotal": 50, "core": 0, "shipping": 25, "tax": 1, "total": 76},
    }
    return Order.objects.create(
        id=order_id,
        number="O30001",
        status=fields.pop("status", "OPEN"),
        payment_status=fields.pop("payment_status", "UNPAID"),
        data=data,
        created_at=timezone.now(),
        updated_at=timezone.now(),
        **fields,
    )


def _body(**overrides):
    return {
        "customer": {
            "name": "Cesar Garcia",
            "company": "",
            "email": "cesar@example.com",
            "phone": "786-431-9564",
            "address1": "100 Main St",
            "city": "Tampa",
            "state": "FL",
            "zip": "33701",
        },
        "vehicle": {"year": "2010", "make": "CAT", "model": "D7G", "engine": "", "vin": "92v09477"},
        "items": [
            {"title": "Intake Valve", "partNumber": "2W2621", "quantity": 2, "unitPrice": 30},
            {
                "title": "Guide",
                "partNumber": "2P1262",
                "quantity": 4,
                "unitPrice": 10,
                "coreCharge": 5,
            },
        ],
        "shippingAddress": FL_ADDRESS,
        **overrides,
    }


def _put(client, body, order_id="ord_edit"):
    return client.put(
        f"/api/admin/orders/{order_id}/contents/", body, content_type="application/json"
    )


@pytest.mark.django_db
def test_edit_replaces_contents_and_recalculates_totals(taxjar_seven):
    _insert_order()
    client = _staff("usr_edit", "orders.status")

    response = _put(client, _body())

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "status": "OPEN",
        "totals": {"subtotal": 100.0, "core": 20.0, "shipping": 25.0, "tax": 7.0, "total": 152.0},
    }
    order = Order.objects.get(pk="ord_edit")
    assert [(item.title, item.quantity, item.unit_price) for item in order.items.all()] == [
        ("Intake Valve", 2, Decimal("30.00")),
        ("Guide", 4, Decimal("10.00")),
    ]
    assert order.total == Decimal("152.00")
    data = order.data
    assert data["customer"]["name"] == "Cesar Garcia"
    assert data["customer"]["id"] == "CUS_KEEP"
    assert data["vehicle"]["vin"] == "92V09477"
    assert data["vehicle"]["details"] == {"engine": "C15"}
    assert data["shippingAddress"] == FL_ADDRESS
    assert data["shipping"] == {"method": "NEXT_DAY_AIR", "rate": 25}
    assert data["quoteNumber"] == "Q10005"
    # La marca hace que el checkout de la cotización cobre este pedido editado
    # en vez de cancelarlo por no coincidir con la cotización.
    assert data["editedBy"]
    assert data["editedAt"]
    # Sin `taxOverride` el guardado recalcula y descarta el override anterior.
    assert data["taxSource"] == "calculated"
    assert "taxOverride" not in data
    assert activity_count(action="ORDER_EDITED", entity_id="ord_edit") == 1
    assert len(taxjar_seven) == 1


@pytest.mark.django_db
def test_edit_with_a_credit_card_adds_three_percent(taxjar_seven):
    _insert_order()
    client = _staff("usr_edit", "orders.status")

    response = _put(client, _body(cardType="CREDIT"))

    assert response.status_code == 200
    assert response.json()["totals"] == {
        "subtotal": 100.0,
        "core": 20.0,
        "shipping": 25.0,
        "tax": 7.0,
        "surcharge": 4.56,
        "total": 156.56,
    }
    assert Order.objects.get(pk="ord_edit").data["cardType"] == "CREDIT"


@pytest.mark.django_db
def test_edit_without_card_type_keeps_the_saved_one(taxjar_seven):
    order = _insert_order()
    order.data = {**order.data, "cardType": "CREDIT"}
    order.save(update_fields=["data"])
    client = _staff("usr_edit", "orders.status")

    response = _put(client, _body())

    assert response.status_code == 200
    assert response.json()["totals"]["surcharge"] == 4.56
    assert Order.objects.get(pk="ord_edit").data["cardType"] == "CREDIT"


@pytest.mark.django_db
def test_edit_cancels_pending_payments_and_reopens_order(taxjar_seven):
    order = _insert_order(status="PENDING_PAYMENT")
    Payment.objects.create(
        id="PAY_OLD",
        order=order,
        provider="authorize_net",
        status="PENDING",
        amount=76,
        created_at=timezone.now(),
        updated_at=timezone.now(),
    )
    client = _staff("usr_edit_pending", "orders.status")

    response = _put(client, _body())

    assert response.status_code == 200
    assert response.json()["status"] == "OPEN"
    assert Order.objects.get(pk="ord_edit").status == "OPEN"
    payment = Payment.objects.get(pk="PAY_OLD")
    assert payment.status == "CANCELLED"
    assert payment.data["cancelReason"] == "ORDER_EDITED"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fields",
    [
        {"payment_status": "PAID"},
        {"status": "CANCELLED"},
        {"status": "PROCESSING"},
        {"fulfillment_status": "PREPARING"},
    ],
)
def test_edit_rejects_orders_that_are_paid_closed_or_in_progress(fields, forbid_taxjar):
    _insert_order(**fields)
    client = _staff("usr_edit_locked", "orders.status")

    response = _put(client, _body())

    assert response.status_code == 409
    assert response.json() == NOT_EDITABLE
    order = Order.objects.get(pk="ord_edit")
    assert [item.title for item in order.items.all()] == ["Old part"]
    assert order.data["customer"]["name"] == "Old Name"
    assert activity_count(action="ORDER_EDITED", entity_id="ord_edit") == 0


@pytest.mark.django_db
def test_edit_requires_orders_status_permission(forbid_taxjar):
    _insert_order()
    client = _staff("usr_edit_view_only", "orders.view")

    response = _put(client, _body())

    assert response.status_code == 403
    assert Order.objects.get(pk="ord_edit").data["customer"]["name"] == "Old Name"


@pytest.mark.django_db
def test_edit_returns_404_for_unknown_order(forbid_taxjar):
    client = _staff("usr_edit_missing", "orders.status")

    response = _put(client, _body(), order_id="nope")

    assert response.status_code == 404
    assert response.json() == {"error": "Order not found"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"items": []}, {"error": "Add at least one item", "field": "items"}),
        (
            {"customer": {"name": "  "}},
            {"error": "Customer name is required", "field": "customer_name"},
        ),
        (
            {"customer": {"name": "Ana", "email": "not-an-email"}},
            {"error": "Enter a valid email address", "field": "customer_email"},
        ),
        (
            {"items": [{"title": "X", "quantity": 0, "unitPrice": 1}]},
            {"error": "Item quantity must be a whole number of at least 1", "field": "quantity"},
        ),
        (
            {"shippingAddress": {"address1": "", "city": "", "state": "", "zip": ""}},
            {
                "error": "Shipping state and ZIP are required to calculate tax",
                "field": "shipping_state",
            },
        ),
    ],
)
def test_edit_validates_the_body(overrides, expected, forbid_taxjar):
    _insert_order()
    client = _staff("usr_edit_invalid", "orders.status")

    response = _put(client, _body(**overrides))

    assert response.status_code == 400
    assert response.json() == expected
    assert Order.objects.get(pk="ord_edit").data["customer"]["name"] == "Old Name"


@pytest.mark.django_db
def test_tax_override_needs_tax_exemptions_review(forbid_taxjar):
    _insert_order()
    client = _staff("usr_edit_no_override", "orders.status")

    response = _put(client, _body(taxOverride={"amount": 0, "reason": "Resale"}))

    assert response.status_code == 403
    assert response.json() == {"error": "Overriding tax requires tax_exemptions.review"}


@pytest.mark.django_db
def test_tax_override_with_permission_is_saved_and_audited(forbid_taxjar):
    _insert_order()
    client = _staff("usr_edit_override", "orders.status", "tax_exemptions.review")

    response = _put(client, _body(taxOverride={"amount": 3, "reason": "Agreed with customer"}))

    assert response.status_code == 200
    assert response.json()["totals"]["tax"] == 3.0
    data = Order.objects.get(pk="ord_edit").data
    assert data["taxSource"] == "manual"
    assert data["taxOverride"]["reason"] == "Agreed with customer"
    assert activity_count(action="ORDER_TAX_OVERRIDDEN", entity_id="ord_edit") == 1


# --- Processing: solo precios y números de parte --------------------------------


def _put_prices(client, items, order_id="ord_edit"):
    return client.put(
        f"/api/admin/orders/{order_id}/prices/", {"items": items}, content_type="application/json"
    )


@pytest.mark.django_db
def test_processing_order_changes_prices_keeping_the_tax_and_recomputing_the_card_fee(
    forbid_taxjar,
):
    order = _insert_order(status="PROCESSING")
    order.data = {**order.data, "cardType": "CREDIT"}
    order.save(update_fields=["data"])
    Payment.objects.create(
        id="PAY_OLD", order=order, provider="authorize_net", status="PENDING", amount=76
    )
    client = _staff("usr_edit", "orders.status")

    response = _put_prices(client, [{"partNumber": "NEW-1", "unitPrice": 80}])

    assert response.status_code == 200
    # 80 + 25 de envío + 1 de impuesto fijo = 106; 3% de crédito = 3.18.
    assert response.json() == {
        "ok": True,
        "totals": {
            "subtotal": 80.0,
            "core": 0.0,
            "shipping": 25.0,
            "tax": 1.0,
            "surcharge": 3.18,
            "total": 109.18,
        },
    }
    data = Order.objects.get(pk="ord_edit").data
    (item,) = data["items"]
    assert (item["title"], item["partNumber"], item["quantity"], item["unitPrice"]) == (
        "Old part",
        "NEW-1",
        1,
        80.0,
    )
    assert data["customer"]["name"] == "Old Name"
    assert Payment.objects.get(pk="PAY_OLD").status == "CANCELLED"
    assert activity_count(action="ORDER_PRICES_EDITED", entity_id="ord_edit") == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fields",
    [{"status": "OPEN"}, {"status": "PROCESSING", "payment_status": "PAID"}],
)
def test_prices_only_change_on_unpaid_processing_orders(fields, forbid_taxjar):
    _insert_order(**fields)
    client = _staff("usr_edit", "orders.status")

    response = _put_prices(client, [{"partNumber": "NEW-1", "unitPrice": 80}])

    assert response.status_code == 409
    assert response.json() == {
        "error": "Only unpaid processing orders that have not shipped can change prices"
    }
    assert Order.objects.get(pk="ord_edit").data["items"][0]["unitPrice"] == 50


@pytest.mark.django_db
def test_prices_need_one_entry_per_existing_line(forbid_taxjar):
    _insert_order(status="PROCESSING")
    client = _staff("usr_edit", "orders.status")

    response = _put_prices(client, [{"unitPrice": 80}, {"unitPrice": 10}])

    assert response.status_code == 400
    assert response.json()["error"] == "Send a part number and price for each line of the order"
