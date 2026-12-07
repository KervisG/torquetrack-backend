"""Tipo de tarjeta que elige el staff en `POST /api/admin/quotes/`.

`cardType: "CREDIT"` suma el 3% (`totals.surcharge`) sobre todo lo cotizado;
el correo/PDF muestra la fila del recargo y el tipo de tarjeta, y el pedido
convertido lo conserva. La dirección queda fuera de Florida para que no haya
impuesto: TaxJar se parchea para que lance excepción. Un test por regla.
"""
import pytest

from apps.checkout.models import Order
from apps.quotes.models import Quote
from apps.quotes.services.rendering import render_quote_html, serialize_quote
from tests.factories import create_staff_user, session_client

TAXJAR = "apps.integrations.tax.taxjar.calculate_tax"
GA_ADDRESS = {"address1": "1 Peach St", "city": "Atlanta", "state": "GA", "zip": "30301"}


@pytest.fixture(autouse=True)
def _forbid_taxjar(monkeypatch):
    def _boom(**kwargs):
        raise AssertionError("TaxJar must not be called")

    monkeypatch.setattr(TAXJAR, _boom)


def _staff():
    create_staff_user(
        "usr_fee",
        permissions=["quotes.create", "quotes.edit", "quotes.view", "quotes.convert"],
    )
    client, _ = session_client("usr_fee")
    return client


def _save(client, **extra):
    return client.post(
        "/api/admin/quotes/",
        {
            "customer": {"name": "Fleet Co", "email": ""},
            "items": [{"title": "Injector", "unitPrice": 90.0, "quantity": 1, "coreCharge": 5}],
            "shipping": 5,
            "shippingAddress": GA_ADDRESS,
            **extra,
        },
        format="json",
    )


@pytest.mark.django_db
def test_a_credit_card_quote_adds_three_percent_and_shows_it_in_the_email():
    response = _save(_staff(), cardType="CREDIT")

    assert response.status_code == 200
    totals = response.json()["quote"]["totals"]
    assert totals == {
        "subtotal": 90.0,
        "core": 5.0,
        "shipping": 5.0,
        "tax": 0.0,
        "surcharge": 3.0,
        "total": 103.0,
    }
    quote = Quote.objects.get(pk=response.json()["quote"]["id"])
    assert quote.data["cardType"] == "CREDIT"
    html = render_quote_html(serialize_quote(quote), for_email=True)
    assert "Credit card fee (3%)" in html
    assert "$3.00" in html
    assert "Credit card</td>" in html
    assert "Credit cards include a 3% processing fee." in html


@pytest.mark.django_db
def test_a_debit_card_quote_has_no_fee():
    response = _save(_staff(), cardType="DEBIT")

    assert response.status_code == 200
    totals = response.json()["quote"]["totals"]
    assert "surcharge" not in totals
    assert totals["total"] == 100.0


@pytest.mark.django_db
def test_an_unknown_card_type_is_rejected():
    response = _save(_staff(), cardType="AMEX")

    assert response.status_code == 400
    assert response.json() == {"error": "Card type must be CREDIT or DEBIT", "field": "card_type"}
    assert not Quote.objects.exists()


@pytest.mark.django_db
def test_the_converted_order_keeps_the_card_type_and_fee():
    client = _staff()
    quote_id = _save(client, cardType="CREDIT").json()["quote"]["id"]

    response = client.post(f"/api/admin/quotes/{quote_id}/convert/")

    assert response.status_code == 200
    order = Order.objects.get(pk=response.json()["order"]["id"])
    assert order.data["cardType"] == "CREDIT"
    assert order.data["totals"]["surcharge"] == 3.0
    assert order.data["totals"]["total"] == 103.0
