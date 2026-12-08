from django.urls import path

from apps.purchasing.views import (
    PurchaseOrderDetailView,
    PurchaseOrderListCreateView,
    PurchaseOrderPdfView,
    PurchaseOrderSendView,
    PurchaseOrderStatusView,
    PurchaseOrderSuggestionsView,
    PurchaseOrderTrackingView,
)

urlpatterns = [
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
