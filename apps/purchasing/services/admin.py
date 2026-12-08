"""Órdenes de compra del panel. El proveedor es texto libre: las sugerencias
salen de las órdenes anteriores, no de un catálogo."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit.services import record_activity
from apps.checkout.models import Order
from apps.common.errors import error_payload
from apps.common.ids import random_id
from apps.numbering.services import next_document_number
from apps.purchasing.models import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    ShipToType,
)

NOT_FOUND = "Purchase order not found"
SUPPLIER_REQUIRED = "Enter the supplier name"
INVALID_SUPPLIER_EMAIL = "Enter a valid supplier email"
INVALID_SHIP_TO_TYPE = "Ship to must be WAREHOUSE or CUSTOMER"
SHIP_TO_REQUIRED = "Enter the ship-to street address, city, state and ZIP"
INVALID_CUSTOMER_EMAIL = "Enter a valid customer email"
ITEMS_REQUIRED = "Add at least one part"
INVALID_ITEM = "Each part needs a title or part number and a quantity of 1 or more"
ORDER_NOT_FOUND = "Order not found"
NOT_EDITABLE = "Only draft or sent purchase orders can be edited"
ONLY_DRAFT_DELETE = "Only draft purchase orders can be deleted"
INVALID_TRANSITION = "This purchase order cannot move to that status"

ADDRESS_KEYS = ("name", "company", "address1", "address2", "city", "state", "zip", "phone", "email")
REQUIRED_ADDRESS_KEYS = ("address1", "city", "state", "zip")
EDITABLE_STATUSES = (PurchaseOrderStatus.DRAFT, PurchaseOrderStatus.SENT)
# El paso DRAFT -> SENT lo da solo el envío al proveedor.
STATUS_TRANSITIONS = {
    PurchaseOrderStatus.DRAFT: {PurchaseOrderStatus.CANCELLED},
    PurchaseOrderStatus.SENT: {PurchaseOrderStatus.RECEIVED, PurchaseOrderStatus.CANCELLED},
}
SUGGESTION_LIMIT = 50


def serialize_purchase_order(po: PurchaseOrder) -> dict:
    return {
        "id": po.pk,
        "number": po.number,
        "status": po.status,
        "supplierName": po.supplier_name,
        "supplierEmail": po.supplier_email,
        "supplierPhone": po.supplier_phone,
        "shipToType": po.ship_to_type,
        "shipTo": po.ship_to or {},
        "orderId": po.order_id,
        "orderNumber": po.order.number if po.order_id else None,
        "notes": po.notes,
        "carrier": po.carrier,
        "trackingNumber": po.tracking_number,
        "trackingUrl": po.tracking_url,
        "createdBy": po.created_by,
        "createdAt": po.created_at,
        "updatedAt": po.updated_at,
        "sentAt": po.sent_at,
        "items": [
            {"partNumber": item.part_number, "title": item.title, "quantity": item.quantity}
            for item in po.items.all()
        ],
    }


def _queryset():
    return PurchaseOrder.objects.select_related("order").prefetch_related("items")


def get_purchase_order(po_id: str) -> PurchaseOrder | None:
    return _queryset().filter(pk=po_id).first()


def list_purchase_orders(search: str = "", status: str = "") -> list[dict]:
    """Busca por número, proveedor, número de pedido o número de parte."""
    queryset = _queryset()
    if status in PurchaseOrderStatus.values:
        queryset = queryset.filter(status=status)
    term = search.strip()
    if term:
        queryset = queryset.filter(
            Q(number__icontains=term)
            | Q(supplier_name__icontains=term)
            | Q(supplier_email__icontains=term)
            | Q(order__number__icontains=term)
            | Q(items__part_number__icontains=term)
            | Q(items__title__icontains=term)
        ).distinct()
    return [serialize_purchase_order(po) for po in queryset]


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _parse_items(raw) -> tuple[list[dict] | None, dict | None]:
    if not isinstance(raw, list) or not raw:
        return None, error_payload(ITEMS_REQUIRED, "items", status=400)
    items = []
    for entry in raw:
        if not isinstance(entry, dict):
            return None, error_payload(INVALID_ITEM, "items", status=400)
        part_number = _text(entry.get("partNumber"))
        title = _text(entry.get("title")) or part_number
        quantity = entry.get("quantity")
        if not title or isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            return None, error_payload(INVALID_ITEM, "items", status=400)
        items.append({"part_number": part_number, "title": title, "quantity": quantity})
    return items, None


def _parse_payload(payload) -> tuple[dict | None, dict | None]:
    if not isinstance(payload, dict):
        payload = {}
    supplier_name = _text(payload.get("supplierName"))
    if not supplier_name:
        return None, error_payload(SUPPLIER_REQUIRED, "supplierName", status=400)
    supplier_email = _text(payload.get("supplierEmail"))
    if supplier_email:
        try:
            validate_email(supplier_email)
        except ValidationError:
            return None, error_payload(INVALID_SUPPLIER_EMAIL, "supplierEmail", status=400)

    ship_to_type = payload.get("shipToType")
    if ship_to_type not in ShipToType.values:
        return None, error_payload(INVALID_SHIP_TO_TYPE, "shipToType", status=400)
    raw_ship_to = payload.get("shipTo") if isinstance(payload.get("shipTo"), dict) else {}
    ship_to = {key: _text(raw_ship_to.get(key)) for key in ADDRESS_KEYS}
    if not all(ship_to[key] for key in REQUIRED_ADDRESS_KEYS):
        return None, error_payload(SHIP_TO_REQUIRED, "shipTo", status=400)
    if ship_to["email"]:
        try:
            validate_email(ship_to["email"])
        except ValidationError:
            return None, error_payload(INVALID_CUSTOMER_EMAIL, "shipTo", status=400)

    items, error = _parse_items(payload.get("items"))
    if error:
        return None, error

    order = None
    order_id = payload.get("orderId")
    if order_id:
        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return None, error_payload(ORDER_NOT_FOUND, "orderId", status=400)

    return {
        "fields": {
            "supplier_name": supplier_name,
            "supplier_email": supplier_email,
            "supplier_phone": _text(payload.get("supplierPhone")),
            "ship_to_type": ship_to_type,
            "ship_to": ship_to,
            "order": order,
            "notes": _text(payload.get("notes")),
        },
        "items": items,
    }, None


def _replace_items(po: PurchaseOrder, items: list[dict]) -> None:
    po.items.all().delete()
    PurchaseOrderItem.objects.bulk_create(
        PurchaseOrderItem(purchase_order=po, position=index, **item)
        for index, item in enumerate(items)
    )


def create_purchase_order(payload, actor_email: str) -> dict:
    data, error = _parse_payload(payload)
    if error:
        return error
    with transaction.atomic():
        po = PurchaseOrder.objects.create(
            id=random_id("POID"),
            number=next_document_number("purchase_order", "PO"),
            created_by=actor_email,
            **data["fields"],
        )
        _replace_items(po, data["items"])
    record_activity(
        actor=actor_email,
        action="PURCHASE_ORDER_CREATED",
        entity_type="PURCHASE_ORDER",
        entity_id=po.pk,
        data={"number": po.number},
    )
    return serialize_purchase_order(get_purchase_order(po.pk))


def update_purchase_order(po_id: str, payload, actor_email: str) -> dict:
    data, error = _parse_payload(payload)
    if error:
        return error
    with transaction.atomic():
        po = PurchaseOrder.objects.select_for_update().filter(pk=po_id).first()
        if po is None:
            return {"error": NOT_FOUND, "status": 404}
        if po.status not in EDITABLE_STATUSES:
            return {"error": NOT_EDITABLE, "status": 409}
        for field, value in data["fields"].items():
            setattr(po, field, value)
        po.updated_at = timezone.now()
        po.save()
        _replace_items(po, data["items"])
    record_activity(
        actor=actor_email,
        action="PURCHASE_ORDER_EDITED",
        entity_type="PURCHASE_ORDER",
        entity_id=po.pk,
        data={"number": po.number},
    )
    return serialize_purchase_order(get_purchase_order(po.pk))


def delete_purchase_order(po_id: str, actor_email: str) -> dict:
    po = PurchaseOrder.objects.filter(pk=po_id).first()
    if po is None:
        return {"error": NOT_FOUND, "status": 404}
    if po.status != PurchaseOrderStatus.DRAFT:
        return {"error": ONLY_DRAFT_DELETE, "status": 409}
    number = po.number
    po.delete()
    record_activity(
        actor=actor_email,
        action="PURCHASE_ORDER_DELETED",
        entity_type="PURCHASE_ORDER",
        entity_id=po_id,
        data={"number": number},
    )
    return {"ok": True}


def change_purchase_order_status(po_id: str, payload, actor_email: str) -> dict:
    status = payload.get("status") if isinstance(payload, dict) else None
    with transaction.atomic():
        po = PurchaseOrder.objects.select_for_update().filter(pk=po_id).first()
        if po is None:
            return {"error": NOT_FOUND, "status": 404}
        if status not in STATUS_TRANSITIONS.get(po.status, set()):
            return error_payload(INVALID_TRANSITION, "status", status=409)
        previous = po.status
        po.status = status
        po.updated_at = timezone.now()
        po.save(update_fields=["status", "updated_at"])
    record_activity(
        actor=actor_email,
        action="PURCHASE_ORDER_STATUS_CHANGED",
        entity_type="PURCHASE_ORDER",
        entity_id=po.pk,
        data={"number": po.number, "from": previous, "to": status},
    )
    return serialize_purchase_order(get_purchase_order(po.pk))


def purchase_order_suggestions() -> dict:
    """Proveedores ya usados (el más reciente primero, sin repetir nombre) y
    la última dirección de bodega, para prellenar una orden nueva."""
    suppliers = []
    seen = set()
    rows = PurchaseOrder.objects.values_list(
        "supplier_name", "supplier_email", "supplier_phone"
    ).order_by("-created_at")
    for name, email, phone in rows.iterator():
        key = name.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        suppliers.append({"name": name, "email": email, "phone": phone})
        if len(suppliers) >= SUGGESTION_LIMIT:
            break
    warehouse = (
        PurchaseOrder.objects.filter(ship_to_type=ShipToType.WAREHOUSE)
        .order_by("-created_at")
        .values_list("ship_to", flat=True)
        .first()
    )
    return {"suppliers": suppliers, "warehouseAddress": warehouse or None}
