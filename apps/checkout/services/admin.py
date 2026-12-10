"""Reglas de negocio de los pedidos en el panel de administración."""

from __future__ import annotations

import logging

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from apps.audit.services import record_activity
from apps.catalog.services.pricing import card_type_or_none, retotal
from apps.checkout.models import (
    CoreStatus,
    Order,
    OrderPaymentStatus,
    OrderStatus,
    Payment,
    Refund,
    ReturnStatus,
)
from apps.checkout.services.payments import (
    CHARGED_PAYMENT_STATUSES,
    CLOSED_ORDER_STATUSES,
    PAYMENT_REQUEST_FAILED,
    cancel_pending_payments,
    start_payment,
)
from apps.checkout.services.receipts import order_summary_pdf, pdf_attachment
from apps.checkout.services.refunds import order_refund_summary, serialize_refund
from apps.checkout.services.workflow_emails import notify_workflow_changes
from apps.common.business_day import store_today_bounds
from apps.common.emails import branded_email_html
from apps.common.errors import error_payload
from apps.common.numbers import ZERO, money, money_decimal
from apps.integrations.email import resend
from apps.integrations.exceptions import ProviderError

logger = logging.getLogger(__name__)

# El panel no salta estados. El cobro (`PENDING_PAYMENT` → `OPEN`), la
# expiración sin pago (`CANCELLED`) y el reembolso no pasan por aquí: el
# reembolso solo cambia `payment_status`, y el envío vive en `fulfillment`.
ORDER_STATUS_TRANSITIONS = {
    OrderStatus.PENDING_PAYMENT: {OrderStatus.CANCELLED, OrderStatus.REJECTED},
    OrderStatus.OPEN: {OrderStatus.PROCESSING, OrderStatus.CANCELLED, OrderStatus.REJECTED},
    OrderStatus.PROCESSING: {OrderStatus.COMPLETED, OrderStatus.CANCELLED, OrderStatus.REJECTED},
    OrderStatus.COMPLETED: set(),
    OrderStatus.CANCELLED: set(),
    OrderStatus.REJECTED: set(),
}


# Ids de la pasarela: verlos exige `payments.transaction_id`, no `orders.view`.
def _serialize_order(order: Order, can_view_transaction_ids: bool) -> dict:
    data = order.data or {}
    if order.customer_id and order.customer is not None:
        # El snapshot del pedido gana sobre el perfil: un checkout invitado ya
        # no reescribe el perfil, así que su dirección de envío vive solo aquí.
        customer = {
            **(order.customer.data or {}),
            **(data.get("customer") or {}),
            "id": order.customer_id,
            "email": order.customer.email,
        }
    else:
        customer = data.get("customer")

    payments = list(order.payments.all())
    refunds = order_refund_summary(order, payments)
    extra = {}
    if isinstance(data.get("payment"), dict) and not can_view_transaction_ids:
        extra["payment"] = {
            k: v for k, v in data["payment"].items() if k not in ("transactionId", "paymentIntent")
        }

    return {
        **data,
        **extra,
        "id": order.pk,
        "number": order.number,
        "status": order.status,
        "paymentStatus": order.payment_status,
        "createdAt": order.created_at,
        "customer": customer,
        "payments": [_serialize_payment(payment, can_view_transaction_ids) for payment in payments],
        "refunds": [
            serialize_refund(refund, can_view_transaction_ids) for refund in refunds["refunds"]
        ],
        "amountRefunded": money(refunds["amountRefunded"]),
        "refundableAmount": money(refunds["refundableAmount"]),
        **order.fulfillment_summary(),
    }


def _serialize_payment(payment: Payment, can_view_transaction_ids: bool) -> dict:
    data = payment.data or {}
    admin_link = "ADMIN_PAYMENT_LINK" if data.get("adminGenerated") else ""
    row = {
        "id": payment.pk,
        "provider": payment.provider,
        "status": payment.status,
        "amount": money(payment.amount),
        "source": data.get("source") or admin_link,
        "createdAt": payment.created_at,
    }
    if can_view_transaction_ids:
        row["providerId"] = payment.provider_id
    return row


ORDER_DATE_FILTERS = ("today",)
INVALID_ORDER_DATE_FILTER = "date must be today"

# El checkout de la tienda guarda Regular Ground gratis; un pedido antiguo
# trae transportista y servicio de EasyPost. Uno convertido desde una
# cotización solo trae el monto (`shipping` como número) y en el panel el
# método sale vacío. Estas tres opciones las elige
# el staff; Regular Ground no se cobra.
SHIPPING_METHOD_LABELS = {
    "NEXT_DAY_AIR": "Next Day Air",
    "SECOND_DAY_AIR": "2nd Day Air",
    "GROUND": "Regular Ground (Free)",
}
FREE_SHIPPING_METHOD = "GROUND"
INVALID_SHIPPING_METHOD = "Invalid shipping method"


def _with_shipping_method(data: dict, method: str, *, charged: bool) -> dict:
    """Guarda el método dentro de `shipping`. En un pedido sin cobrar, Regular
    Ground deja el envío en 0 y descuenta esa diferencia del total. Un pedido
    ya cobrado conserva el monto: el pago no se reescribe desde aquí."""
    shipping = data.get("shipping")
    previous = shipping if isinstance(shipping, dict) else {}
    if isinstance(shipping, dict):
        rate = money_decimal(shipping.get("rate"))
    else:
        rate = money_decimal(shipping)
    if method == FREE_SHIPPING_METHOD and not charged:
        rate = ZERO
    updated = {
        **data,
        "shipping": {
            **previous,
            "method": method,
            "service": SHIPPING_METHOD_LABELS[method],
            "rate": money(rate),
        },
    }
    totals = data.get("totals")
    if isinstance(totals, dict) and method == FREE_SHIPPING_METHOD and not charged:
        # Se rearma el total (y el 3% de crédito, que depende del envío).
        updated["totals"] = retotal(
            {**totals, "shipping": money(rate)}, card_type_or_none(data.get("cardType"))
        )
    return updated


def list_admin_orders(
    can_view_transaction_ids: bool = False, date: str | None = None
) -> tuple[list[dict], int] | dict:
    """Todos los pedidos, o con `date="today"` solo los creados hoy en la zona
    de la tienda (`settings.STORE_TIME_ZONE`), el mismo día de "Sales today"."""
    if date and date not in ORDER_DATE_FILTERS:
        return error_payload(INVALID_ORDER_DATE_FILTER, "date", status=400)
    orders = (
        Order.objects.select_related("customer")
        .prefetch_related(
            "items",
            "shipments",
            Prefetch(
                "payments",
                queryset=Payment.objects.order_by("created_at").prefetch_related(
                    Prefetch("refunds", queryset=Refund.objects.order_by("created_at"))
                ),
            ),
        )
        .order_by("created_at")
    )
    if date == "today":
        start, end = store_today_bounds()
        orders = orders.filter(created_at__gte=start, created_at__lt=end)
    return [_serialize_order(order, can_view_transaction_ids) for order in orders], 200


def _workflow_patch(workflow: dict, actor_email: str) -> dict:
    """`{"patch": ...}` validado, o `{"error": ..., "status": 400}`."""
    patch: dict = {}

    core_case = workflow.get("coreCase")
    if core_case:
        core_status = str(core_case.get("status") or "").upper()
        if core_status not in CoreStatus.values:
            return {"error": "Invalid core status", "status": 400}
        patch["coreCase"] = {**core_case, "status": core_status, "updatedBy": actor_email}

    return_case = workflow.get("returnCase")
    if return_case:
        return_status = str(return_case.get("status") or "").upper()
        if return_status not in ReturnStatus.values:
            return {"error": "Invalid return status", "status": 400}
        patch["returnCase"] = {**return_case, "status": return_status, "updatedBy": actor_email}

    if not patch:
        return {"error": "No workflow changes supplied", "status": 400}
    return {"patch": patch}


def patch_admin_order(order_id: str, payload: dict, actor_email: str) -> dict:
    """`status`, `workflow` y `shippingMethod` se validan juntos y se aplican
    en la misma transacción: o cambian todos o ninguno."""
    status = str(payload["status"]).upper() if payload.get("status") else None
    if status is not None and status not in OrderStatus.values:
        return {"error": "Invalid order status", "status": 400}

    workflow = payload.get("workflow")
    patch = None
    if isinstance(workflow, dict):
        result = _workflow_patch(workflow, actor_email)
        if "error" in result:
            return result
        patch = result["patch"]

    method = None
    if "shippingMethod" in payload:
        raw_method = payload.get("shippingMethod")
        if not isinstance(raw_method, str) or raw_method not in SHIPPING_METHOD_LABELS:
            return {"error": INVALID_SHIPPING_METHOD, "field": "shippingMethod", "status": 400}
        method = raw_method

    if status is None and patch is None and method is None:
        return {"error": "No supported changes supplied", "status": 400}

    with transaction.atomic():
        # Misma fila bloqueada que usa el webhook: un pago que llega a la vez
        # no se pisa con este cambio.
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            return {"error": "Order not found", "status": 404}
        if status is not None and status != order.status:
            allowed = ORDER_STATUS_TRANSITIONS.get(order.status, set())
            if status not in allowed:
                return {
                    "error": f"Cannot move order from {order.status} to {status}",
                    "status": 409,
                }
        # Antes del cambio: los correos de core y devolución salen solo por
        # lo que cambió de estado.
        previous = dict(order.data or {})
        fields = ["updated_at"]
        if status is not None:
            order.status = status
            fields.append("status")
        if patch is not None or method is not None:
            data = {**(order.data or {}), **(patch or {})}
            if method is not None:
                data = _with_shipping_method(
                    data,
                    method,
                    charged=order.payment_status in CHARGED_PAYMENT_STATUSES,
                )
            order.data = data
            fields.append("data")
        order.updated_at = timezone.now()
        order.save(update_fields=fields)
        if status in CLOSED_ORDER_STATUSES:
            cancel_pending_payments(order, f"ORDER_{status}")

    response = {"ok": True}
    if status is not None:
        record_activity(
            actor=actor_email,
            action="ORDER_STATUS_CHANGED",
            entity_type="ORDER",
            entity_id=order.pk,
            data={"number": order.number, "status": status, "paymentStatus": order.payment_status},
        )
        response["status"] = status
    if patch is not None:
        record_activity(
            actor=actor_email,
            action="ORDER_WORKFLOW_UPDATED",
            entity_type="ORDER",
            entity_id=order.pk,
            data={"number": order.number, **patch},
        )
        response.update(patch)
        notify_workflow_changes(order, previous, patch)
    if method is not None:
        record_activity(
            actor=actor_email,
            action="ORDER_SHIPPING_METHOD_CHANGED",
            entity_type="ORDER",
            entity_id=order.pk,
            data={"number": order.number, "shippingMethod": method},
        )
        response["shippingMethod"] = method
    return response


def delete_admin_order(order_id: str, actor_email: str) -> dict:
    with transaction.atomic():
        # `payment_status` se lee de la fila bloqueada: el webhook la bloquea
        # igual antes de marcarla pagada, así que nunca se borra un pedido
        # que se está cobrando en ese momento.
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            return {"error": "Order not found", "status": 404}

        if order.payment_status != OrderPaymentStatus.UNPAID:
            return {
                "error": "Paid/processed orders cannot be deleted. Cancel or refund them to "
                "preserve payment history.",
                "status": 409,
            }

        number = order.number
        # Se cancelan antes de borrar para expirar sus sesiones: una sesión
        # viva sin `Payment` cobraría un pedido que ya no existe.
        cancel_pending_payments(order, "ORDER_DELETED")
        Payment.objects.filter(order=order).delete()
        order.delete()
    record_activity(
        actor=actor_email,
        action="UNPAID_ORDER_DELETED",
        entity_type="ORDER",
        entity_id=order_id,
        data={"number": number},
    )
    return {"ok": True}


def create_admin_payment_link(order_id: str) -> dict:
    order = Order.objects.filter(pk=order_id).first()
    if order is None:
        return {"error": "Order not found", "status": 404}
    if order.payment_status in CHARGED_PAYMENT_STATUSES:
        return {"error": "Order is already paid", "status": 409}
    if order.status in CLOSED_ORDER_STATUSES:
        return {"error": "Closed orders cannot be paid", "status": 409}

    try:
        payment, session = start_payment(
            order, data={"adminGenerated": True, "source": "ADMIN_PAYMENT_LINK"}
        )
    except ProviderError as exc:
        logger.warning("Payment link for order %s failed: %s", order_id, exc)
        return {"error": PAYMENT_REQUEST_FAILED, "status": 502}

    total = money_decimal(payment.amount)
    order.status = OrderStatus.PENDING_PAYMENT
    order.updated_at = timezone.now()
    order.save(update_fields=["status", "updated_at"])

    email = ((order.data or {}).get("customer") or {}).get("email")
    emailed = False
    if email:
        # El cliente recibe el pedido tal como está (también uno duplicado o
        # editado): las piezas en el cuerpo y el PDF adjunto, con el link.
        pdf = order_summary_pdf(order, payment)
        items = format_html_join(
            "",
            "<li>{} &times; {}{}</li>",
            (
                (
                    item.get("quantity") or 1,
                    item.get("title") or item.get("partNumber") or "Part",
                    f" ({item['partNumber']})" if item.get("partNumber") else "",
                )
                for item in (order.data or {}).get("items") or []
            ),
        )
        sent = resend.send_email(
            to=email,
            subject=f"TorqueTrack payment link for Order {order.number}",
            html=branded_email_html(
                format_html(
                    "<h2>Order {}</h2>"
                    "<p>Your TorqueTrack order is ready for secure payment.</p>"
                    "<ul>{}</ul>"
                    "<p><b>Total: ${}</b></p>"
                    # Aviso exigido por las marcas: el 3% se decide al pagar.
                    "<p>Credit cards include a 3% processing fee. You choose credit or "
                    "debit on the payment page, where the final total is shown.</p>"
                    '<p><a href="{}" style="display:inline-block;padding:11px 20px;'
                    "border-radius:4px;background:#0f172a;color:#ffffff;font-weight:700;"
                    'text-decoration:none">Pay now</a></p>'
                    "<p>{}</p>",
                    order.number,
                    items,
                    f"{total:,.2f}",
                    session["url"],
                    "The order details are attached." if pdf else "",
                )
            ),
            attachments=[pdf_attachment(f"TorqueTrack-{order.number}-order.pdf", pdf)]
            if pdf
            else None,
        )
        emailed = sent["sent"]

    return {"ok": True, "url": session["url"], "emailed": emailed}


def take_admin_payment(order_id: str, actor_email: str) -> dict:
    """A diferencia del link de pago, no cambia `order.status` ni envía email
    al cliente."""
    order = Order.objects.filter(pk=order_id).first()
    if order is None:
        return {"error": "Order not found", "status": 404}
    if order.payment_status in CHARGED_PAYMENT_STATUSES:
        return {"error": "Order is already paid", "status": 409}
    if order.status in CLOSED_ORDER_STATUSES:
        return {"error": "Closed orders cannot be paid", "status": 409}

    try:
        _, session = start_payment(
            order, data={"employee": actor_email, "source": "EMPLOYEE_TAKE_PAYMENT"}
        )
    except ProviderError as exc:
        logger.warning("Take-payment for order %s failed: %s", order_id, exc)
        return {"error": PAYMENT_REQUEST_FAILED, "status": 502}

    record_activity(
        actor=actor_email,
        action="TAKE_PAYMENT_STARTED",
        entity_type="ORDER",
        entity_id=order_id,
        data={"paymentId": session["id"]},
    )
    return {"ok": True, "url": session["url"]}
