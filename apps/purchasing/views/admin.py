"""Leer pide `purchase_orders.view`; crear, editar, enviar y cambiar estado
piden `purchase_orders.manage`."""
from django.http import HttpResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.purchasing.services import (
    NOT_FOUND,
    change_purchase_order_status,
    create_purchase_order,
    create_supplier,
    delete_purchase_order,
    delete_supplier,
    get_purchase_order,
    list_purchase_orders,
    list_suppliers,
    purchase_order_suggestions,
    render_purchase_order_pdf,
    send_purchase_order,
    serialize_purchase_order,
    update_purchase_order,
    update_purchase_order_tracking,
    update_supplier,
)
from apps.roles.permissions import HasRolePermission
from config.responses import service_response

VIEW = "purchase_orders.view"
MANAGE = "purchase_orders.manage"


class _ReadOrManage(APIView):
    """GET lee; cualquier otro método gestiona."""

    permission_classes = [HasRolePermission]

    @property
    def required_permission(self):
        return VIEW if self.request.method == "GET" else MANAGE


class PurchaseOrderListCreateView(_ReadOrManage):
    def get(self, request):
        search = request.query_params.get("q", "")
        status = request.query_params.get("status", "")
        return Response(list_purchase_orders(search, status))

    def post(self, request):
        return service_response(
            create_purchase_order(request.data, request.user.email), success_status=201
        )


class PurchaseOrderSuggestionsView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = MANAGE

    def get(self, request):
        return Response(purchase_order_suggestions())


class PurchaseOrderDetailView(_ReadOrManage):
    def get(self, request, po_id):
        po = get_purchase_order(po_id)
        if po is None:
            return Response({"error": NOT_FOUND}, status=404)
        return Response(serialize_purchase_order(po))

    def put(self, request, po_id):
        return service_response(update_purchase_order(po_id, request.data, request.user.email))

    def delete(self, request, po_id):
        return service_response(delete_purchase_order(po_id, request.user.email))


class PurchaseOrderSendView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = MANAGE

    def post(self, request, po_id):
        return service_response(send_purchase_order(po_id, request.user.email))


class PurchaseOrderStatusView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = MANAGE

    def post(self, request, po_id):
        return service_response(
            change_purchase_order_status(po_id, request.data, request.user.email)
        )


class PurchaseOrderTrackingView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = MANAGE

    def put(self, request, po_id):
        return service_response(
            update_purchase_order_tracking(po_id, request.data, request.user.email)
        )


class PurchaseOrderPdfView(APIView):
    permission_classes = [HasRolePermission]
    required_permission = VIEW

    def get(self, request, po_id):
        po = get_purchase_order(po_id)
        if po is None:
            return Response({"error": NOT_FOUND}, status=404)
        pdf = render_purchase_order_pdf(po)
        if pdf is None:
            return Response({"error": "The purchase order PDF could not be generated"}, status=502)
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="TorqueTrack-{po.number}.pdf"'
        return response


class SupplierListCreateView(_ReadOrManage):
    def get(self, request):
        return Response(list_suppliers())

    def post(self, request):
        return service_response(
            create_supplier(request.data, request.user.email), success_status=201
        )


class SupplierDetailView(_ReadOrManage):
    def put(self, request, supplier_id):
        return service_response(update_supplier(supplier_id, request.data, request.user.email))

    def delete(self, request, supplier_id):
        return service_response(delete_supplier(supplier_id, request.user.email))
