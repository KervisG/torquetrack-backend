"""Proveedor guardado para elegirlo al armar una orden de compra. La orden
copia sus datos al crearse: editar o borrar el proveedor no cambia órdenes
ya hechas."""
from django.db import models
from django.db.models.functions import Lower, Now
from django.utils import timezone


class Supplier(models.Model):
    id = models.TextField(primary_key=True)
    name = models.TextField()
    email = models.TextField(blank=True, default="")
    phone = models.TextField(blank=True, default="")
    contact_name = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now, db_default=Now())
    updated_at = models.DateTimeField(default=timezone.now, db_default=Now())

    class Meta:
        db_table = "suppliers"
        ordering = [Lower("name")]
        constraints = [models.UniqueConstraint(Lower("name"), name="suppliers_name_unique")]

    def __str__(self) -> str:
        return self.name
