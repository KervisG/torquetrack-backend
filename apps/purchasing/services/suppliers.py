"""Lista de proveedores del panel. Una orden de compra copia los datos del
proveedor elegido; esta lista solo sirve para no escribirlos cada vez."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone

from apps.audit.services import record_activity
from apps.common.errors import error_payload
from apps.common.ids import random_id
from apps.purchasing.models import Supplier

SUPPLIER_NOT_FOUND = "Supplier not found"
NAME_REQUIRED = "Enter the supplier name"
INVALID_EMAIL = "Enter a valid supplier email"
DUPLICATE_NAME = "A supplier with this name already exists"


def serialize_supplier(supplier: Supplier) -> dict:
    return {
        "id": supplier.pk,
        "name": supplier.name,
        "email": supplier.email,
        "phone": supplier.phone,
        "contactName": supplier.contact_name,
    }


def list_suppliers() -> list[dict]:
    return [serialize_supplier(supplier) for supplier in Supplier.objects.all()]


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _parse(payload, exclude_id: str | None = None) -> tuple[dict | None, dict | None]:
    if not isinstance(payload, dict):
        payload = {}
    name = _text(payload.get("name"))
    if not name:
        return None, error_payload(NAME_REQUIRED, "name", status=400)
    email = _text(payload.get("email"))
    if email:
        try:
            validate_email(email)
        except ValidationError:
            return None, error_payload(INVALID_EMAIL, "email", status=400)
    duplicates = Supplier.objects.filter(name__iexact=name)
    if exclude_id:
        duplicates = duplicates.exclude(pk=exclude_id)
    if duplicates.exists():
        return None, error_payload(DUPLICATE_NAME, "name", status=409)
    return {
        "name": name,
        "email": email,
        "phone": _text(payload.get("phone")),
        "contact_name": _text(payload.get("contactName")),
    }, None


def _record(actor_email: str, action: str, supplier_id: str, name: str) -> None:
    record_activity(
        actor=actor_email,
        action=action,
        entity_type="SUPPLIER",
        entity_id=supplier_id,
        data={"name": name},
    )


def create_supplier(payload, actor_email: str) -> dict:
    fields, error = _parse(payload)
    if error:
        return error
    supplier = Supplier.objects.create(id=random_id("SUPP"), **fields)
    _record(actor_email, "SUPPLIER_CREATED", supplier.pk, supplier.name)
    return serialize_supplier(supplier)


def update_supplier(supplier_id: str, payload, actor_email: str) -> dict:
    supplier = Supplier.objects.filter(pk=supplier_id).first()
    if supplier is None:
        return {"error": SUPPLIER_NOT_FOUND, "status": 404}
    fields, error = _parse(payload, exclude_id=supplier_id)
    if error:
        return error
    for field, value in fields.items():
        setattr(supplier, field, value)
    supplier.updated_at = timezone.now()
    supplier.save()
    _record(actor_email, "SUPPLIER_EDITED", supplier.pk, supplier.name)
    return serialize_supplier(supplier)


def delete_supplier(supplier_id: str, actor_email: str) -> dict:
    supplier = Supplier.objects.filter(pk=supplier_id).first()
    if supplier is None:
        return {"error": SUPPLIER_NOT_FOUND, "status": 404}
    name = supplier.name
    supplier.delete()
    _record(actor_email, "SUPPLIER_DELETED", supplier_id, name)
    return {"ok": True}
