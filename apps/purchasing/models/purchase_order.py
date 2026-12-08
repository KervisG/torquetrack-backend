"""Orden de compra a un proveedor. Sin precios: el proveedor cotiza aparte.
El proveedor es texto libre en cada orden; no hay catálogo de proveedores."""
from urllib.parse import quote

from django.db import models
from django.db.models.functions import Now
from django.utils import timezone

from apps.checkout.models.order import TRACKING_URL_TEMPLATES, Carrier


class PurchaseOrderStatus(models.TextChoices):
    DRAFT = "DRAFT"
    SENT = "SENT"
    RECEIVED = "RECEIVED"
    CANCELLED = "CANCELLED"


class ShipToType(models.TextChoices):
    WAREHOUSE = "WAREHOUSE"
    CUSTOMER = "CUSTOMER"


class PurchaseOrder(models.Model):
    id = models.TextField(primary_key=True)
    number = models.TextField(unique=True)
    status = models.TextField(
        choices=PurchaseOrderStatus,
        default=PurchaseOrderStatus.DRAFT,
        db_default=PurchaseOrderStatus.DRAFT,
    )
    supplier_name = models.TextField()
    supplier_email = models.TextField(blank=True, default="")
    supplier_phone = models.TextField(blank=True, default="")
    ship_to_type = models.TextField(choices=ShipToType, default=ShipToType.WAREHOUSE)
    # {name, company, address1, address2, city, state, zip, phone, email}
    ship_to = models.JSONField(default=dict)
    # Pedido de origen, si la orden se creó desde uno.
    order = models.ForeignKey(
        "checkout.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="purchase_orders",
    )
    notes = models.TextField(blank=True, default="")
    carrier = models.TextField(choices=Carrier, null=True, blank=True)
    tracking_number = models.TextField(null=True, blank=True)
    created_by = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now, db_default=Now())
    updated_at = models.DateTimeField(default=timezone.now, db_default=Now())
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "purchase_orders"
        ordering = ["-created_at"]
        permissions = [("manage_purchaseorder", "Can manage purchase orders")]

    def __str__(self) -> str:
        return self.number

    @property
    def tracking_url(self) -> str | None:
        template = TRACKING_URL_TEMPLATES.get(self.carrier)
        if template is None or not self.tracking_number:
            return None
        return template.format(quote(self.tracking_number, safe=""))


class PurchaseOrderItem(models.Model):
    purchase_order = models.ForeignKey(
        PurchaseOrder, on_delete=models.CASCADE, related_name="items"
    )
    position = models.PositiveIntegerField()
    part_number = models.TextField(blank=True, default="")
    title = models.TextField()
    quantity = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "purchase_order_items"
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(
                fields=["purchase_order", "position"], name="purchase_order_items_position"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1), name="purchase_order_items_quantity_positive"
            ),
        ]
