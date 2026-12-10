"""Extensiones de drf-spectacular de `apps.checkout`: reemplazan la view por
una subclase con `@extend_schema` solo al generar el esquema."""
from drf_spectacular.extensions import OpenApiViewExtension
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema

from apps.checkout.docs import examples as ex
from apps.checkout.docs.schemas import (
    CheckoutRequestSerializer,
    CheckoutResponseSerializer,
    DuplicatedOrderSerializer,
    FulfillmentRequestSerializer,
    FulfillmentSerializer,
    OrderNoteRequestSerializer,
    OrderNoteResponseSerializer,
    OrderPatchSerializer,
    OrderPricesRequestSerializer,
    OrderPricesResponseSerializer,
    OrderSummarySerializer,
    PaymentLinkSerializer,
    RefundRequestSerializer,
    RefundSerializer,
    WebhookAckSerializer,
)
from apps.roles.docs.schemas import ErrorResponseSerializer, OkResponseSerializer

ADMIN_ORDERS_TAG = "admin: orders"


class AdminOrderRefundsViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderRefundsView"

    def view_replacement(self):
        class AdminOrderRefundsView(self.target_class):
            @extend_schema(
                operation_id="admin_order_refund_create",
                tags=[ADMIN_ORDERS_TAG],
                summary="Refund an order",
                description=(
                    "Requires `payments.refund`. Refunds the Authorize.net charge that paid "
                    "the order, only while `paymentStatus` is `PAID` or "
                    "`PARTIALLY_REFUNDED`.\n\n"
                    "- Without `amount` it refunds the remaining balance: the charged "
                    "amount minus `PENDING` and `SUCCEEDED` refunds.\n"
                    "- An unsettled charge (usually the first 24 hours) can only be voided "
                    "for the full amount; a partial amount answers 409.\n"
                    "- The refund row is saved before calling Authorize.net and its id is "
                    "sent as the refund `invoiceNumber`.\n"
                    "- A succeeded refund moves the order to `PARTIALLY_REFUNDED` or "
                    "`REFUNDED`; `status` is not changed.\n"
                    "- Logs `REFUND_CREATED` or `REFUND_FAILED` in the activity log.\n"
                    "- `providerRefundId` is returned only with `payments.transaction_id`."
                ),
                parameters=[
                    OpenApiParameter(
                        "order_id", str, OpenApiParameter.PATH, description="Order id."
                    )
                ],
                request=RefundRequestSerializer,
                examples=[ex.REFUND_REQUEST],
                responses={
                    201: OpenApiResponse(RefundSerializer, examples=[ex.REFUND_CREATED]),
                    400: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[
                            ex.INVALID_AMOUNT,
                            ex.AMOUNT_OVER_BALANCE,
                            ex.REASON_NOT_TEXT,
                            ex.REASON_TOO_LONG,
                        ],
                    ),
                    403: OpenApiResponse(
                        ErrorResponseSerializer,
                        description="No staff session, missing `payments.refund`, or CSRF.",
                    ),
                    404: OpenApiResponse(ErrorResponseSerializer, examples=[ex.ORDER_NOT_FOUND]),
                    409: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[
                            ex.NOT_PAID,
                            ex.NO_CARD_CHARGE,
                            ex.NO_BALANCE,
                            ex.PARTIAL_BEFORE_SETTLEMENT,
                            ex.NOT_REFUNDABLE_NOW,
                        ],
                    ),
                    502: OpenApiResponse(
                        ErrorResponseSerializer,
                        description=(
                            "Authorize.net declined or did not answer; details are in the logs."
                        ),
                        examples=[ex.PROVIDER_FAILED, ex.PROVIDER_DECLINED],
                    ),
                },
            )
            def post(self, request, order_id):
                return super().post(request, order_id)

        return AdminOrderRefundsView


class AdminOrderFulfillmentViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderFulfillmentView"

    def view_replacement(self):
        class AdminOrderFulfillmentView(self.target_class):
            @extend_schema(
                operation_id="admin_order_fulfillment_update",
                tags=[ADMIN_ORDERS_TAG],
                summary="Update an order's fulfillment",
                description=(
                    "Requires `orders.status`. Moves the shipment of a paid order forward; "
                    "`status` (the order status) is not changed.\n\n"
                    "- Only orders whose `paymentStatus` is `PAID` or `PARTIALLY_REFUNDED` "
                    "and that are not `CANCELLED` or `REJECTED`.\n"
                    "- Forward only: `UNFULFILLED -> PREPARING -> SHIPPED -> DELIVERED`, and "
                    "`UNFULFILLED -> SHIPPED` is allowed.\n"
                    "- `SHIPPED` requires `carrier` and `trackingNumber` and adds a package to "
                    "`shipments`; the first one sets `shippedAt`. Sending `SHIPPED` again "
                    "adds another package, each with its own carrier; repeating a carrier "
                    "and tracking number already on the order is a 409.\n"
                    "- `DELIVERED` requires the order to be `SHIPPED` and sets `deliveredAt`.\n"
                    "- Each package emails the customer 'Your TorqueTrack order <number> has "
                    "shipped' with that package's carrier tracking link, sent in the "
                    "background.\n"
                    "- Logs `FULFILLMENT_UPDATED` in the activity log."
                ),
                parameters=[
                    OpenApiParameter(
                        "order_id", str, OpenApiParameter.PATH, description="Order id."
                    )
                ],
                request=FulfillmentRequestSerializer,
                examples=[ex.FULFILLMENT_SHIP_REQUEST, ex.FULFILLMENT_PREPARING_REQUEST],
                responses={
                    200: OpenApiResponse(
                        FulfillmentSerializer, examples=[ex.FULFILLMENT_SHIPPED]
                    ),
                    400: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[
                            ex.INVALID_FULFILLMENT_STATUS,
                            ex.INVALID_CARRIER,
                            ex.TRACKING_REQUIRED,
                            ex.INVALID_TRACKING,
                            ex.SHIPMENT_FIELDS_NOT_ALLOWED,
                        ],
                    ),
                    403: OpenApiResponse(
                        ErrorResponseSerializer,
                        description="No staff session, missing `orders.status`, or CSRF.",
                    ),
                    404: OpenApiResponse(ErrorResponseSerializer, examples=[ex.ORDER_NOT_FOUND]),
                    409: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[
                            ex.FULFILLMENT_NOT_PAID,
                            ex.FULFILLMENT_CLOSED,
                            ex.FULFILLMENT_BACKWARDS,
                            ex.FULFILLMENT_ALREADY,
                            ex.FULFILLMENT_SAME_TRACKING,
                        ],
                    ),
                },
            )
            def post(self, request, order_id):
                return super().post(request, order_id)

        return AdminOrderFulfillmentView


class AdminOrderShipmentViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderShipmentView"

    def view_replacement(self):
        class AdminOrderShipmentView(self.target_class):
            @extend_schema(
                operation_id="admin_order_shipment_remove",
                tags=[ADMIN_ORDERS_TAG],
                summary="Remove a tracking number from an order",
                description=(
                    "Requires `orders.status`. Removes a mistyped package from `shipments`; "
                    "to fix one, add the right tracking number and remove the wrong one.\n\n"
                    "- Only while the order is `SHIPPED`, and never its last package.\n"
                    "- No email is sent.\n"
                    "- Logs `FULFILLMENT_TRACKING_REMOVED` in the activity log."
                ),
                parameters=[
                    OpenApiParameter(
                        "order_id", str, OpenApiParameter.PATH, description="Order id."
                    ),
                    OpenApiParameter(
                        "shipment_id", int, OpenApiParameter.PATH, description="Package id."
                    ),
                ],
                request=None,
                responses={
                    200: OpenApiResponse(FulfillmentSerializer),
                    403: OpenApiResponse(
                        ErrorResponseSerializer,
                        description="No staff session, missing `orders.status`, or CSRF.",
                    ),
                    404: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[ex.ORDER_NOT_FOUND, ex.SHIPMENT_NOT_FOUND],
                    ),
                    409: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[
                            ex.REMOVE_NOT_SHIPPED,
                            ex.LAST_SHIPMENT,
                            ex.FULFILLMENT_NOT_PAID,
                            ex.FULFILLMENT_CLOSED,
                        ],
                    ),
                },
            )
            def delete(self, request, order_id, shipment_id):
                return super().delete(request, order_id, shipment_id)

        return AdminOrderShipmentView


class AdminOrdersListViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrdersListView"

    def view_replacement(self):
        class AdminOrdersListView(self.target_class):
            @extend_schema(
                operation_id="admin_orders_list",
                tags=[ADMIN_ORDERS_TAG],
                summary="List orders",
                description=(
                    "Requires `orders.view`. Payment provider ids appear only with "
                    "`payments.transaction_id`."
                ),
                parameters=[
                    OpenApiParameter(
                        "date",
                        str,
                        OpenApiParameter.QUERY,
                        enum=["today"],
                        description=(
                            "`today` keeps only orders created today in the store time "
                            "zone (`STORE_TIME_ZONE`), the same day as `salesToday`."
                        ),
                    )
                ],
                responses={
                    200: OpenApiResponse(OrderSummarySerializer(many=True)),
                    400: OpenApiResponse(ErrorResponseSerializer),
                    401: OpenApiResponse(ErrorResponseSerializer),
                    403: OpenApiResponse(ErrorResponseSerializer),
                },
            )
            def get(self, request):
                return super().get(request)

        return AdminOrdersListView


class AdminOrderDetailViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderDetailView"

    def view_replacement(self):
        class AdminOrderDetailView(self.target_class):
            @extend_schema(
                operation_id="admin_order_update",
                tags=[ADMIN_ORDERS_TAG],
                summary="Update an order",
                description=(
                    "Staff session required. `status` needs `orders.status`, except "
                    "`CANCELLED`, which needs `orders.cancel`. `shippingMethod` "
                    "needs `orders.status`. An illegal status jump is 409."
                ),
                parameters=[OpenApiParameter("order_id", str, OpenApiParameter.PATH)],
                request=OrderPatchSerializer,
                responses={
                    200: OpenApiResponse(OrderSummarySerializer),
                    400: OpenApiResponse(ErrorResponseSerializer),
                    401: OpenApiResponse(ErrorResponseSerializer),
                    403: OpenApiResponse(ErrorResponseSerializer),
                    404: OpenApiResponse(ErrorResponseSerializer),
                    409: OpenApiResponse(ErrorResponseSerializer),
                },
            )
            def patch(self, request, order_id):
                return super().patch(request, order_id)

            @extend_schema(
                operation_id="admin_order_delete",
                tags=[ADMIN_ORDERS_TAG],
                summary="Delete an order",
                description="Requires `orders.cancel`.",
                parameters=[OpenApiParameter("order_id", str, OpenApiParameter.PATH)],
                responses={
                    200: OpenApiResponse(OrderSummarySerializer),
                    401: OpenApiResponse(ErrorResponseSerializer),
                    403: OpenApiResponse(ErrorResponseSerializer),
                    404: OpenApiResponse(ErrorResponseSerializer),
                },
            )
            def delete(self, request, order_id):
                return super().delete(request, order_id)

        return AdminOrderDetailView


class AdminOrderPaymentLinkViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderPaymentLinkView"

    def view_replacement(self):
        class AdminOrderPaymentLinkView(self.target_class):
            @extend_schema(
                operation_id="admin_order_payment_link",
                tags=[ADMIN_ORDERS_TAG],
                summary="Email a payment link",
                description="Requires `payments.take`.",
                parameters=[OpenApiParameter("order_id", str, OpenApiParameter.PATH)],
                request=None,
                responses={
                    200: OpenApiResponse(PaymentLinkSerializer),
                    403: OpenApiResponse(ErrorResponseSerializer),
                    404: OpenApiResponse(ErrorResponseSerializer),
                    409: OpenApiResponse(ErrorResponseSerializer),
                    503: OpenApiResponse(ErrorResponseSerializer),
                },
            )
            def post(self, request, order_id):
                return super().post(request, order_id)

        return AdminOrderPaymentLinkView


class AdminOrderDuplicateViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderDuplicateView"

    def view_replacement(self):
        class AdminOrderDuplicateView(self.target_class):
            @extend_schema(
                operation_id="admin_order_duplicate",
                tags=[ADMIN_ORDERS_TAG],
                summary="Duplicate an order",
                description=(
                    "Requires `orders.status`. Creates a new `OPEN`, `UNPAID` order with a new "
                    "number and the customer, vehicle, items, shipping and totals of the "
                    "original. Works with any order, including cancelled or refunded ones; the "
                    "original does not change. Payments, refunds, core and return cases and "
                    "internal notes are not copied. The new order stores `duplicatedFrom` and "
                    "logs `ORDER_DUPLICATED`."
                ),
                parameters=[OpenApiParameter("order_id", str, OpenApiParameter.PATH)],
                request=None,
                responses={
                    201: OpenApiResponse(DuplicatedOrderSerializer),
                    403: OpenApiResponse(ErrorResponseSerializer),
                    404: OpenApiResponse(ErrorResponseSerializer),
                },
            )
            def post(self, request, order_id):
                return super().post(request, order_id)

        return AdminOrderDuplicateView


class AdminOrderTakePaymentViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderTakePaymentView"

    def view_replacement(self):
        class AdminOrderTakePaymentView(self.target_class):
            @extend_schema(
                operation_id="admin_order_take_payment",
                tags=[ADMIN_ORDERS_TAG],
                summary="Take payment",
                description="Requires `payments.take`.",
                parameters=[OpenApiParameter("order_id", str, OpenApiParameter.PATH)],
                request=None,
                responses={
                    200: OpenApiResponse(PaymentLinkSerializer),
                    403: OpenApiResponse(ErrorResponseSerializer),
                    404: OpenApiResponse(ErrorResponseSerializer),
                    409: OpenApiResponse(ErrorResponseSerializer),
                    503: OpenApiResponse(ErrorResponseSerializer),
                },
            )
            def post(self, request, order_id):
                return super().post(request, order_id)

        return AdminOrderTakePaymentView


class CheckoutViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.storefront.CheckoutView"

    def view_replacement(self):
        class CheckoutView(self.target_class):
            @extend_schema(
                operation_id="checkout_start",
                tags=["storefront"],
                summary="Start checkout",
                description=(
                    "Public. Creates a pending order and a pending payment; `url` opens the "
                    "Authorize.net hosted payment form. "
                    "`vehicle` is optional; when it carries a `vin`, the VIN must have "
                    "17 valid characters and the cart must pass the fitment check.\n\n"
                    "`customer.state` is required and must be the 2-letter code of a US "
                    "state, DC or inhabited territory; `customer.zip` is required (5 digits "
                    "or ZIP+4). Either problem answers 400 and creates no order."
                ),
                auth=[],
                request=CheckoutRequestSerializer,
                responses={
                    200: OpenApiResponse(CheckoutResponseSerializer),
                    400: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[
                            ex.SHIPPING_STATE_MISSING,
                            ex.SHIPPING_STATE_INVALID,
                            ex.SHIPPING_ZIP_INVALID,
                            ex.SHIPPING_ZIP_UNKNOWN,
                            ex.SHIPPING_ZIP_MISMATCH,
                        ],
                    ),
                    503: OpenApiResponse(ErrorResponseSerializer),
                },
            )
            def post(self, request):
                return super().post(request)

        return CheckoutView


class AuthorizeNetWebhookViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.webhooks.AuthorizeNetWebhookView"

    def view_replacement(self):
        class AuthorizeNetWebhookView(self.target_class):
            @extend_schema(
                operation_id="authorize_net_webhook",
                tags=["webhooks"],
                summary="Authorize.net webhook",
                description=(
                    "`X-ANET-Signature` (HMAC-SHA512 with the Signature Key) required. "
                    "Not a browser route. Answers 503 when the transaction cannot be "
                    "read back, so Authorize.net retries."
                ),
                auth=[],
                request=None,
                responses={
                    200: OpenApiResponse(WebhookAckSerializer),
                    400: OpenApiResponse(ErrorResponseSerializer),
                    503: OpenApiResponse(ErrorResponseSerializer),
                },
            )
            def post(self, request):
                return super().post(request)

        return AuthorizeNetWebhookView


class PaymentPageViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.payment_page.PaymentPageView"

    def view_replacement(self):
        class PaymentPageView(self.target_class):
            @extend_schema(
                operation_id="payment_page",
                tags=["storefront"],
                summary="Open the hosted payment form",
                description=(
                    "Public browser route, returns HTML. While the payment is `PENDING` it "
                    "first asks for the card type (credit adds a 3% fee, debit must be "
                    "confirmed), then requests a fresh Authorize.net form token and "
                    "auto-posts it to the hosted payment form. A paid payment redirects to "
                    "`/checkout-success`; an unknown one answers 404 and a cancelled or "
                    "expired one 410."
                ),
                auth=[],
                parameters=[
                    OpenApiParameter(
                        "payment_id", str, OpenApiParameter.PATH, description="Payment id."
                    )
                ],
                responses={
                    (200, "text/html"): OpenApiResponse(description="Auto-submitting form."),
                    (302, "text/html"): OpenApiResponse(description="Already paid."),
                    (404, "text/html"): OpenApiResponse(description="Unknown payment."),
                    (410, "text/html"): OpenApiResponse(description="Payment no longer open."),
                    (502, "text/html"): OpenApiResponse(description="Authorize.net failed."),
                },
            )
            def get(self, request, payment_id):
                return super().get(request, payment_id)

            @extend_schema(
                operation_id="payment_page_card_choice",
                tags=["storefront"],
                summary="Choose credit or debit before paying",
                description=(
                    "HTML form post with Django CSRF: `cardType` (`CREDIT` or `DEBIT`) and "
                    "`debitConfirmed=1` for debit. Recomputes the order totals and the "
                    "payment amount, then redirects (303) back to the payment page."
                ),
                auth=[],
                request=None,
                responses={
                    (303, "text/html"): OpenApiResponse(description="Card type saved."),
                    (400, "text/html"): OpenApiResponse(description="Invalid choice."),
                    (403, "text/html"): OpenApiResponse(description="CSRF check failed."),
                    (410, "text/html"): OpenApiResponse(description="Payment no longer open."),
                },
            )
            def post(self, request, payment_id):
                return super().post(request, payment_id)

        return PaymentPageView


class AdminOrderNotesViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderNotesView"

    def view_replacement(self):
        class AdminOrderNotesView(self.target_class):
            @extend_schema(
                operation_id="admin_order_note_create",
                tags=[ADMIN_ORDERS_TAG],
                summary="Add an internal note to an order",
                description=(
                    "Requires `orders.status`. Appends a staff-only note (where the part "
                    "was ordered, verifications, follow-up) to the order.\n\n"
                    "- Notes keep the author email and timestamp; only `order_notes.manage` "
                    "can edit or delete them.\n"
                    "- They are returned as `internalNotes` by the admin orders list and "
                    "never by the customer portal.\n"
                    "- Logs `ORDER_NOTE_ADDED` in the activity log."
                ),
                parameters=[
                    OpenApiParameter(
                        "order_id", str, OpenApiParameter.PATH, description="Order id."
                    )
                ],
                request=OrderNoteRequestSerializer,
                examples=[ex.ORDER_NOTE_REQUEST],
                responses={
                    201: OpenApiResponse(
                        OrderNoteResponseSerializer, examples=[ex.ORDER_NOTE_CREATED]
                    ),
                    400: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[ex.NOTE_REQUIRED, ex.NOTE_TOO_LONG],
                    ),
                    403: OpenApiResponse(
                        ErrorResponseSerializer,
                        description="No staff session, missing `orders.status`, or CSRF.",
                    ),
                    404: OpenApiResponse(ErrorResponseSerializer, examples=[ex.ORDER_NOT_FOUND]),
                },
            )
            def post(self, request, order_id):
                return super().post(request, order_id)

        return AdminOrderNotesView


class AdminOrderNoteViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderNoteView"

    def view_replacement(self):
        path_params = [
            OpenApiParameter("order_id", str, OpenApiParameter.PATH, description="Order id."),
            OpenApiParameter("note_id", str, OpenApiParameter.PATH, description="Note id."),
        ]
        forbidden = OpenApiResponse(
            ErrorResponseSerializer,
            description="No staff session, missing `order_notes.manage`, or CSRF.",
        )
        not_found = OpenApiResponse(
            ErrorResponseSerializer, description="`Order not found` or `Note not found`."
        )

        class AdminOrderNoteView(self.target_class):
            @extend_schema(
                operation_id="admin_order_note_update",
                tags=[ADMIN_ORDERS_TAG],
                summary="Edit an internal note",
                description=(
                    "Requires `order_notes.manage`. Replaces the note text; the author and "
                    "date stay and `editedBy`/`editedAt` are added. Logs "
                    "`ORDER_NOTE_EDITED` with the previous text."
                ),
                parameters=path_params,
                request=OrderNoteRequestSerializer,
                examples=[ex.ORDER_NOTE_REQUEST],
                responses={
                    200: OrderNoteResponseSerializer,
                    400: OpenApiResponse(
                        ErrorResponseSerializer,
                        examples=[ex.NOTE_REQUIRED, ex.NOTE_TOO_LONG],
                    ),
                    403: forbidden,
                    404: not_found,
                },
            )
            def patch(self, request, order_id, note_id):
                return super().patch(request, order_id, note_id)

            @extend_schema(
                operation_id="admin_order_note_delete",
                tags=[ADMIN_ORDERS_TAG],
                summary="Delete an internal note",
                description=(
                    "Requires `order_notes.manage`. Logs `ORDER_NOTE_DELETED` with the "
                    "deleted text and its author."
                ),
                parameters=path_params,
                request=None,
                responses={200: OkResponseSerializer, 403: forbidden, 404: not_found},
            )
            def delete(self, request, order_id, note_id):
                return super().delete(request, order_id, note_id)

        return AdminOrderNoteView


class AdminOrderPricesViewExtension(OpenApiViewExtension):
    target_class = "apps.checkout.views.admin.AdminOrderPricesView"

    def view_replacement(self):
        class AdminOrderPricesView(self.target_class):
            @extend_schema(
                operation_id="admin_order_prices_update",
                tags=[ADMIN_ORDERS_TAG],
                summary="Change prices and part numbers of a processing order",
                description=(
                    "Requires `orders.status`. Only for unpaid, unshipped orders in "
                    "`PROCESSING`. Lines, quantities, customer and address stay as they are "
                    "(duplicate the order to change those). The saved tax is kept, not "
                    "recalculated; the 3% credit card fee is recalculated. Cancels open "
                    "payment links and logs `ORDER_PRICES_EDITED`."
                ),
                parameters=[
                    OpenApiParameter(
                        "order_id", str, OpenApiParameter.PATH, description="Order id."
                    )
                ],
                request=OrderPricesRequestSerializer,
                responses={
                    200: OrderPricesResponseSerializer,
                    400: OpenApiResponse(ErrorResponseSerializer, description="Invalid lines."),
                    403: OpenApiResponse(
                        ErrorResponseSerializer,
                        description="No staff session, missing `orders.status`, or CSRF.",
                    ),
                    404: OpenApiResponse(ErrorResponseSerializer, examples=[ex.ORDER_NOT_FOUND]),
                    409: OpenApiResponse(
                        ErrorResponseSerializer, description="Order is not in an editable state."
                    ),
                },
            )
            def put(self, request, order_id):
                return super().put(request, order_id)

        return AdminOrderPricesView
