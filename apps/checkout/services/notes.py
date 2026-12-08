"""Notas internas de los pedidos desde el panel.

Sirven para dejar rastro de dónde se pidió la pieza, verificaciones y el
seguimiento del pedido. Viven en `Order.data["internalNotes"]`, como los casos
de core y devolución. Cada nota guarda quién la escribió y cuándo. Solo quien
tiene `order_notes.manage` (el Admin) las edita o las borra, y la bitácora
guarda el texto anterior para no perder el rastro. Solo las devuelve el panel;
el portal del cliente arma su JSON con una lista cerrada de campos.
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_activity
from apps.checkout.models import Order
from apps.common.ids import random_id

INTERNAL_NOTES_KEY = "internalNotes"
MAX_NOTE_LENGTH = 2000

NOTE_REQUIRED = "Note is required"
NOTE_TOO_LONG = f"Note must be {MAX_NOTE_LENGTH} characters or fewer"
ORDER_NOT_FOUND = "Order not found"
NOTE_NOT_FOUND = "Note not found"


def _parse_body(payload) -> tuple[str, dict | None]:
    """`(texto, None)` o `("", error)`; misma regla al agregar y al editar."""
    raw_body = payload.get("body") if isinstance(payload, dict) else None
    body = raw_body.strip() if isinstance(raw_body, str) else ""
    if not body:
        return "", {"error": NOTE_REQUIRED, "status": 400}
    if len(body) > MAX_NOTE_LENGTH:
        return "", {"error": NOTE_TOO_LONG, "status": 400}
    return body, None


def add_order_note(order_id: str, payload, actor_email: str) -> dict | tuple[dict, int]:
    """`({"note": ...}, 201)`, o `{"error": ..., "status": ...}`."""
    body, error = _parse_body(payload)
    if error:
        return error

    note = {
        "id": random_id("note_"),
        "body": body,
        "by": actor_email,
        "at": timezone.now().isoformat(),
    }
    with transaction.atomic():
        # Fila bloqueada: dos notas a la vez no se pisan la lista.
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            return {"error": ORDER_NOT_FOUND, "status": 404}
        data = dict(order.data or {})
        data[INTERNAL_NOTES_KEY] = [*(data.get(INTERNAL_NOTES_KEY) or []), note]
        order.data = data
        order.updated_at = timezone.now()
        order.save(update_fields=["data", "updated_at"])

    record_activity(
        actor=actor_email,
        action="ORDER_NOTE_ADDED",
        entity_type="ORDER",
        entity_id=order.pk,
        data={"number": order.number, "noteId": note["id"]},
    )
    return {"note": note}, 201


def _replace_note(order_id: str, note_id: str, change) -> tuple[Order | None, dict | None, dict]:
    """Aplica `change(nota) -> nota | None` (None la borra) con la fila
    bloqueada. Devuelve `(pedido, nota anterior, error)`; el error va vacío si
    salió bien."""
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            return None, None, {"error": ORDER_NOT_FOUND, "status": 404}
        data = dict(order.data or {})
        notes = list(data.get(INTERNAL_NOTES_KEY) or [])
        ids = [note.get("id") if isinstance(note, dict) else None for note in notes]
        index = ids.index(note_id) if note_id in ids else None
        if index is None:
            return order, None, {"error": NOTE_NOT_FOUND, "status": 404}
        previous = notes[index]
        updated = change(previous)
        if updated is None:
            notes.pop(index)
        else:
            notes[index] = updated
        data[INTERNAL_NOTES_KEY] = notes
        order.data = data
        order.updated_at = timezone.now()
        order.save(update_fields=["data", "updated_at"])
    return order, previous, {}


def edit_order_note(order_id: str, note_id: str, payload, actor_email: str) -> dict:
    """`{"note": ...}` con el texto nuevo; autor y fecha originales se
    conservan y se suman `editedBy`/`editedAt`."""
    body, error = _parse_body(payload)
    if error:
        return error
    edited_at = timezone.now().isoformat()
    order, previous, error = _replace_note(
        order_id,
        note_id,
        lambda note: {**note, "body": body, "editedBy": actor_email, "editedAt": edited_at},
    )
    if error:
        return error
    record_activity(
        actor=actor_email,
        action="ORDER_NOTE_EDITED",
        entity_type="ORDER",
        entity_id=order.pk,
        data={"number": order.number, "noteId": note_id, "previousBody": previous.get("body")},
    )
    return {"note": {**previous, "body": body, "editedBy": actor_email, "editedAt": edited_at}}


def delete_order_note(order_id: str, note_id: str, actor_email: str) -> dict:
    """`{"ok": True}`. La bitácora guarda el texto y el autor de la nota."""
    order, previous, error = _replace_note(order_id, note_id, lambda note: None)
    if error:
        return error
    record_activity(
        actor=actor_email,
        action="ORDER_NOTE_DELETED",
        entity_type="ORDER",
        entity_id=order.pk,
        data={
            "number": order.number,
            "noteId": note_id,
            "body": previous.get("body"),
            "by": previous.get("by"),
        },
    )
    return {"ok": True}
