"""`PATCH`/`DELETE` no usan `HasRolePermission`: el permiso exigido
depende del campo que cambia, así que la sesión de staff (401) y cada permiso
(403) se chequean por separado."""
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.checkout.models import OrderStatus
from apps.checkout.services import (
    add_order_note,
    create_admin_payment_link,
    delete_admin_order,
    delete_order_note,
    duplicate_admin_order,
    edit_admin_order,
    edit_admin_order_prices,
    edit_order_note,
    list_admin_orders,
    patch_admin_order,
    refund_order,
    remove_order_shipment,
    take_admin_payment,
    update_order_fulfillment,
)
from apps.roles.permissions import (
    HasRolePermission,
    has_role_permission,
    is_staff_user,
)
from apps.tax.services import TAX_OVERRIDE_PERMISSION
from config.responses import service_response


class AdminOrdersListView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "orders.view"

    def get(self, request):
        can_view_ids = has_role_permission(request.user, "payments.transaction_id")
        return service_response(
            list_admin_orders(
                can_view_transaction_ids=can_view_ids, date=request.query_params.get("date")
            )
        )


class AdminOrderDetailView(APIView):
    # Abierta a propósito: la view separa el 401 (sin sesión de staff) del 403
    # (sin el permiso que pide cada campo); `HasRolePermission` los colapsaría.
    permission_classes = [AllowAny]

    def patch(self, request, order_id):
        user = request.user
        if not is_staff_user(user):
            return Response({"error": "Unauthorized"}, status=401)

        body = request.data if isinstance(request.data, dict) else {}

        status_value = body.get("status")
        if status_value:
            is_cancel = str(status_value).upper() == OrderStatus.CANCELLED
            required = "orders.cancel" if is_cancel else "orders.status"
            if not has_role_permission(user, required):
                return Response({"error": "Forbidden"}, status=403)

        workflow = body.get("workflow")
        if isinstance(workflow, dict):
            if workflow.get("coreCase") and not has_role_permission(user, "cores.manage"):
                return Response({"error": "Forbidden"}, status=403)
            if workflow.get("returnCase") and not has_role_permission(
                user, "returns.manage"
            ):
                return Response({"error": "Forbidden"}, status=403)

        if "shippingMethod" in body and not has_role_permission(user, "orders.status"):
            return Response({"error": "Forbidden"}, status=403)

        result = patch_admin_order(order_id, body, user.email)
        return service_response(result)

    def delete(self, request, order_id):
        user = request.user
        if not is_staff_user(user):
            return Response({"error": "Unauthorized"}, status=401)
        if not has_role_permission(user, "orders.cancel"):
            return Response({"error": "Forbidden"}, status=403)

        result = delete_admin_order(order_id, user.email)
        return service_response(result)


class AdminOrderContentsView(APIView):
    """Edita cliente, vehículo, líneas y dirección de un pedido sin cobrar. El
    mismo permiso que el método de envío; el override del impuesto exige
    además `tax_exemptions.review`, que resuelve la view."""

    permission_classes = [HasRolePermission]
    required_permission = "orders.status"

    def put(self, request, order_id):
        return service_response(
            edit_admin_order(
                order_id,
                request.data,
                request.user.email,
                can_override_tax=has_role_permission(request.user, TAX_OVERRIDE_PERMISSION),
            )
        )


class AdminOrderDuplicateView(APIView):
    """Copia el pedido en uno nuevo sin cobrar, con otro número. El mismo
    permiso que editar un pedido, porque la copia se edita después."""

    permission_classes = [HasRolePermission]
    required_permission = "orders.status"

    def post(self, request, order_id):
        return service_response(
            duplicate_admin_order(order_id, request.user.email), success_status=201
        )


class AdminOrderPaymentLinkView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "payments.take"

    def post(self, request, order_id):
        result = create_admin_payment_link(order_id)
        return service_response(result)


class AdminOrderTakePaymentView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "payments.take"

    def post(self, request, order_id):
        result = take_admin_payment(order_id, request.user.email)
        return service_response(result)


class AdminOrderRefundsView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "payments.refund"

    def post(self, request, order_id):
        body = request.data if isinstance(request.data, dict) else {}
        return service_response(
            refund_order(
                order_id,
                body,
                request.user.email,
                can_view_transaction_ids=has_role_permission(
                    request.user, "payments.transaction_id"
                ),
            )
        )


class AdminOrderFulfillmentView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "orders.status"

    def post(self, request, order_id):
        return service_response(
            update_order_fulfillment(order_id, request.data, request.user.email)
        )


class AdminOrderShipmentView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "orders.status"

    def delete(self, request, order_id, shipment_id):
        return service_response(
            remove_order_shipment(order_id, shipment_id, request.user.email)
        )


class AdminOrderNotesView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "orders.status"

    def post(self, request, order_id):
        return service_response(add_order_note(order_id, request.data, request.user.email))


class AdminOrderPricesView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "orders.status"

    def put(self, request, order_id):
        return service_response(
            edit_admin_order_prices(order_id, request.data, request.user.email)
        )


class AdminOrderNoteView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = "order_notes.manage"

    def patch(self, request, order_id, note_id):
        return service_response(
            edit_order_note(order_id, note_id, request.data, request.user.email)
        )

    def delete(self, request, order_id, note_id):
        return service_response(delete_order_note(order_id, note_id, request.user.email))
