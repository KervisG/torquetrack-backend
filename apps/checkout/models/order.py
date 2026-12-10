from urllib.parse import quote

from django.db import models
from django.db.models.functions import Now
from django.utils import timezone

from apps.common.line_items import (
    DocumentTotals,
    LineItem,
    LineItemsMixin,
    line_item_constraints,
    total_constraints,
)


class OrderStatus(models.TextChoices):
    OPEN = "OPEN"
    PENDING_PAYMENT = "PENDING_PAYMENT"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class OrderPaymentStatus(models.TextChoices):
    """Resumen del cobro del pedido; lo reembolsado sigue contando como
    cobrado (`CHARGED_PAYMENT_STATUSES`)."""

    UNPAID = "UNPAID"
    PAID = "PAID"
    FAILED = "FAILED"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"


# Los casos de core y de devolución viven en `Order.data` (`coreCase`,
# `returnCase`), sin columna propia; los valores con espacio son el contrato
# del panel.
class CoreStatus(models.TextChoices):
    AWAITING_CORE = "AWAITING CORE"
    IN_TRANSIT = "IN TRANSIT"
    RECEIVED = "RECEIVED"
    INSPECTING = "INSPECTING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    REFUNDED = "REFUNDED"


class ReturnStatus(models.TextChoices):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    IN_TRANSIT = "IN TRANSIT"
    RECEIVED = "RECEIVED"
    INSPECTING = "INSPECTING"
    REFUNDED = "REFUNDED"
    REJECTED = "REJECTED"


class FulfillmentStatus(models.TextChoices):
    """Envío del pedido, separado de `Order.status`: avanzar el envío no cierra
    ni reabre el pedido. Las transiciones van solo hacia adelante
    (`FULFILLMENT_TRANSITIONS` en `services/fulfillment.py`)."""

    UNFULFILLED = "UNFULFILLED"
    PREPARING = "PREPARING"
    SHIPPED = "SHIPPED"
    DELIVERED = "DELIVERED"


class Carrier(models.TextChoices):
    DHL = "DHL", "DHL"
    UPS = "UPS", "UPS"
    FEDEX = "FEDEX", "FedEx"
    USPS = "USPS", "USPS"
    GOFO = "GOFO", "GoFo"
    OTHER = "OTHER", "Other"


# Páginas públicas de seguimiento de cada transportista. `OTHER` no tiene
# enlace: el cliente recibe solo el número de guía.
TRACKING_URL_TEMPLATES = {
    Carrier.DHL: "https://www.dhl.com/us-en/home/tracking.html?tracking-id={}&submit=1",
    Carrier.UPS: "https://www.ups.com/track?tracknum={}",
    Carrier.FEDEX: "https://www.fedex.com/fedextrack/?trknbr={}",
    Carrier.USPS: "https://tools.usps.com/go/TrackConfirmAction?tLabels={}",
    # GoFo no publica una URL de seguimiento estable: 17TRACK detecta la guía.
    Carrier.GOFO: "https://t.17track.net/en#nums={}",
}


class Order(LineItemsMixin, DocumentTotals):
    id = models.TextField(primary_key=True)
    number = models.TextField(unique=True)
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
    )
    status = models.TextField(
        choices=OrderStatus, default=OrderStatus.OPEN, db_default=OrderStatus.OPEN
    )
    payment_status = models.TextField(
        choices=OrderPaymentStatus,
        default=OrderPaymentStatus.UNPAID,
        db_default=OrderPaymentStatus.UNPAID,
    )
    fulfillment_status = models.TextField(
        choices=FulfillmentStatus,
        default=FulfillmentStatus.UNFULFILLED,
        db_default=FulfillmentStatus.UNFULFILLED,
    )
    # Fecha del primer paquete despachado; cada guía vive en `OrderShipment`.
    shipped_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    # Lo que no tiene columna; las líneas viven en `OrderItem` y `data` las suma.
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now, db_default=Now())
    updated_at = models.DateTimeField(default=timezone.now, db_default=Now())

    class Meta:
        db_table = "orders"
        constraints = total_constraints("orders")
        permissions = [
            ("change_status", "Can change order status"),
            ("cancel_order", "Can cancel orders"),
            ("manage_cores", "Can manage cores"),
            ("manage_returns", "Can manage returns"),
            ("manage_notes", "Can manage order notes"),
        ]

    def __str__(self) -> str:
        return self.number

    def fulfillment_summary(self) -> dict:
        """Campos del envío para el JSON. Vive en el modelo porque lo
        serializan el panel (`checkout`) y el portal del cliente
        (`customers`), y `customers` llega al pedido por `customer.orders` sin
        poder importar `checkout`. Las listas hacen `prefetch_related("shipments")`."""
        return {
            "fulfillmentStatus": self.fulfillment_status,
            "shipments": [shipment.serialize() for shipment in self.shipments.all()],
            "shippedAt": self.shipped_at,
            "deliveredAt": self.delivered_at,
        }


def tracking_url(carrier: str, tracking_number: str) -> str | None:
    template = TRACKING_URL_TEMPLATES.get(carrier)
    if template is None or not tracking_number:
        return None
    return template.format(quote(tracking_number, safe=""))


class OrderShipment(models.Model):
    """Un paquete despachado de un pedido: su guía con su transportista. Un
    pedido puede salir en varios paquetes y cada uno con un transportista
    distinto."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="shipments")
    carrier = models.TextField(choices=Carrier)
    tracking_number = models.TextField()
    shipped_at = models.DateTimeField(default=timezone.now, db_default=Now())

    class Meta:
        db_table = "order_shipments"
        ordering = ["shipped_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["order", "carrier", "tracking_number"],
                name="order_shipments_tracking",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.carrier} {self.tracking_number}"

    @property
    def tracking_url(self) -> str | None:
        return tracking_url(self.carrier, self.tracking_number)

    def serialize(self) -> dict:
        return {
            "id": self.pk,
            "carrier": self.carrier,
            "trackingNumber": self.tracking_number,
            "trackingUrl": self.tracking_url,
            "shippedAt": self.shipped_at,
        }


class OrderItem(LineItem):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")

    class Meta(LineItem.Meta):
        db_table = "order_items"
        constraints = [
            models.UniqueConstraint(fields=["order", "position"], name="order_items_position"),
            *line_item_constraints("order_items"),
        ]
