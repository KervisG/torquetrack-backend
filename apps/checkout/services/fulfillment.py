"""Envío de los pedidos desde el panel: estado de fulfillment, las guías de
cada paquete y el correo "has shipped" al cliente.

Un pedido puede salir en varios paquetes: cada guía es un `OrderShipment` con
su transportista. El estado vive en columnas propias de `Order`, separado de
`Order.status`:
avanzarlo no cierra ni reabre el pedido, y el panel sigue cambiando `status`
por su lado (`patch_admin_order`)."""
from __future__ import annotations

import logging
import re

from django.db import transaction
from django.utils import timezone
from django.utils.html import format_html

from apps.audit.services import record_activity
from apps.auth.utils.background import run_in_background
from apps.checkout.models import (
    Carrier,
    FulfillmentStatus,
    Order,
    OrderPaymentStatus,
    OrderShipment,
)
from apps.checkout.services.payments import CHARGED_PAYMENT_STATUSES, CLOSED_ORDER_STATUSES
from apps.common.emails import branded_email_html
from apps.integrations.email import resend

logger = logging.getLogger(__name__)

# Solo hacia adelante. `UNFULFILLED -> SHIPPED` se permite porque muchos
# pedidos se despachan el mismo día sin pasar por "preparing"; `DELIVERED`
# exige haber pasado por `SHIPPED`, que es donde queda la guía.
FULFILLMENT_TRANSITIONS = {
    FulfillmentStatus.UNFULFILLED: {FulfillmentStatus.PREPARING, FulfillmentStatus.SHIPPED},
    FulfillmentStatus.PREPARING: {FulfillmentStatus.SHIPPED},
    FulfillmentStatus.SHIPPED: {FulfillmentStatus.DELIVERED},
    FulfillmentStatus.DELIVERED: set(),
}
# La guía va sin escapar dentro de la URL del transportista y del correo:
# limitarla a letras, dígitos y guiones deja fuera cualquier inyección.
TRACKING_NUMBER_PATTERN = re.compile(r"[A-Za-z0-9-]{1,64}")

INVALID_STATUS = "Invalid fulfillment status"
INVALID_CARRIER = f"Carrier must be one of {', '.join(Carrier.values)}"
TRACKING_REQUIRED = "Tracking number is required to ship an order"
INVALID_TRACKING = "Tracking number must be 1 to 64 letters, digits or hyphens"
SHIPMENT_FIELDS_NOT_ALLOWED = (
    "Carrier and tracking number can only be set when marking an order SHIPPED"
)
ORDER_NOT_FOUND = "Order not found"
NOT_PAID = "Only paid orders can be fulfilled"
CLOSED = "Closed orders cannot be fulfilled"
SAME_TRACKING = "Order already has this tracking number"
SHIPMENT_NOT_FOUND = "Tracking number not found"
REMOVE_NOT_SHIPPED = "Tracking numbers can only be removed while the order is SHIPPED"
LAST_SHIPMENT = "A shipped order needs at least one tracking number"


def _parse_payload(payload) -> tuple[dict | None, str | None]:
    """`(cambio, None)` con el estado, transportista y guía normalizados, o
    `(None, mensaje)` para un 400."""
    if not isinstance(payload, dict):
        return None, INVALID_STATUS
    status = str(payload.get("status") or "").strip().upper()
    if status not in FulfillmentStatus.values:
        return None, INVALID_STATUS

    raw_carrier = payload.get("carrier")
    raw_tracking = payload.get("trackingNumber")
    if status != FulfillmentStatus.SHIPPED:
        if raw_carrier not in (None, "") or raw_tracking not in (None, ""):
            return None, SHIPMENT_FIELDS_NOT_ALLOWED
        return {"status": FulfillmentStatus(status)}, None

    carrier = str(raw_carrier or "").strip().upper()
    if carrier not in Carrier.values:
        return None, INVALID_CARRIER
    if raw_tracking in (None, ""):
        return None, TRACKING_REQUIRED
    if not isinstance(raw_tracking, str):
        return None, INVALID_TRACKING
    tracking = raw_tracking.strip()
    if not TRACKING_NUMBER_PATTERN.fullmatch(tracking):
        return None, INVALID_TRACKING
    return {
        "status": FulfillmentStatus.SHIPPED,
        "carrier": Carrier(carrier),
        "trackingNumber": tracking,
    }, None


def _transition_error(order: Order, change: dict) -> str | None:
    current = FulfillmentStatus(order.fulfillment_status)
    target = change["status"]
    if current == target == FulfillmentStatus.SHIPPED:
        # Estando SHIPPED se suman paquetes; repetir una guía ya cargada no.
        repeated = order.shipments.filter(
            carrier=change["carrier"], tracking_number=change["trackingNumber"]
        ).exists()
        return SAME_TRACKING if repeated else None
    if current == target:
        return f"Fulfillment is already {current}"
    if target not in FULFILLMENT_TRANSITIONS[current]:
        return f"Cannot move fulfillment from {current} to {target}"
    return None


def serialize_fulfillment(order: Order) -> dict:
    """Se llama después de cambiar las guías: no usa un prefetch viejo."""
    return {"id": order.pk, "number": order.number, **order.fulfillment_summary()}


def _locked_order(order_id: str) -> tuple[Order | None, tuple[dict, int] | None]:
    """El pedido bloqueado, o el error si no existe o ya no se puede despachar.
    Se llama dentro de `transaction.atomic()`."""
    # Misma fila bloqueada que usan el webhook y el cambio de estado: un
    # reembolso o una cancelación que llegan a la vez no quedan a medias
    # frente al despacho.
    order = (
        Order.objects.select_for_update(of=("self",))
        .select_related("customer")
        .filter(pk=order_id)
        .first()
    )
    if order is None:
        return None, ({"error": ORDER_NOT_FOUND}, 404)
    if order.status in CLOSED_ORDER_STATUSES:
        return None, ({"error": CLOSED}, 409)
    # Un reembolso total deja el cobro en REFUNDED: ya no hay nada que
    # despachar, aunque cuente como "cobrado" para no volver a cobrarlo.
    if (
        order.payment_status not in CHARGED_PAYMENT_STATUSES
        or order.payment_status == OrderPaymentStatus.REFUNDED
    ):
        return None, ({"error": NOT_PAID}, 409)
    return order, None


def update_order_fulfillment(order_id: str, payload, actor_email: str) -> tuple[dict, int]:
    """Avanza el envío. `SHIPPED` suma un paquete con su guía y transportista,
    también cuando el pedido ya estaba `SHIPPED`."""
    change, error = _parse_payload(payload)
    if error:
        return {"error": error}, 400

    with transaction.atomic():
        order, failure = _locked_order(order_id)
        if failure:
            return failure
        error = _transition_error(order, change)
        if error:
            return {"error": error}, 409

        previous_status = order.fulfillment_status
        now = timezone.now()
        target = change["status"]
        order.fulfillment_status = target
        fields = ["fulfillment_status", "updated_at"]
        shipment = None
        if target == FulfillmentStatus.SHIPPED:
            shipment = OrderShipment.objects.create(
                order=order,
                carrier=change["carrier"],
                tracking_number=change["trackingNumber"],
                shipped_at=now,
            )
            # La fecha de despacho del pedido es la del primer paquete: sumar
            # otro no la mueve.
            if order.shipped_at is None:
                order.shipped_at = now
                fields.append("shipped_at")
        elif target == FulfillmentStatus.DELIVERED:
            order.delivered_at = now
            fields.append("delivered_at")
        order.updated_at = now
        order.save(update_fields=fields)

        data = {"number": order.number, "previousStatus": previous_status, "status": target}
        if shipment is not None:
            data.update(carrier=shipment.carrier, trackingNumber=shipment.tracking_number)
        record_activity(
            actor=actor_email,
            action="FULFILLMENT_UPDATED",
            entity_type="ORDER",
            entity_id=order.pk,
            data=data,
        )

    if shipment is not None:
        is_additional = previous_status == FulfillmentStatus.SHIPPED
        _send_shipped_email(order, shipment, is_additional)
    return serialize_fulfillment(order), 200


def remove_order_shipment(
    order_id: str, shipment_id: int, actor_email: str
) -> tuple[dict, int]:
    """Quita una guía mal cargada. Para corregirla se suma la buena y se quita
    la mala: un pedido `SHIPPED` nunca se queda sin guía."""
    with transaction.atomic():
        order, failure = _locked_order(order_id)
        if failure:
            return failure
        shipment = order.shipments.filter(pk=shipment_id).first()
        if shipment is None:
            return {"error": SHIPMENT_NOT_FOUND}, 404
        if order.fulfillment_status != FulfillmentStatus.SHIPPED:
            return {"error": REMOVE_NOT_SHIPPED}, 409
        if order.shipments.count() == 1:
            return {"error": LAST_SHIPMENT}, 409
        shipment.delete()
        order.updated_at = timezone.now()
        order.save(update_fields=["updated_at"])
        record_activity(
            actor=actor_email,
            action="FULFILLMENT_TRACKING_REMOVED",
            entity_type="ORDER",
            entity_id=order.pk,
            data={
                "number": order.number,
                "carrier": shipment.carrier,
                "trackingNumber": shipment.tracking_number,
            },
        )
    return serialize_fulfillment(order), 200


def _customer_email(order: Order) -> str:
    snapshot = (order.data or {}).get("customer") or {}
    email = snapshot.get("email")
    if not email and order.customer is not None:
        email = order.customer.email
    return str(email or "").strip()


def ship_to_line(order: Order) -> str:
    """Dirección de envío en una línea. Un pedido de cotización la guarda en
    `shippingAddress`; uno del checkout, en el cliente."""
    data = order.data or {}
    shipping = data.get("shippingAddress")
    source = shipping if isinstance(shipping, dict) and shipping.get("address1") else None
    source = source or data.get("customer") or {}
    keys = ("address1", "address2", "city", "state", "zip")
    text = {key: str(source.get(key) or "").strip() for key in keys}
    state_zip = " ".join(part for part in (text["state"], text["zip"]) if part)
    return ", ".join(
        part for part in (text["address1"], text["address2"], text["city"], state_zip) if part
    )


def _shipped_email_html(order: Order, shipment: OrderShipment, is_additional: bool) -> str:
    name = str(((order.data or {}).get("customer") or {}).get("name") or "").strip()
    greeting = format_html("<p>Hi {},</p>", name) if name else ""
    update_note = (
        format_html("<p>{}</p>", "Another package from this order is on its way.")
        if is_additional
        else ""
    )
    url = shipment.tracking_url
    link = format_html('<p><a href="{}">Track your package</a></p>', url) if url else ""
    ship_to = ship_to_line(order)
    destination = (
        format_html("<p>Your parts have been shipped to: <b>{}</b></p>", ship_to)
        if ship_to
        else format_html("<p>{}</p>", "Your TorqueTrack order is on its way.")
    )
    body = format_html(
        "<h2>Order {} has shipped</h2>"
        "{}"
        "{}"
        "{}"
        "<p>Carrier: {}<br>Tracking number: {}</p>"
        "{}",
        order.number,
        greeting,
        destination,
        update_note,
        Carrier(shipment.carrier).label,
        shipment.tracking_number,
        link,
    )
    return branded_email_html(body)


def _deliver_shipped_email(number: str, email: str, subject: str, html: str) -> None:
    result = resend.send_email(to=email, subject=subject, html=html)
    if not result.get("sent"):
        # Sin el email del cliente en el log: basta el número del pedido.
        logger.warning("Shipment email for order %s not sent: %s", number, result.get("reason"))


def _send_shipped_email(order: Order, shipment: OrderShipment, is_additional: bool) -> None:
    """El correo se arma aquí, ya confirmada la transacción, y sale en un hilo
    aparte: el panel no espera a Resend y el hilo no toca la base."""
    email = _customer_email(order)
    if not email:
        logger.info("Order %s shipped without a customer email", order.number)
        return
    run_in_background(
        _deliver_shipped_email,
        order.number,
        email,
        f"Your TorqueTrack order {order.number} has shipped",
        _shipped_email_html(order, shipment, is_additional),
    )
