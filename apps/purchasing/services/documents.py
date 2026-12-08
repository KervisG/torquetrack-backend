"""PDF de la orden de compra, su envío al proveedor y el aviso al cliente
cuando el proveedor despacha directo a él. Todo sale por Resend."""
from __future__ import annotations

import logging

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import format_html

from apps.audit.services import record_activity
from apps.auth.utils.background import run_in_background
from apps.checkout.models.order import Carrier
from apps.checkout.services.fulfillment import TRACKING_NUMBER_PATTERN
from apps.checkout.services.receipts import pdf_attachment
from apps.common.emails import branded_email_html
from apps.common.errors import error_payload
from apps.integrations.email import resend
from apps.purchasing.models import PurchaseOrder, PurchaseOrderStatus, ShipToType
from apps.purchasing.services.admin import NOT_FOUND, get_purchase_order, serialize_purchase_order

logger = logging.getLogger(__name__)

NOT_SENDABLE = "Only draft or sent purchase orders can be sent"
SUPPLIER_EMAIL_REQUIRED = "Add the supplier email before sending"
PDF_FAILED = "The purchase order PDF could not be generated"
EMAIL_FAILED = "The email to the supplier could not be sent"
INVALID_CARRIER = f"Carrier must be one of {', '.join(Carrier.values)}"
INVALID_TRACKING = "Enter a valid tracking number"
TRACKING_NOT_ALLOWED = "Tracking can be added once the purchase order is sent"
TRACKABLE_STATUSES = (PurchaseOrderStatus.SENT, PurchaseOrderStatus.RECEIVED)


def _company_contact() -> dict:
    site = str(settings.APP_URL or "").split("://", 1)[-1].rstrip("/")
    return {
        "company_email": settings.SALES_EMAIL,
        "company_address": settings.COMPANY_ADDRESS,
        "company_site": site,
    }


def render_purchase_order_html(po: PurchaseOrder) -> str:
    return render_to_string(
        "purchasing/purchase_order.html",
        {
            "po": po,
            "ship_to": po.ship_to or {},
            "items": list(po.items.all()),
            "issued_at": po.sent_at or timezone.now(),
            **_company_contact(),
        },
    )


def render_purchase_order_pdf(po: PurchaseOrder) -> bytes | None:
    """`None` si WeasyPrint falla; quien llama decide qué hacer sin el PDF."""
    try:
        from weasyprint import HTML

        return HTML(string=render_purchase_order_html(po)).write_pdf()
    except Exception:
        logger.exception("PDF for purchase order %s could not be rendered", po.number)
        return None


def _supplier_email_html(po: PurchaseOrder) -> str:
    return branded_email_html(
        format_html(
            "<h2>Purchase Order {}</h2>"
            "<p>Hello {},</p>"
            "<p>Please find attached TorqueTrack purchase order <b>{}</b>. "
            "Reply with pricing, availability and tracking once it ships.</p>",
            po.number,
            po.supplier_name,
            po.number,
        )
    )


def send_purchase_order(po_id: str, actor_email: str) -> dict:
    """Se puede reenviar mientras esté SENT. El correo sale dentro del request
    porque el panel necesita saber si llegó a Resend."""
    po = get_purchase_order(po_id)
    if po is None:
        return {"error": NOT_FOUND, "status": 404}
    if po.status not in (PurchaseOrderStatus.DRAFT, PurchaseOrderStatus.SENT):
        return {"error": NOT_SENDABLE, "status": 409}
    if not po.supplier_email:
        return error_payload(SUPPLIER_EMAIL_REQUIRED, "supplierEmail", status=400)

    pdf = render_purchase_order_pdf(po)
    if pdf is None:
        return {"error": PDF_FAILED, "status": 502}
    result = resend.send_email(
        to=po.supplier_email,
        subject=f"TorqueTrack Purchase Order {po.number}",
        html=_supplier_email_html(po),
        attachments=[pdf_attachment(f"TorqueTrack-{po.number}.pdf", pdf)],
        reply_to=settings.SALES_EMAIL or None,
    )
    if not result.get("sent"):
        logger.warning("Purchase order %s email not sent: %s", po.number, result.get("reason"))
        return {"error": EMAIL_FAILED, "status": 502}

    now = timezone.now()
    po.status = PurchaseOrderStatus.SENT
    po.sent_at = now
    po.updated_at = now
    po.save(update_fields=["status", "sent_at", "updated_at"])
    record_activity(
        actor=actor_email,
        action="PURCHASE_ORDER_SENT",
        entity_type="PURCHASE_ORDER",
        entity_id=po.pk,
        data={"number": po.number},
    )
    return serialize_purchase_order(get_purchase_order(po.pk))


def _address_line(address: dict) -> str:
    state_zip = " ".join(part for part in (address.get("state"), address.get("zip")) if part)
    parts = (address.get("address1"), address.get("address2"), address.get("city"), state_zip)
    return ", ".join(part for part in parts if part)


def _customer_shipped_html(po: PurchaseOrder) -> str:
    ship_to = po.ship_to or {}
    name = ship_to.get("name")
    url = po.tracking_url
    return branded_email_html(
        format_html(
            "<h2>Your parts have shipped</h2>"
            "{}"
            "<p>Your parts have been shipped to: <b>{}</b></p>"
            "{}"
            "<p>Carrier: {}<br>Tracking number: {}</p>"
            "{}",
            format_html("<p>Hi {},</p>", name) if name else "",
            _address_line(ship_to),
            format_html("<p>Order {}</p>", po.order.number) if po.order_id else "",
            Carrier(po.carrier).label,
            po.tracking_number,
            format_html('<p><a href="{}">Track your package</a></p>', url) if url else "",
        )
    )


def _deliver_customer_email(number: str, email: str, subject: str, html: str) -> None:
    result = resend.send_email(to=email, subject=subject, html=html)
    if not result.get("sent"):
        logger.warning("Shipment email for PO %s not sent: %s", number, result.get("reason"))


def update_purchase_order_tracking(po_id: str, payload, actor_email: str) -> dict:
    """Si la orden va directo al cliente y tiene su email, el cliente recibe el
    aviso con la guía; volver a guardar la misma guía no lo repite."""
    payload = payload if isinstance(payload, dict) else {}
    carrier = payload.get("carrier")
    if carrier not in Carrier.values:
        return error_payload(INVALID_CARRIER, "carrier", status=400)
    raw_tracking = payload.get("trackingNumber")
    tracking = raw_tracking.strip() if isinstance(raw_tracking, str) else ""
    if not TRACKING_NUMBER_PATTERN.fullmatch(tracking):
        return error_payload(INVALID_TRACKING, "trackingNumber", status=400)

    with transaction.atomic():
        po = PurchaseOrder.objects.select_for_update().filter(pk=po_id).first()
        if po is None:
            return {"error": NOT_FOUND, "status": 404}
        if po.status not in TRACKABLE_STATUSES:
            return {"error": TRACKING_NOT_ALLOWED, "status": 409}
        changed = (po.carrier, po.tracking_number) != (carrier, tracking)
        if changed:
            po.carrier = carrier
            po.tracking_number = tracking
            po.updated_at = timezone.now()
            po.save(update_fields=["carrier", "tracking_number", "updated_at"])

    po = get_purchase_order(po_id)
    customer_email = (po.ship_to or {}).get("email")
    notify = changed and po.ship_to_type == ShipToType.CUSTOMER and bool(customer_email)
    if changed:
        record_activity(
            actor=actor_email,
            action="PURCHASE_ORDER_TRACKING_SET",
            entity_type="PURCHASE_ORDER",
            entity_id=po.pk,
            data={"number": po.number, "carrier": carrier, "trackingNumber": tracking},
        )
    if notify:
        run_in_background(
            _deliver_customer_email,
            po.number,
            customer_email,
            "Your TorqueTrack parts have shipped",
            _customer_shipped_html(po),
        )
    return {**serialize_purchase_order(po), "customerNotified": notify}
