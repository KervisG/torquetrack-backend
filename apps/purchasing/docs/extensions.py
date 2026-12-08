"""Extensiones de drf-spectacular de `apps.purchasing`."""
from drf_spectacular.extensions import OpenApiViewExtension
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, OpenApiTypes, extend_schema

from apps.purchasing.docs.schemas import (
    PurchaseOrderSerializer,
    PurchaseOrderStatusRequestSerializer,
    PurchaseOrderSuggestionsSerializer,
    PurchaseOrderTrackingRequestSerializer,
    PurchaseOrderTrackingResponseSerializer,
    PurchaseOrderWriteSerializer,
    SupplierSerializer,
    SupplierWriteSerializer,
)
from apps.roles.docs.schemas import ErrorResponseSerializer, OkResponseSerializer

ERR = OpenApiResponse(ErrorResponseSerializer)
PO = OpenApiResponse(PurchaseOrderSerializer)
PO_ID = OpenApiParameter("po_id", str, OpenApiParameter.PATH)
TAG = "admin: purchase orders"
SUPPLIER_TAG = "admin: suppliers"
SUPPLIER = OpenApiResponse(SupplierSerializer)
SUPPLIER_ID = OpenApiParameter("supplier_id", str, OpenApiParameter.PATH)
VIEWS = "apps.purchasing.views.admin"


class PurchaseOrderListCreateViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.PurchaseOrderListCreateView"

    def view_replacement(self):
        class PurchaseOrderListCreateView(self.target_class):
            @extend_schema(
                operation_id="admin_purchase_orders_list",
                tags=[TAG],
                summary="List purchase orders",
                parameters=[
                    OpenApiParameter("q", str, description="Number, supplier, order or part"),
                    OpenApiParameter("status", str),
                ],
                responses={200: PurchaseOrderSerializer(many=True), 403: ERR},
            )
            def get(self, request):
                return super().get(request)

            @extend_schema(
                operation_id="admin_purchase_orders_create",
                tags=[TAG],
                summary="Create a purchase order",
                request=PurchaseOrderWriteSerializer,
                responses={201: PO, 400: ERR, 403: ERR},
            )
            def post(self, request):
                return super().post(request)

        return PurchaseOrderListCreateView


class PurchaseOrderSuggestionsViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.PurchaseOrderSuggestionsView"

    def view_replacement(self):
        class PurchaseOrderSuggestionsView(self.target_class):
            @extend_schema(
                operation_id="admin_purchase_order_suggestions",
                tags=[TAG],
                summary="Saved suppliers and the last warehouse address",
                responses={200: PurchaseOrderSuggestionsSerializer, 403: ERR},
            )
            def get(self, request):
                return super().get(request)

        return PurchaseOrderSuggestionsView


class PurchaseOrderDetailViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.PurchaseOrderDetailView"

    def view_replacement(self):
        class PurchaseOrderDetailView(self.target_class):
            @extend_schema(
                operation_id="admin_purchase_order_retrieve",
                tags=[TAG],
                summary="Get a purchase order",
                parameters=[PO_ID],
                responses={200: PO, 403: ERR, 404: ERR},
            )
            def get(self, request, po_id):
                return super().get(request, po_id)

            @extend_schema(
                operation_id="admin_purchase_order_update",
                tags=[TAG],
                summary="Edit a draft or sent purchase order",
                parameters=[PO_ID],
                request=PurchaseOrderWriteSerializer,
                responses={200: PO, 400: ERR, 403: ERR, 404: ERR, 409: ERR},
            )
            def put(self, request, po_id):
                return super().put(request, po_id)

            @extend_schema(
                operation_id="admin_purchase_order_delete",
                tags=[TAG],
                summary="Delete a draft purchase order",
                parameters=[PO_ID],
                responses={
                    200: OpenApiResponse(OkResponseSerializer),
                    403: ERR,
                    404: ERR,
                    409: ERR,
                },
            )
            def delete(self, request, po_id):
                return super().delete(request, po_id)

        return PurchaseOrderDetailView


class PurchaseOrderSendViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.PurchaseOrderSendView"

    def view_replacement(self):
        class PurchaseOrderSendView(self.target_class):
            @extend_schema(
                operation_id="admin_purchase_order_send",
                tags=[TAG],
                summary="Email the purchase order PDF to the supplier",
                parameters=[PO_ID],
                request=None,
                responses={200: PO, 400: ERR, 403: ERR, 404: ERR, 409: ERR, 502: ERR},
            )
            def post(self, request, po_id):
                return super().post(request, po_id)

        return PurchaseOrderSendView


class PurchaseOrderStatusViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.PurchaseOrderStatusView"

    def view_replacement(self):
        class PurchaseOrderStatusView(self.target_class):
            @extend_schema(
                operation_id="admin_purchase_order_status",
                tags=[TAG],
                summary="Mark a purchase order received or cancelled",
                parameters=[PO_ID],
                request=PurchaseOrderStatusRequestSerializer,
                responses={200: PO, 403: ERR, 404: ERR, 409: ERR},
            )
            def post(self, request, po_id):
                return super().post(request, po_id)

        return PurchaseOrderStatusView


class PurchaseOrderTrackingViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.PurchaseOrderTrackingView"

    def view_replacement(self):
        class PurchaseOrderTrackingView(self.target_class):
            @extend_schema(
                operation_id="admin_purchase_order_tracking",
                tags=[TAG],
                summary="Set the supplier shipment tracking",
                description=(
                    "When the purchase order ships to the customer and has their email, "
                    "the customer is emailed the tracking."
                ),
                parameters=[PO_ID],
                request=PurchaseOrderTrackingRequestSerializer,
                responses={
                    200: OpenApiResponse(PurchaseOrderTrackingResponseSerializer),
                    400: ERR,
                    403: ERR,
                    404: ERR,
                    409: ERR,
                },
            )
            def put(self, request, po_id):
                return super().put(request, po_id)

        return PurchaseOrderTrackingView


class PurchaseOrderPdfViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.PurchaseOrderPdfView"

    def view_replacement(self):
        class PurchaseOrderPdfView(self.target_class):
            @extend_schema(
                operation_id="admin_purchase_order_pdf",
                tags=[TAG],
                summary="Download the purchase order PDF",
                parameters=[PO_ID],
                responses={
                    (200, "application/pdf"): OpenApiResponse(OpenApiTypes.BINARY),
                    403: ERR,
                    404: ERR,
                    502: ERR,
                },
            )
            def get(self, request, po_id):
                return super().get(request, po_id)

        return PurchaseOrderPdfView


class SupplierListCreateViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.SupplierListCreateView"

    def view_replacement(self):
        class SupplierListCreateView(self.target_class):
            @extend_schema(
                operation_id="admin_suppliers_list",
                tags=[SUPPLIER_TAG],
                summary="List saved suppliers by name",
                responses={200: SupplierSerializer(many=True), 403: ERR},
            )
            def get(self, request):
                return super().get(request)

            @extend_schema(
                operation_id="admin_suppliers_create",
                tags=[SUPPLIER_TAG],
                summary="Save a supplier",
                request=SupplierWriteSerializer,
                responses={201: SUPPLIER, 400: ERR, 403: ERR, 409: ERR},
            )
            def post(self, request):
                return super().post(request)

        return SupplierListCreateView


class SupplierDetailViewExtension(OpenApiViewExtension):
    target_class = f"{VIEWS}.SupplierDetailView"

    def view_replacement(self):
        class SupplierDetailView(self.target_class):
            @extend_schema(
                operation_id="admin_supplier_update",
                tags=[SUPPLIER_TAG],
                summary="Edit a supplier",
                parameters=[SUPPLIER_ID],
                request=SupplierWriteSerializer,
                responses={200: SUPPLIER, 400: ERR, 403: ERR, 404: ERR, 409: ERR},
            )
            def put(self, request, supplier_id):
                return super().put(request, supplier_id)

            @extend_schema(
                operation_id="admin_supplier_delete",
                tags=[SUPPLIER_TAG],
                summary="Delete a supplier",
                description="Purchase orders keep their own copy of the supplier details.",
                parameters=[SUPPLIER_ID],
                responses={200: OpenApiResponse(OkResponseSerializer), 403: ERR, 404: ERR},
            )
            def delete(self, request, supplier_id):
                return super().delete(request, supplier_id)

        return SupplierDetailView
