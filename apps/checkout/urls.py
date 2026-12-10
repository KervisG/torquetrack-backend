from django.urls import path

from apps.checkout.views import (
    AdminOrderContentsView,
    AdminOrderDetailView,
    AdminOrderDuplicateView,
    AdminOrderFulfillmentView,
    AdminOrderNotesView,
    AdminOrderNoteView,
    AdminOrderPaymentLinkView,
    AdminOrderPricesView,
    AdminOrderRefundsView,
    AdminOrderShipmentView,
    AdminOrdersListView,
    AdminOrderTakePaymentView,
    AuthorizeNetWebhookView,
    CheckoutView,
    PaymentPageView,
)

urlpatterns = [
    path("checkout/", CheckoutView.as_view(), name="checkout"),
    path(
        "webhooks/authorize-net/",
        AuthorizeNetWebhookView.as_view(),
        name="authorize-net-webhook",
    ),
    path("payments/<str:payment_id>/pay/", PaymentPageView.as_view(), name="payment-page"),
    path("admin/orders/", AdminOrdersListView.as_view(), name="admin-orders-list"),
    path(
        "admin/orders/<str:order_id>/",
        AdminOrderDetailView.as_view(),
        name="admin-order-detail",
    ),
    path(
        "admin/orders/<str:order_id>/contents/",
        AdminOrderContentsView.as_view(),
        name="admin-order-contents",
    ),
    path(
        "admin/orders/<str:order_id>/duplicate/",
        AdminOrderDuplicateView.as_view(),
        name="admin-order-duplicate",
    ),
    path(
        "admin/orders/<str:order_id>/fulfillment/",
        AdminOrderFulfillmentView.as_view(),
        name="admin-order-fulfillment",
    ),
    path(
        "admin/orders/<str:order_id>/fulfillment/shipments/<int:shipment_id>/",
        AdminOrderShipmentView.as_view(),
        name="admin-order-shipment",
    ),
    path(
        "admin/orders/<str:order_id>/notes/",
        AdminOrderNotesView.as_view(),
        name="admin-order-notes",
    ),
    path(
        "admin/orders/<str:order_id>/prices/",
        AdminOrderPricesView.as_view(),
        name="admin-order-prices",
    ),
    path(
        "admin/orders/<str:order_id>/notes/<str:note_id>/",
        AdminOrderNoteView.as_view(),
        name="admin-order-note",
    ),
    path(
        "admin/orders/<str:order_id>/payment-link/",
        AdminOrderPaymentLinkView.as_view(),
        name="admin-order-payment-link",
    ),
    path(
        "admin/orders/<str:order_id>/refunds/",
        AdminOrderRefundsView.as_view(),
        name="admin-order-refunds",
    ),
    path(
        "admin/orders/<str:order_id>/take-payment/",
        AdminOrderTakePaymentView.as_view(),
        name="admin-order-take-payment",
    ),
]
