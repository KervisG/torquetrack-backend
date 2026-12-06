"""Recibo para el cliente: correo con el PDF adjunto cuando se confirma un
cobro o un reembolso (panel o Merchant Interface), una sola vez por transición.

Se parchean el adaptador de Authorize.net, `run_in_background` (corre en
línea) y el render del PDF (WeasyPrint no está en todas las máquinas; el test
que lo usa de verdad se salta sin él). Un test por regla.
"""
import base64
import hashlib
import hmac
import json
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.checkout.models import Order, Payment, Refund
from apps.checkout.services.receipts import render_receipt_html, render_receipt_pdf
from apps.quotes.tests.pdf_support import requires_weasyprint
from tests.factories import create_staff_user, session_client
from tests.fakes import install_resend

ADAPTER = "apps.integrations.payments.authorize_net"
RECEIPTS = "apps.checkout.services.receipts"
WEBHOOK_SECRET = "anet_signature_fake"
FAKE_PDF = b"%PDF-fake"
BUYER = {
    "name": "Ana Perez",
    "email": "buyer@example.com",
    "phone": "786-000-0000",
    "address1": "1 Main St",
    "city": "Orlando",
    "state": "FL",
    "zip": "32837",
}
ORDER_DATA = {
    "customer": BUYER,
    "items": [
        {"title": "Intake Valve", "partNumber": "2W2621", "quantity": 2, "price": 21.25},
    ],
    "totals": {"subtotal": 42.5, "core": 0, "shipping": 0, "tax": 2.55, "total": 45.05},
}


@pytest.fixture(autouse=True)
def sent(monkeypatch, settings, db):
    settings.AUTHORIZE_NET_ACCOUNT_ID = "anet_login_fake"
    settings.AUTHORIZE_NET_API_SECRET = "anet_key_fake"
    settings.AUTHORIZE_NET_WEBHOOK_SECRET = WEBHOOK_SECRET
    settings.RESEND_API_KEY = "re_test_fake"
    settings.FROM_EMAIL = "TorqueTrack <no-reply@example.com>"
    settings.REPLY_TO_EMAIL = ""
    monkeypatch.setattr(f"{RECEIPTS}.run_in_background", lambda f, *a, **k: f(*a, **k))
    monkeypatch.setattr(f"{RECEIPTS}.render_receipt_pdf", lambda html: FAKE_PDF)
    return install_resend(monkeypatch).sent


def _order(payment_status="UNPAID", payment="PENDING", provider_id=None):
    order = Order.objects.create(
        id="ord_rc",
        number="O30001",
        status="PENDING_PAYMENT" if payment == "PENDING" else "OPEN",
        payment_status=payment_status,
        data=ORDER_DATA,
    )
    payment = Payment.objects.create(
        id="PAYORD_RC",
        order=order,
        provider="authorize_net",
        provider_id=provider_id,
        status=payment,
        amount=Decimal("45.05"),
        paid_at=timezone.now() if payment == "PAID" else None,
        data={"transactionId": provider_id, "brand": "Visa", "last4": "1111"}
        if provider_id
        else {},
    )
    return order, payment


def _paid_order():
    return _order(payment_status="PAID", payment="PAID", provider_id="60001")


def _webhook(event_type, trans_id="60001"):
    body = json.dumps(
        {"eventType": event_type, "payload": {"entityName": "transaction", "id": trans_id}}
    ).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha512).hexdigest().upper()
    return APIClient().post(
        "/api/webhooks/authorize-net/",
        body,
        content_type="application/json",
        HTTP_X_ANET_SIGNATURE=f"sha512={signature}",
    )


def _transaction(monkeypatch, **overrides):
    details = {
        "id": "60001",
        "type": "authCaptureTransaction",
        "status": "capturedPendingSettlement",
        "responseCode": 1,
        "amount": Decimal("45.05"),
        "invoiceNumber": "PAYORD_RC",
        "cardType": "Visa",
        "last4": "1111",
        "email": "buyer@example.com",
        **overrides,
    }
    monkeypatch.setattr(f"{ADAPTER}.get_transaction", lambda trans_id: details)


def _panel_refund(monkeypatch, approved=True, body=None):
    monkeypatch.setattr(
        f"{ADAPTER}.get_transaction",
        lambda trans_id: {"id": trans_id, "status": "settledSuccessfully", "last4": "1111"},
    )
    monkeypatch.setattr(
        f"{ADAPTER}.refund_transaction",
        lambda **kwargs: {"id": "70001", "approved": approved},
    )
    create_staff_user("usr_rc", permissions=["payments.refund"])
    client, _ = session_client("usr_rc")
    return client.post("/api/admin/orders/ord_rc/refunds/", body or {}, format="json")


def test_a_confirmed_payment_emails_the_customer_one_receipt_with_the_pdf(
    monkeypatch, sent, django_capture_on_commit_callbacks
):
    _order()
    _transaction(monkeypatch)

    with django_capture_on_commit_callbacks(execute=True):
        _webhook("net.authorize.payment.authcapture.created")
        _webhook("net.authorize.payment.authcapture.created")

    (email,) = sent
    assert email["to"] == ["buyer@example.com"]
    assert email["subject"] == "Payment receipt for TorqueTrack Order O30001"
    assert "$45.05" in email["html"] and "Visa ending in 1111" in email["html"]
    (attachment,) = email["attachments"]
    assert attachment["filename"] == "TorqueTrack-O30001-payment-receipt.pdf"
    assert base64.b64decode(attachment["content"]) == FAKE_PDF


def test_an_approved_panel_refund_emails_a_refund_receipt(
    monkeypatch, sent, django_capture_on_commit_callbacks
):
    _paid_order()

    with django_capture_on_commit_callbacks(execute=True):
        response = _panel_refund(monkeypatch, body={"amount": 20})

    assert response.status_code == 201
    (email,) = sent
    assert email["subject"] == "Refund receipt for TorqueTrack Order O30001"
    assert "We refunded $20.00 for Order O30001" in email["html"]
    assert email["attachments"][0]["filename"] == "TorqueTrack-O30001-refund-receipt.pdf"


def test_a_declined_refund_sends_no_receipt(
    monkeypatch, sent, django_capture_on_commit_callbacks
):
    _paid_order()

    with django_capture_on_commit_callbacks(execute=True):
        response = _panel_refund(monkeypatch, approved=False)

    assert response.status_code == 502
    assert sent == []


def test_a_merchant_interface_void_emails_one_receipt(
    monkeypatch, sent, django_capture_on_commit_callbacks
):
    _paid_order()
    monkeypatch.setattr(
        f"{ADAPTER}.get_transaction", lambda trans_id: {"id": "60001", "status": "voided"}
    )

    with django_capture_on_commit_callbacks(execute=True):
        _webhook("net.authorize.payment.void.created")
        _webhook("net.authorize.payment.void.created")

    (email,) = sent
    assert "We canceled the charge of $45.05 for Order O30001" in email["html"]


def test_the_receipt_lists_the_customer_items_totals_and_refund():
    order, payment = _paid_order()
    refund = Refund.objects.create(
        id="RFD1",
        payment=payment,
        amount=Decimal("45.05"),
        status="SUCCEEDED",
        provider_refund_id="VOID-60001",
        created_by="authorize_net",
    )

    html = render_receipt_html(order, payment, refund)

    for text in (
        "REFUND RECEIPT",
        "O30001",
        "Ana Perez",
        "1 Main St, Orlando, FL 32837",
        "Intake Valve",
        "2W2621",
        "$42.50",
        "$2.55",
        "$45.05",
        "Voided",
        "Visa ending in 1111",
        "Refunded to date",
    ):
        assert text in html


@requires_weasyprint
def test_the_receipt_renders_as_a_pdf():
    order, payment = _paid_order()

    assert render_receipt_pdf(render_receipt_html(order, payment)).startswith(b"%PDF")
