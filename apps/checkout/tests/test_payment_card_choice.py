"""Crédito o débito en el puente de pago: `GET/POST /api/payments/<id>/pay/`.

Antes de pedir el token de Accept Hosted el cliente elige la tarjeta: crédito
suma el 3% (se avisa con el total de cada opción) y débito exige confirmar.
Se parchea `create_hosted_payment_token` del adaptador; el CSRF se prueba con
`enforce_csrf_checks`, igual que lo haría un navegador. Un test por regla.
"""
import re
from decimal import Decimal

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.checkout.models import Order, Payment

ADAPTER = "apps.integrations.payments.authorize_net"
ITEMS = [
    {"title": "Injector", "partNumber": "INJ-1", "quantity": 1, "unitPrice": 90, "coreCharge": 5}
]
DEBIT_TOTALS = {"subtotal": 90.0, "core": 5.0, "shipping": 0.0, "tax": 5.0, "total": 100.0}
CREDIT_TOTALS = {**DEBIT_TOTALS, "surcharge": 3.0, "total": 103.0}


@pytest.fixture(autouse=True)
def _gateway(settings, db):
    settings.AUTHORIZE_NET_ACCOUNT_ID = "anet_login_fake"
    settings.AUTHORIZE_NET_API_SECRET = "anet_key_fake"
    settings.RESEND_API_KEY = ""
    cache.clear()
    yield
    cache.clear()


def _pending(card_type=None):
    """Pago recién abierto (sin elegir); `card_type` es lo que dejó el staff."""
    totals = CREDIT_TOTALS if card_type == "CREDIT" else DEBIT_TOTALS
    order = Order.objects.create(
        id="ord_card",
        number="N-card",
        status="PENDING_PAYMENT",
        payment_status="UNPAID",
        data={"items": ITEMS, "totals": totals, "cardType": card_type},
    )
    return Payment.objects.create(
        id="PAYCARD",
        order=order,
        provider="authorize_net",
        status="PENDING",
        amount=Decimal(str(totals["total"])),
    )


def _no_token(monkeypatch):
    def _boom(**kwargs):
        raise AssertionError("No token before the card type is chosen")

    monkeypatch.setattr(f"{ADAPTER}.create_hosted_payment_token", _boom)


def _browser_post(payment, **fields):
    """GET y POST como un navegador: cookie y token CSRF del formulario."""
    client = APIClient(enforce_csrf_checks=True)
    page = client.get(f"/api/payments/{payment.pk}/pay/").content.decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
    response = client.post(
        f"/api/payments/{payment.pk}/pay/", {"csrfmiddlewaretoken": token, **fields}
    )
    return client, response


def test_the_bridge_asks_credit_or_debit_showing_the_fee_before_any_token(monkeypatch):
    payment = _pending()
    _no_token(monkeypatch)

    response = APIClient().get(f"/api/payments/{payment.pk}/pay/")

    assert response.status_code == 200
    html = response.content.decode()
    assert "How will you pay?" in html
    assert "Credit cards include a 3% processing fee." in html
    assert "<strong>Credit card</strong> &middot; $103.00" in html
    assert "<strong>Debit card</strong> &middot; $100.00" in html
    assert "I confirm this is a debit card" in html


def test_the_staff_choice_comes_preselected(monkeypatch):
    payment = _pending("CREDIT")
    _no_token(monkeypatch)

    html = APIClient().get(f"/api/payments/{payment.pk}/pay/").content.decode()

    assert 'value="CREDIT" required checked' in html
    assert 'value="DEBIT" required>' in html


def test_choosing_credit_charges_three_percent_and_details_it_to_the_gateway(monkeypatch):
    payment = _pending()
    captured = {}

    def _token(**kwargs):
        captured.update(kwargs)
        return {"token": "tok_card", "formUrl": "https://test.authorize.net/payment/payment"}

    monkeypatch.setattr(f"{ADAPTER}.create_hosted_payment_token", _token)

    client, response = _browser_post(payment, cardType="CREDIT")

    assert response.status_code == 303
    order = Order.objects.get(pk="ord_card")
    assert order.data["cardType"] == "CREDIT"
    assert order.data["totals"] == CREDIT_TOTALS
    payment.refresh_from_db()
    assert payment.amount == Decimal("103.00")
    assert payment.data["cardConfirmed"] is True

    form = client.get(f"/api/payments/{payment.pk}/pay/")

    assert 'name="token" value="tok_card"' in form.content.decode()
    assert captured["amount"] == Decimal("103.00")
    fee = [line for line in captured["line_items"] if line["id"] == "CARD-FEE"]
    assert fee == [
        {
            "id": "CARD-FEE",
            "name": "Credit card fee (3%)",
            "quantity": 1,
            "unitPrice": Decimal("3.00"),
        }
    ]


def test_debit_needs_the_confirmation_and_drops_a_staff_credit_fee(monkeypatch):
    payment = _pending("CREDIT")
    _no_token(monkeypatch)

    _, refused = _browser_post(payment, cardType="DEBIT")

    assert refused.status_code == 400
    assert "Please confirm that you are paying with a debit card." in refused.content.decode()
    payment.refresh_from_db()
    assert payment.amount == Decimal("103.00")
    assert not payment.data.get("cardConfirmed")

    _, accepted = _browser_post(payment, cardType="DEBIT", debitConfirmed="1")

    assert accepted.status_code == 303
    payment.refresh_from_db()
    assert payment.amount == Decimal("100.00")
    assert payment.data["debitConfirmed"] is True
    assert Order.objects.get(pk="ord_card").data["totals"] == DEBIT_TOTALS


def test_the_card_choice_requires_the_csrf_token(monkeypatch):
    payment = _pending()
    _no_token(monkeypatch)

    response = APIClient(enforce_csrf_checks=True).post(
        f"/api/payments/{payment.pk}/pay/", {"cardType": "CREDIT"}
    )

    assert response.status_code == 403
    payment.refresh_from_db()
    assert payment.amount == Decimal("100.00")
    assert not payment.data.get("cardConfirmed")
