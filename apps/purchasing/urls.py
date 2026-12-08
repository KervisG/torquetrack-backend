from django.urls import path

from apps.purchasing.views import (
    PurchaseOrderDetailView,
    PurchaseOrderListCreateView,
    PurchaseOrderPdfView,
    PurchaseOrderSendView,
    PurchaseOrderStatusView,
    PurchaseOrderSuggestionsView,
    PurchaseOrderTrackingView,
    SupplierDetailView,
    SupplierListCreateView,
)

urlpatterns = [
    path("admin/suppliers/", SupplierListCreateView.as_view(), name="admin-suppliers"),
    path(
        "admin/suppliers/<str:supplier_id>/",
        SupplierDetailView.as_view(),
        name="admin-supplier",
    ),
    path(
        "admin/purchase-orders/",
        PurchaseOrderListCreateView.as_view(),
        name="admin-purchase-orders",
    ),
    path(
        "admin/purchase-orders/suggestions/",
        PurchaseOrderSuggestionsView.as_view(),
        name="admin-purchase-order-suggestions",
    ),
    path(
        "admin/purchase-orders/<str:po_id>/",
        PurchaseOrderDetailView.as_view(),
        name="admin-purchase-order",
    ),
    path(
        "admin/purchase-orders/<str:po_id>/send/",
        PurchaseOrderSendView.as_view(),
        name="admin-purchase-order-send",
    ),
    path(
        "admin/purchase-orders/<str:po_id>/status/",
        PurchaseOrderStatusView.as_view(),
        name="admin-purchase-order-status",
    ),
    path(
        "admin/purchase-orders/<str:po_id>/tracking/",
        PurchaseOrderTrackingView.as_view(),
        name="admin-purchase-order-tracking",
    ),
    path(
        "admin/purchase-orders/<str:po_id>/pdf/",
        PurchaseOrderPdfView.as_view(),
        name="admin-purchase-order-pdf",
    ),
]
