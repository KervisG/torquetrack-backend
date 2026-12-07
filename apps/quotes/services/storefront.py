"""Cotizaciones del storefront: solicitud, enlace público y checkout."""
from __future__ import annotations

import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from apps.cart.models import CartStage, CartStatus
from apps.catalog.services.pricing import (
    STOREFRONT_QUANTITY_ERROR,
    InvalidQuantity,
    UnpricedProducts,
    build_totals,
    price_lines,
    serialize_totals,
)
from apps.checkout.models import Order, OrderPaymentStatus, OrderStatus
from apps.checkout.services import (
    CHARGED_PAYMENT_STATUSES,
    PAYMENT_START_FAILED,
    cancel_unpaid_order,
    next_order_number,
    start_payment,
)
from apps.common.emails import branded_email_html
from apps.common.errors import error_payload
from apps.common.ids import random_id
from apps.common.numbers import money
from apps.customers.services import customer_for_user, resolve_guest_customer
from apps.integrations.email import resend
from apps.integrations.exceptions import ProviderError
from apps.quotes.models import Quote, QuoteStatus
from apps.quotes.services.lifecycle import is_expired, next_quote_number, quote_expires_at
from apps.quotes.services.rendering import _quote_line, serialize_quote

logger = logging.getLogger(__name__)


_PUBLIC_LINE_KEYS = ("title", "partNumber", "quantity", "unitPrice", "coreCharge", "lineTotal")

ACCEPTANCE_REQUIRED = "Confirm the vehicle and parts on this quote before checkout"


def acceptance_statement(quote: Quote) -> str:
    """El texto exacto que el cliente acepta antes de pagar. Se guarda tal cual
    con la aceptación: si luego reclama que la pieza no era la suya, queda
    constancia de qué vehículo y qué cotización confirmó."""
    data = quote.data or {}
    vehicle = data.get("vehicle") or {}
    name = " ".join(
        str(vehicle.get(key) or "").strip() for key in ("year", "make", "model", "engine")
    ).strip()
    vin = str(vehicle.get("vin") or "").strip().upper()
    described = ", ".join(part for part in (name, f"VIN {vin}" if vin else "") if part)
    target = f"my vehicle ({described})" if described else "my vehicle"
    return (
        f"I confirm that the vehicle information on quote {quote.number} is correct and "
        f"that I reviewed every part listed. I understand these parts were selected for "
        f"{target}, and I authorize this purchase. Returns are subject to the "
        f"TorqueTrack return policy."
    )


def serialize_public_quote(quote: Quote) -> dict:
    """Sin token, memo interno, vendedor ni email, porque el enlace se reenvía."""
    serialized = serialize_quote(quote)
    customer = serialized.get("customer") or {}
    lines = [_quote_line(item) for item in serialized.get("items") or []]
    return {
        "number": quote.number,
        "status": quote.status,
        "createdAt": quote.created_at,
        "expiresAt": quote.expires_at,
        "customer": {
            "name": str(customer.get("name") or ""),
            "company": str(customer.get("company") or ""),
        },
        "vehicle": serialized.get("vehicle") or {},
        "items": [{key: line.get(key) for key in _PUBLIC_LINE_KEYS} for line in lines],
        "totals": serialized.get("totals") or {},
        "payable": is_quote_payable(quote),
        "acceptanceStatement": acceptance_statement(quote),
    }


def create_quote_from_request(payload: dict, user=None, cart_id=None) -> dict:
    """Con un `Customer` vinculado a la sesión, la cotización es de ese perfil:
    el email es el de la cuenta, el nombre y el teléfono del body solo
    completan el snapshot y el perfil no se reescribe.

    `cart_id` es el carrito de la cuenta o, sin ella, el de la sesión; el
    `cartId` del body se ignora.
    """
    customer_in = payload.get("customer")
    if not isinstance(customer_in, dict):
        customer_in = {}
    profile = customer_for_user(user)
    profile_data = (profile.data or {}) if profile is not None else {}
    name = str(customer_in.get("name") or profile_data.get("name") or "").strip()
    email = str(customer_in.get("email") or "").strip()
    phone = str(customer_in.get("phone") or profile_data.get("phone") or "").strip()
    if profile is not None:
        email = profile.email or user.email
    if not name:
        return error_payload("Name or company is required", "name", status=400)

    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return {"error": "Cart is empty", "status": 400}

    # El precio es siempre el del catálogo, con la misma regla de cantidad
    # que el checkout: el cliente no fija precios en una solicitud.
    try:
        priced = price_lines(raw_items)
    except InvalidQuantity:
        return {"error": STOREFRONT_QUANTITY_ERROR, "status": 400}
    except UnpricedProducts as exc:
        detail = ", ".join(
            line.product.get("partNumber") or line.product.get("title") or str(line.product_id)
            for line in exc.lines
        )
        return {
            "error": f"These items have no valid price and cannot be quoted online: {detail}",
            "status": 409,
        }
    items = [
        {
            "productId": line.product.get("id"),
            "title": line.product.get("title"),
            "partNumber": line.product.get("partNumber") or line.product.get("oemPart") or "",
            "quantity": line.quantity,
            "unitPrice": money(line.unit_price),
            "coreCharge": money(line.core_charge),
        }
        for line in priced.lines
    ]

    if not items:
        return {"error": "No valid products", "status": 400}

    customer_id = None
    if profile is not None:
        customer_id = profile.pk
    elif email:
        customer_id = resolve_guest_customer({"name": name, "email": email, "phone": phone})

    quote_id = random_id("QID")
    number = next_quote_number()
    # Envío e impuesto los fija el staff al preparar la cotización.
    totals = serialize_totals(build_totals(priced.subtotal, priced.core))
    memo = "Storefront quote request"
    if cart_id:
        memo += f" • Cart {cart_id}"

    data = {
        "customer": {"name": name, "email": email, "phone": phone},
        "vehicle": payload.get("vehicle") or {},
        "items": items,
        "totals": totals,
        "memo": memo,
        "source": "STOREFRONT_REQUEST",
    }

    now = timezone.now()
    Quote.objects.create(
        id=quote_id,
        number=number,
        customer_id=customer_id,
        status=QuoteStatus.BUILDING,
        data=data,
        created_at=now,
        expires_at=quote_expires_at(now),
        updated_at=now,
    )

    if cart_id:
        customer_summary = {"name": name, "email": email, "phone": phone}
        _link_cart_to_quote(cart_id, quote_id, number, customer_summary)

    sales_email = settings.SALES_EMAIL
    staff_result = {"sent": False}
    if sales_email:
        # Todo dato del cliente o de la pieza pasa por `format_html`: el
        # formulario es público y el correo se abre en la bandeja de ventas.
        items_html = format_html_join(
            mark_safe("<br>"),
            "{} × {} ({})",
            ((i["quantity"], i["title"], i["partNumber"]) for i in items),
        )
        staff_result = resend.send_email(
            to=sales_email,
            subject=f"New TorqueTrack Quote Request {number}",
            html=branded_email_html(
                format_html(
                    "<h2>New Quote Request {}</h2>"
                    "<p><b>{}</b><br>{}<br>{}</p>"
                    "<p>{}</p>"
                    "<p>Total before tax/shipping: ${}</p>",
                    number,
                    name,
                    email or "No email",
                    phone or "No phone",
                    items_html,
                    f"{totals['total']:.2f}",
                )
            ),
        )

    customer_result = {"sent": False}
    if email:
        customer_result = resend.send_email(
            to=email,
            subject=f"TorqueTrack received your quote request {number}",
            html=branded_email_html(
                format_html(
                    "<h2>We received your quote request</h2>"
                    "<p>Thank you {}. Your reference is <b>{}</b>. A "
                    "TorqueTrack representative will contact you to confirm "
                    "fitment, pricing, shipping and tax.</p>",
                    name,
                    number,
                )
            ),
        )

    return {
        "ok": True,
        "quoteId": quote_id,
        "quoteNumber": number,
        "email": {"staff": staff_result["sent"], "customer": customer_result["sent"]},
    }


def _link_cart_to_quote(cart_id, quote_id, quote_number, customer):
    from apps.cart.models import Cart

    cart = Cart.objects.filter(pk=cart_id).first()
    if cart is None:
        return
    cart.data = {
        **(cart.data or {}),
        "stage": CartStage.BUILDING_QUOTE,
        "status": CartStatus.BUILDING_QUOTE,
        "quoteId": quote_id,
        "quoteNumber": quote_number,
        "customer": customer,
    }
    cart.updated_at = timezone.now()
    cart.save(update_fields=["data", "updated_at"])


# Sin `total` ni `surcharge`: el cliente puede cambiar crédito/débito en el
# puente de pago, y eso solo mueve el 3% del pedido, no lo vuelve viejo.
_TOTAL_KEYS = ("subtotal", "core", "shipping", "tax")


def _matches_quote(order: Order, quote_data: dict) -> bool:
    """El pedido cobra lo cotizado: mismas líneas y mismas partes del total.
    Si el staff editó la cotización, el pedido quedó viejo."""
    order_data = order.data or {}
    order_totals = order_data.get("totals") or {}
    quote_totals = quote_data.get("totals") or {}
    return order_data.get("items") == quote_data.get("items") and all(
        money(order_totals.get(key)) == money(quote_totals.get(key)) for key in _TOTAL_KEYS
    )


# `CONVERTED` sigue siendo pagable: el checkout la convierte antes de abrir
# el pago, así que un reintento (pasarela caída, pago abandonado) reusa el
# pedido. Un pedido ya pagado se rechaza aparte.
PAYABLE_QUOTE_STATUSES = frozenset(
    {QuoteStatus.ACTIVE, QuoteStatus.CONTACTED, QuoteStatus.CONVERTED}
)


def _checkout_refusal(quote: Quote) -> dict | None:
    """El vencimiento responde 410, igual que las vistas públicas por token."""
    if is_expired(quote) or quote.status == QuoteStatus.EXPIRED:
        return {"error": "This quote has expired", "status": 410}
    if quote.status == QuoteStatus.BUILDING:
        return {
            "error": "This quote is still being prepared. Contact TorqueTrack to finalize it.",
            "status": 409,
        }
    if quote.status not in PAYABLE_QUOTE_STATUSES:
        return {
            "error": "This quote is closed. Contact TorqueTrack for a new quote.",
            "status": 409,
        }
    return None


def is_quote_payable(quote: Quote) -> bool:
    """La página pública muestra el botón de pago con esta misma regla, así el
    SPA no la repite."""
    if _checkout_refusal(quote) is not None:
        return False
    return not Order.objects.filter(
        details__quoteNumber=quote.number, payment_status__in=CHARGED_PAYMENT_STATUSES
    ).exists()


def checkout_from_quote(quote: Quote, *, accepted: bool = False, ip: str = "") -> dict:
    """El token sigue vivo después de pagar, así que una cotización con un
    pedido PAID se rechaza con 409 en vez de abrir otro cobro. Se reusa el
    pedido sin pagar que coincide con la cotización; uno viejo (la cotización
    cambió) se cancela junto con sus sesiones pendientes. Un pedido que el
    staff editó en el panel (`editedAt`) se cobra tal como quedó y nunca se
    cancela por no coincidir. La cotización y sus
    pedidos se bloquean para que dos clics no creen dos pedidos.

    Sin la casilla de conformidad no se abre el cobro. Cada pago guarda en la
    cotización y en el pedido qué aceptó el cliente, cuándo y desde qué IP.
    """
    refusal = _checkout_refusal(quote)
    if refusal is not None:
        return refusal
    if not accepted:
        return error_payload(ACCEPTANCE_REQUIRED, "acceptTerms", status=400)

    with transaction.atomic():
        quote = Quote.objects.select_for_update().get(pk=quote.pk)
        # Se vuelve a mirar con la fila bloqueada: el staff pudo cerrarla
        # entre la lectura del token y este punto.
        refusal = _checkout_refusal(quote)
        if refusal is not None:
            return refusal
        orders = list(
            Order.objects.select_for_update()
            .filter(details__quoteNumber=quote.number)
            .order_by("-created_at")
        )
        # Un pedido reembolsado sigue cobrado: la cotización no se vuelve a pagar.
        if any(order.payment_status in CHARGED_PAYMENT_STATUSES for order in orders):
            return {"error": "This quote has already been paid", "status": 409}

        data = quote.data or {}
        acceptance = {
            "acceptedAt": timezone.now().isoformat(),
            "ip": ip,
            "vin": str((data.get("vehicle") or {}).get("vin") or "").strip().upper(),
            "total": (data.get("totals") or {}).get("total"),
            "statement": acceptance_statement(quote),
        }
        live = [
            candidate
            for candidate in orders
            if candidate.payment_status == OrderPaymentStatus.UNPAID
            and candidate.status != OrderStatus.CANCELLED
        ]
        # Un pedido que el staff editó en el panel manda sobre la cotización:
        # se cobra tal como quedó y no se cancela por no coincidir con ella.
        order = next((c for c in live if (c.data or {}).get("editedAt")), None)
        for candidate in live:
            if candidate is order:
                continue
            if order is None and _matches_quote(candidate, data):
                order = candidate
            else:
                cancel_unpaid_order(candidate, "QUOTE_CHANGED")
        if order is not None and (order.data or {}).get("editedAt"):
            acceptance["total"] = ((order.data or {}).get("totals") or {}).get("total")
            acceptance["orderEdited"] = True
            order.status = OrderStatus.PENDING_PAYMENT

        if order is None:
            serialized = serialize_quote(quote)
            order = Order.objects.create(
                id=random_id("OID"),
                number=next_order_number(),
                customer_id=quote.customer_id,
                status=OrderStatus.PENDING_PAYMENT,
                payment_status=OrderPaymentStatus.UNPAID,
                data={
                    **data,
                    "customer": serialized.get("customer") or data.get("customer") or {},
                    "quoteNumber": quote.number,
                    "salesRep": data.get("createdBy") or "Online Quote",
                    "customerAcceptance": acceptance,
                },
            )
        else:
            order.data = {**(order.data or {}), "customerAcceptance": acceptance}
            order.save(update_fields=["data", "status"])
        quote.status = QuoteStatus.CONVERTED
        quote.data = {**data, "orderNumber": order.number, "customerAcceptance": acceptance}
        quote.updated_at = timezone.now()
        quote.save(update_fields=["status", "data", "updated_at"])

    try:
        _, session = start_payment(order, data={"source": "PUBLIC_QUOTE"})
    except ProviderError as exc:
        # El pedido queda sin pagar y coincide con la cotización: el próximo
        # intento lo reusa.
        logger.warning("Checkout payment for quote %s failed: %s", quote.number, exc)
        return {"error": PAYMENT_START_FAILED, "status": 502}

    return {"ok": True, "url": session["url"], "orderNumber": order.number}
