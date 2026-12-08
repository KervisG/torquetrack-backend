"""Edición de un pedido del panel que aún no se cobró: cliente, vehículo,
líneas y dirección de envío, con totales e impuesto recalculados. También la
copia de un pedido en uno nuevo sin cobrar, que después se edita igual."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_activity
from apps.catalog.services.pricing import (
    CARD_TYPES,
    InvalidPrice,
    InvalidQuantity,
    build_totals,
    card_type_or_none,
    price_lines,
    serialize_totals,
)
from apps.checkout.models import FulfillmentStatus, Order, OrderPaymentStatus, OrderStatus
from apps.checkout.services.payments import cancel_pending_payments
from apps.checkout.services.storefront import next_order_number
from apps.common.errors import error_payload
from apps.common.ids import random_id
from apps.common.numbers import ZERO, money
from apps.tax.services import (
    QUOTE_TAX_KEYS,
    QuoteTaxError,
    override_changed,
    parse_shipping_address,
    resolve_quote_tax,
)

# Lo que cuenta la historia del pedido original: el cobro, los casos de core y
# devolución, las notas internas, la última edición y la cotización de origen.
# La copia empieza sin nada de eso.
NOT_COPIED_KEYS = (
    "payment",
    "coreCase",
    "returnCase",
    "fraudWarning",
    "internalNotes",
    "editedAt",
    "editedBy",
    "adminGenerated",
    "source",
    "quoteNumber",
    "orderNumber",
    "salesRep",
)

# Un pedido cobrado o despachado no se reescribe: el monto ya se cobró o la
# mercadería ya salió. Se corrige cancelando o reembolsando.
EDITABLE_ORDER_STATUSES = (OrderStatus.OPEN, OrderStatus.PENDING_PAYMENT)
ORDER_NOT_EDITABLE = "Only unpaid orders that have not shipped can be edited"
ORDER_CHANGED = "This order changed while you were editing it. Reload and try again."
INVALID_BODY = "Order changes must be a JSON object"
INVALID_CUSTOMER = "Customer must be an object with text fields"
INVALID_VEHICLE = "Vehicle must be an object with text fields"
CUSTOMER_NAME_REQUIRED = "Customer name is required"
INVALID_EMAIL = "Enter a valid email address"
INVALID_CARD_TYPE = "Card type must be CREDIT or DEBIT"
FIELD_TOO_LONG = "Text fields must be 200 characters or fewer"
ITEMS_REQUIRED = "Add at least one item"
INVALID_QUANTITY = "Item quantity must be a whole number of at least 1"
INVALID_PRICE = "Item prices must be amounts of 0 or more"
# En Processing el pedido ya está armado: solo cambian precio y número de parte.
PRICE_EDITABLE_ORDER_STATUSES = (OrderStatus.PROCESSING,)
ORDER_PRICES_NOT_EDITABLE = "Only unpaid processing orders that have not shipped can change prices"
PRICE_LINES_MISMATCH = "Send a part number and price for each line of the order"

CUSTOMER_FIELDS = (
    "name",
    "company",
    "email",
    "phone",
    "address1",
    "address2",
    "city",
    "state",
    "zip",
)
VEHICLE_FIELDS = ("year", "make", "model", "engine", "vin")
MAX_FIELD_LENGTH = 200


class _Invalid(Exception):
    def __init__(self, message: str, field: str):
        super().__init__(message)
        self.message = message
        self.field = field


def _text_fields(raw, fields: tuple[str, ...], message: str, prefix: str) -> dict:
    if not isinstance(raw, dict):
        raise _Invalid(message, prefix)
    parsed = {}
    for field in fields:
        value = raw.get(field)
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise _Invalid(message, f"{prefix}_{field}")
        value = value.strip()
        if len(value) > MAX_FIELD_LENGTH:
            raise _Invalid(FIELD_TOO_LONG, f"{prefix}_{field}")
        parsed[field] = value
    return parsed


def _parse_customer(raw) -> dict:
    customer = _text_fields(raw, CUSTOMER_FIELDS, INVALID_CUSTOMER, "customer")
    if not customer["name"]:
        raise _Invalid(CUSTOMER_NAME_REQUIRED, "customer_name")
    if customer["email"]:
        try:
            validate_email(customer["email"])
        except ValidationError as exc:
            raise _Invalid(INVALID_EMAIL, "customer_email") from exc
    return customer


def _parse_vehicle(raw) -> dict:
    vehicle = _text_fields(raw, VEHICLE_FIELDS, INVALID_VEHICLE, "vehicle")
    vehicle["vin"] = vehicle["vin"].upper()
    return vehicle


def _is_editable(order: Order) -> bool:
    return (
        order.payment_status == OrderPaymentStatus.UNPAID
        and order.status in EDITABLE_ORDER_STATUSES
        and order.fulfillment_status == FulfillmentStatus.UNFULFILLED
    )


def edit_admin_order(
    order_id: str, payload, actor_email: str, *, can_override_tax: bool = False
) -> dict:
    """Reemplaza cliente, vehículo, líneas y `shippingAddress` de un pedido sin
    cobrar. El envío y el descuento guardados se conservan; el impuesto se
    recalcula con la misma regla que una cotización (`resolve_quote_tax`): un
    guardado sin `taxOverride` descarta el override anterior.

    Los pagos PENDING se cancelan y un `PENDING_PAYMENT` vuelve a `OPEN`: el
    link ya enviado cobraría el total viejo. `cardType` (crédito suma el 3%)
    es opcional: sin la clave se conserva el guardado."""
    if not isinstance(payload, dict):
        return error_payload(INVALID_BODY, status=400)
    if "cardType" in payload and payload["cardType"] not in (*CARD_TYPES, None):
        return error_payload(INVALID_CARD_TYPE, "cardType", status=400)
    try:
        customer = _parse_customer(payload.get("customer"))
        vehicle = _parse_vehicle(payload.get("vehicle"))
    except _Invalid as exc:
        return error_payload(exc.message, exc.field, status=400)

    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return error_payload(ITEMS_REQUIRED, "items", status=400)
    try:
        priced = price_lines(raw_items, allow_custom_price=True, max_quantity=None)
    except InvalidQuantity:
        return error_payload(INVALID_QUANTITY, "quantity", status=400)
    except InvalidPrice:
        return error_payload(INVALID_PRICE, "unitPrice", status=400)
    items = [
        {
            **line.item,
            "quantity": line.quantity,
            "unitPrice": money(line.unit_price),
            "coreCharge": money(line.core_charge),
        }
        for line in priced.lines
    ]

    # El impuesto puede llamar a TaxJar: se calcula antes de bloquear la fila
    # para no frenar al webhook durante el request. Después, con la fila
    # bloqueada, se comprueba que el pedido no cambió entretanto.
    order = Order.objects.select_related("customer").filter(pk=order_id).first()
    if order is None:
        return {"error": "Order not found", "status": 404}
    if not _is_editable(order):
        return {"error": ORDER_NOT_EDITABLE, "status": 409}
    shipping = order.shipping_total or ZERO
    discount = order.discount_total or ZERO
    card_type = (
        payload["cardType"]
        if "cardType" in payload
        else card_type_or_none((order.data or {}).get("cardType"))
    )
    now = timezone.now()
    try:
        address = parse_shipping_address(payload.get("shippingAddress"))
        tax = resolve_quote_tax(
            customer=order.customer,
            address=address,
            subtotal=priced.subtotal,
            core=priced.core,
            shipping=shipping,
            override=payload.get("taxOverride"),
            can_override=can_override_tax,
            actor_email=actor_email,
            now=now,
        )
    except QuoteTaxError as exc:
        return error_payload(exc.message, exc.field, status=exc.status)
    totals = serialize_totals(
        build_totals(priced.subtotal, priced.core, shipping, tax.amount, discount, card_type)
    )

    with transaction.atomic():
        locked = Order.objects.select_for_update().filter(pk=order_id).first()
        if locked is None:
            return {"error": "Order not found", "status": 404}
        if not _is_editable(locked):
            return {"error": ORDER_NOT_EDITABLE, "status": 409}
        if (locked.shipping_total or ZERO) != shipping or locked.customer_id != order.customer_id:
            return {"error": ORDER_CHANGED, "status": 409}

        previous = locked.data or {}
        kept = {key: value for key, value in previous.items() if key not in QUOTE_TAX_KEYS}
        previous_vehicle = previous.get("vehicle")
        previous_customer = previous.get("customer")
        locked.data = {
            **kept,
            # Se conservan las claves que el editor no conoce (la ficha del
            # VIN, el id del perfil): el body solo trae los campos de texto.
            "customer": {
                **(previous_customer if isinstance(previous_customer, dict) else {}),
                **customer,
            },
            "vehicle": {
                **(previous_vehicle if isinstance(previous_vehicle, dict) else {}),
                **vehicle,
            },
            "items": items,
            "cardType": card_type,
            "shippingAddress": address,
            "tax": totals["tax"],
            **tax.fields,
            "totals": totals,
            # El checkout de la cotización cobra este pedido tal como quedó en
            # vez de cancelarlo por no coincidir con la cotización.
            "editedAt": now.isoformat(),
            "editedBy": actor_email,
        }
        fields = ["data", "updated_at"]
        if locked.status == OrderStatus.PENDING_PAYMENT:
            locked.status = OrderStatus.OPEN
            fields.append("status")
        locked.updated_at = now
        locked.save(update_fields=fields)
        cancel_pending_payments(locked, "ORDER_EDITED")

    record_activity(
        actor=actor_email,
        action="ORDER_EDITED",
        entity_type="ORDER",
        entity_id=locked.pk,
        data={
            "number": locked.number,
            "total": totals["total"],
            "previousTotal": (previous.get("totals") or {}).get("total"),
        },
    )
    manual = tax.fields.get("taxOverride")
    if override_changed(previous, manual):
        record_activity(
            actor=actor_email,
            action="ORDER_TAX_OVERRIDDEN",
            entity_type="ORDER",
            entity_id=locked.pk,
            data={
                "number": locked.number,
                "tax": manual["amount"],
                "reason": manual["reason"],
                "previousTax": (previous.get("totals") or {}).get("tax"),
            },
        )
    return {"ok": True, "status": locked.status, "totals": totals}


def _prices_editable(order: Order) -> bool:
    return (
        order.payment_status == OrderPaymentStatus.UNPAID
        and order.status in PRICE_EDITABLE_ORDER_STATUSES
        and order.fulfillment_status == FulfillmentStatus.UNFULFILLED
    )


def edit_admin_order_prices(order_id: str, payload, actor_email: str) -> dict:
    """Cambia solo `partNumber` y `unitPrice` de las líneas de un pedido en
    Processing, en el mismo orden en que están. Cantidades, líneas, cliente y
    dirección no cambian: para eso se duplica el pedido.

    El impuesto guardado NO se recalcula (decisión del negocio: ya se lo
    cotizó al cliente); el 3% de crédito sí, porque es un porcentaje del
    total. Los links de pago abiertos se cancelan: cobrarían el total viejo."""
    changes = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(changes, list) or not all(isinstance(line, dict) for line in changes):
        return error_payload(PRICE_LINES_MISMATCH, "items", status=400)

    now = timezone.now()
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            return {"error": "Order not found", "status": 404}
        if not _prices_editable(order):
            return {"error": ORDER_PRICES_NOT_EDITABLE, "status": 409}
        data = order.data or {}
        current = data.get("items") or []
        if len(changes) != len(current):
            return error_payload(PRICE_LINES_MISMATCH, "items", status=400)
        lines = [
            {
                **line,
                "partNumber": str(change.get("partNumber") or "").strip(),
                "unitPrice": change.get("unitPrice"),
            }
            for line, change in zip(current, changes)
        ]
        try:
            priced = price_lines(lines, allow_custom_price=True, max_quantity=None)
        except (InvalidPrice, InvalidQuantity):
            return error_payload(INVALID_PRICE, "unitPrice", status=400)
        items = [
            {
                **line.item,
                "quantity": line.quantity,
                "unitPrice": money(line.unit_price),
                "coreCharge": money(line.core_charge),
            }
            for line in priced.lines
        ]
        totals = serialize_totals(
            build_totals(
                priced.subtotal,
                priced.core,
                order.shipping_total or ZERO,
                order.tax_total or ZERO,
                order.discount_total or ZERO,
                card_type_or_none(data.get("cardType")),
            )
        )
        previous_total = (data.get("totals") or {}).get("total")
        order.data = {
            **data,
            "items": items,
            "totals": totals,
            "editedAt": now.isoformat(),
            "editedBy": actor_email,
        }
        order.updated_at = now
        order.save(update_fields=["data", "updated_at"])
        cancel_pending_payments(order, "ORDER_EDITED")

    record_activity(
        actor=actor_email,
        action="ORDER_PRICES_EDITED",
        entity_type="ORDER",
        entity_id=order.pk,
        data={"number": order.number, "total": totals["total"], "previousTotal": previous_total},
    )
    return {"ok": True, "totals": totals}


def duplicate_admin_order(order_id: str, actor_email: str) -> dict:
    """Crea un pedido nuevo, con otro número, OPEN y UNPAID, con el cliente,
    el vehículo, las líneas, el envío y los totales del original. Sirve con
    cualquier pedido, también cancelado o reembolsado; el original no cambia.
    La copia se puede editar y cobrar como cualquier pedido sin cobrar."""
    original = Order.objects.filter(pk=order_id).first()
    if original is None:
        return {"error": "Order not found", "status": 404}

    data = {
        key: value
        for key, value in (original.data or {}).items()
        if key not in NOT_COPIED_KEYS
    }
    now = timezone.now()
    with transaction.atomic():
        order = Order.objects.create(
            id=random_id("OID"),
            number=next_order_number(),
            customer_id=original.customer_id,
            status=OrderStatus.OPEN,
            payment_status=OrderPaymentStatus.UNPAID,
            data={**data, "salesRep": actor_email, "duplicatedFrom": original.number},
            updated_at=now,
        )
        record_activity(
            actor=actor_email,
            action="ORDER_DUPLICATED",
            entity_type="ORDER",
            entity_id=order.pk,
            data={"number": order.number, "duplicatedFrom": original.number},
        )
    return {"ok": True, "order": {"id": order.pk, "number": order.number}}
