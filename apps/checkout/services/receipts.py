"""Recibos para el cliente: un correo con el PDF adjunto cada vez que la
pasarela confirma un cobro o un reembolso (también una anulación).

Los llamadores lo encolan con `transaction.on_commit`, así un rollback no
manda un recibo de algo que no quedó guardado, y cada uno lo dispara solo en
la transición a PAID o a SUCCEEDED: un reenvío del webhook no repite el
correo. Sin Resend configurado no se arma nada. El correo y el PDF salen en
un hilo aparte: ni el panel ni el webhook esperan a WeasyPrint ni a Resend.
"""

from __future__ import annotations

import base64
import logging
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Sum
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import format_html

from apps.auth.utils.background import run_in_background
from apps.catalog.services.pricing import PricingError, price_lines
from apps.checkout.models import Order, Payment, Refund, RefundStatus
from apps.common.emails import branded_email_html
from apps.common.numbers import money
from apps.integrations.email import resend

logger = logging.getLogger(__name__)

# La tienda está en Florida: el recibo muestra la hora del este.
STORE_TIMEZONE = ZoneInfo("America/New_York")
# Mismo prefijo que `refunds.void_refund_id`; no se importa porque `refunds`
# importa este módulo.
VOID_PREFIX = "VOID-"
_ADDRESS_KEYS = ("address1", "city", "state", "zip")


def notify_payment_receipt(order: Order, payment: Payment) -> None:
    _schedule(order, payment, None)


def notify_refund_receipt(order: Order, payment: Payment, refund: Refund) -> None:
    _schedule(order, payment, refund)


def _schedule(order: Order, payment: Payment, refund: Refund | None) -> None:
    if not resend.is_configured():
        return
    customer = _customer(order)
    if not customer.get("email"):
        logger.info("Order %s has no customer email for a receipt", order.number)
        return
    run_in_background(_deliver, order, payment, refund, customer)


def _customer(order: Order) -> dict:
    """El snapshot del pedido; un pedido de cotización guarda la dirección
    aparte, en `shippingAddress`. El email cae al del perfil vinculado."""
    data = order.data or {}
    customer = {**(data.get("customer") or {})}
    address = data.get("shippingAddress") or {}
    if not customer.get("address1"):
        customer.update({key: address.get(key) for key in _ADDRESS_KEYS if address.get(key)})
    if not customer.get("email") and order.customer is not None:
        customer["email"] = order.customer.email
    customer["email"] = str(customer.get("email") or "").strip()
    return customer


def _lines(items: list[dict]) -> list[dict]:
    """Con la misma regla que el `Payment` (`price_lines`), así el detalle
    suma lo cobrado. Una línea que ya no valida se muestra sin total."""
    lines = []
    for item in items:
        try:
            (line,) = price_lines([item], allow_custom_price=True, max_quantity=None).lines
        except PricingError:
            lines.append({**item, "lineTotal": None})
            continue
        lines.append(
            {
                **item,
                "quantity": line.quantity,
                "unitPrice": money(line.unit_price),
                "coreCharge": money(line.core_charge),
                "lineTotal": money(line.line_total + line.core_total),
            }
        )
    return lines


def _is_void(refund: Refund) -> bool:
    return str(refund.provider_refund_id or "").startswith(VOID_PREFIX)


def _card(payment: Payment) -> str:
    data = payment.data or {}
    last4 = data.get("last4")
    if not last4:
        return ""
    return f"{data.get('brand') or 'Card'} ending in {last4}"


def _refunded_total(payment: Payment) -> Decimal:
    total = Refund.objects.filter(payment=payment, status=RefundStatus.SUCCEEDED).aggregate(
        total=Sum("amount")
    )["total"]
    return money(total or 0)


def _document_context(order: Order, payment: Payment, **document) -> dict:
    """Lo común del recibo y del resumen del pedido: cliente, líneas, totales,
    tarjeta y datos de la tienda. `document` trae título, tipo, estado,
    monto, fecha, transacción e invoice."""
    data = order.data or {}
    return {
        **document,
        "amount": money(document["amount"]),
        "issued_at": timezone.localtime(document["issued_at"] or timezone.now(), STORE_TIMEZONE),
        "transaction_id": document.get("transaction_id") or "",
        "card": document.get("card", _card(payment)),
        "refunded_total": document.get("refunded_total"),
        "order_number": order.number,
        "customer": _customer(order),
        "items": _lines(data.get("items") or []),
        "totals": data.get("totals") or {},
        "company_email": settings.SALES_EMAIL,
        "company_address": settings.COMPANY_ADDRESS,
        "company_site": str(settings.APP_URL or "").split("://", 1)[-1].rstrip("/"),
    }


def receipt_context(order: Order, payment: Payment, refund: Refund | None) -> dict:
    if refund is None:
        return _document_context(
            order,
            payment,
            title="Payment receipt",
            kind_label="Payment",
            status_label="Approved",
            amount=payment.amount,
            issued_at=payment.paid_at,
            transaction_id=payment.provider_id,
            invoice=payment.pk,
        )
    void = _is_void(refund)
    return _document_context(
        order,
        payment,
        title="Refund receipt",
        kind_label="Void" if void else "Refund",
        status_label="Voided" if void else "Refunded",
        amount=refund.amount,
        issued_at=refund.updated_at,
        # Un void no tiene transacción propia: se muestra la del cobro anulado.
        transaction_id=payment.provider_id if void else refund.provider_refund_id,
        invoice=refund.pk,
        refunded_total=_refunded_total(payment),
    )


def order_summary_pdf(order: Order, payment: Payment) -> bytes | None:
    """PDF del pedido tal como está, para el correo del link de pago: el
    cliente ve lo que va a pagar. `None` si no se pudo generar; el correo
    sale igual sin el adjunto."""
    context = _document_context(
        order,
        payment,
        title="Order summary",
        kind_label="Order",
        status_label="Awaiting payment",
        amount=payment.amount,
        issued_at=None,
        invoice=payment.pk,
        card="",
    )
    try:
        return render_receipt_pdf(render_to_string("checkout/receipt.html", context))
    except Exception:
        logger.exception("Order summary PDF for order %s could not be rendered", order.number)
        return None


def pdf_attachment(filename: str, pdf: bytes) -> dict:
    return {
        "filename": filename,
        "content": base64.b64encode(pdf).decode("ascii"),
        "contentType": "application/pdf",
    }


def render_receipt_html(order: Order, payment: Payment, refund: Refund | None = None) -> str:
    return render_to_string("checkout/receipt.html", receipt_context(order, payment, refund))


def render_receipt_pdf(html: str) -> bytes:
    from weasyprint import HTML

    return HTML(string=html).write_pdf()


def _message(context: dict, refund: Refund | None) -> str:
    amount = f"${context['amount']:,.2f}"
    card = context["card"]
    if refund is None:
        return format_html(
            "We received your payment of {} for Order {}{}.",
            amount,
            context["order_number"],
            format_html(" with your {}", card) if card else "",
        )
    if _is_void(refund):
        return format_html(
            "We canceled the charge of {} for Order {}. The pending charge should drop off "
            "your statement within a few business days.",
            amount,
            context["order_number"],
        )
    return format_html(
        "We refunded {} for Order {}{}. Depending on your bank, it can take 3 to 10 "
        "business days to show up.",
        amount,
        context["order_number"],
        format_html(" to your {}", card) if card else "",
    )


def _deliver(order: Order, payment: Payment, refund: Refund | None, customer: dict) -> None:
    context = receipt_context(order, payment, refund)
    html = render_to_string("checkout/receipt.html", context)
    attachments = None
    try:
        pdf = render_receipt_pdf(html)
    except Exception:
        # Sin PDF el correo igual sale: el cliente recibe el monto y el pedido.
        logger.exception("Receipt PDF for order %s could not be rendered", order.number)
    else:
        kind = "refund" if refund is not None else "payment"
        attachments = [pdf_attachment(f"TorqueTrack-{order.number}-{kind}-receipt.pdf", pdf)]

    name = str(customer.get("name") or "").strip()
    greeting = format_html("<p>Hi {},</p>", name) if name else ""
    note = "Your receipt is attached." if attachments else ""
    body = format_html(
        "<h2>{}</h2>{}<p>{}</p><p>{} Reply to this email if you have any questions.</p>",
        context["title"],
        greeting,
        _message(context, refund),
        note,
    )
    result = resend.send_email(
        to=customer["email"],
        subject=f"{context['title']} for TorqueTrack Order {order.number}",
        html=branded_email_html(body),
        attachments=attachments,
        reply_to=settings.REPLY_TO_EMAIL or None,
    )
    if not result.get("sent"):
        # Sin el email del cliente en el log: basta el número del pedido.
        logger.warning(
            "Receipt email for order %s not sent: %s", order.number, result.get("reason")
        )
