"""Impuesto de un documento del panel (cotización o pedido sin cobrar): lo
calcula el servidor al guardar.

El editor no fija el impuesto. `upsert_admin_quote` y `edit_admin_order` lo
recalculan con `estimate_tax_for_customer` sobre las líneas repreciadas y la
dirección de envío del documento (`shippingAddress`), así el pedido hereda un
impuesto que el staff no pudo bajar. La única excepción es un override
explícito (`taxOverride`), que exige `tax_exemptions.review` y queda en la
bitácora. Vive en `tax` porque lo usan `quotes` y `checkout`, y `checkout` no
puede importar `quotes`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from apps.common.numbers import ZERO, money, money_decimal
from apps.common.us_addresses import (
    INVALID_SHIPPING_STATE,
    INVALID_SHIPPING_ZIP,
    is_valid_zip,
    normalize_state_code,
    shipping_zip_error,
)
from apps.tax.services.sales_tax import estimate_tax_for_customer, is_tax_exempt

# El mismo permiso que revisa los certificados de exención: quien puede
# eximir a un cliente es quien puede fijar su impuesto a mano.
TAX_OVERRIDE_PERMISSION = "tax_exemptions.review"
TAX_OVERRIDE_FORBIDDEN = "Overriding tax requires tax_exemptions.review"
TAX_ADDRESS_REQUIRED = "Shipping state and ZIP are required to calculate tax"
INVALID_SHIPPING_ADDRESS = "Shipping address must be an object with text fields"
SHIPPING_FIELD_TOO_LONG = "Shipping address fields must be 200 characters or fewer"
INVALID_TAX_OVERRIDE = "Tax override must be an object with amount and reason"
INVALID_TAX_OVERRIDE_AMOUNT = "Tax override amount must be 0 or more"
TAX_OVERRIDE_REASON_REQUIRED = "Tax override reason is required"
TAX_OVERRIDE_REASON_TOO_LONG = "Tax override reason must be 500 characters or fewer"
EXEMPT_TAX_OVERRIDE = "Tax-exempt customers cannot have a tax override"

SHIPPING_ADDRESS_FIELDS = ("address1", "city", "state", "zip")
MAX_ADDRESS_FIELD_LENGTH = 200
MAX_OVERRIDE_REASON_LENGTH = 500
# `field` de los rechazos del override: el editor lo muestra en un solo bloque.
TAX_OVERRIDE_FIELD = "tax_override"

# Claves de `Quote.data` que escribe este módulo. El body no puede traerlas:
# se descartan y se vuelven a escribir con lo que decidió el servidor.
QUOTE_TAX_KEYS = (
    "tax",
    "taxExempt",
    "exempt",
    "taxSource",
    "taxRate",
    "taxProvider",
    "taxDescription",
    "taxOverride",
    "shippingAddress",
)


class QuoteTaxError(Exception):
    """Rechazo con el mensaje para el panel; `upsert_admin_quote` lo traduce a
    `{"error", "field"}`. `field` es el input del editor que hay que corregir
    (snake_case), o `None` si el rechazo no es de un campo."""

    def __init__(self, message: str, status: int = 400, field: str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.field = field


@dataclass(frozen=True)
class QuoteTax:
    amount: Decimal
    # Lo que se guarda en `Quote.data` junto a los totales.
    fields: dict


def parse_shipping_address(raw) -> dict:
    """Las cuatro claves siempre presentes (vacías si faltan). Un ZIP como
    número perdería los ceros a la izquierda, así que solo se acepta texto."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise QuoteTaxError(INVALID_SHIPPING_ADDRESS, field="shipping_address")
    address = {}
    for field in SHIPPING_ADDRESS_FIELDS:
        value = raw.get(field)
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise QuoteTaxError(INVALID_SHIPPING_ADDRESS, field=f"shipping_{field}")
        value = value.strip()
        if len(value) > MAX_ADDRESS_FIELD_LENGTH:
            raise QuoteTaxError(SHIPPING_FIELD_TOO_LONG, field=f"shipping_{field}")
        address[field] = value
    # Vacío se permite aquí: `resolve_quote_tax` decide si hace falta (un
    # cliente exento o un borrador sin montos no la necesitan).
    if address["state"]:
        address["state"] = normalize_state_code(address["state"]) or ""
        if not address["state"]:
            raise QuoteTaxError(INVALID_SHIPPING_STATE, field="shipping_state")
    if address["zip"] and not is_valid_zip(address["zip"]):
        raise QuoteTaxError(INVALID_SHIPPING_ZIP, field="shipping_zip")
    if address["state"] and address["zip"]:
        zip_error = shipping_zip_error(address["zip"], address["state"])
        if zip_error:
            raise QuoteTaxError(zip_error, field="shipping_zip")
    return address


def _parse_override(raw) -> tuple[Decimal, str]:
    if not isinstance(raw, dict):
        raise QuoteTaxError(INVALID_TAX_OVERRIDE, field=TAX_OVERRIDE_FIELD)
    amount = raw.get("amount")
    # `bool` es subclase de `int`: `true` no es un monto.
    if (
        isinstance(amount, bool)
        or not isinstance(amount, int | float)
        or not math.isfinite(amount)
        or amount < 0
    ):
        raise QuoteTaxError(INVALID_TAX_OVERRIDE_AMOUNT, field=TAX_OVERRIDE_FIELD)
    reason = raw.get("reason")
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason:
        raise QuoteTaxError(TAX_OVERRIDE_REASON_REQUIRED, field=TAX_OVERRIDE_FIELD)
    if len(reason) > MAX_OVERRIDE_REASON_LENGTH:
        raise QuoteTaxError(TAX_OVERRIDE_REASON_TOO_LONG, field=TAX_OVERRIDE_FIELD)
    return money_decimal(amount), reason


def resolve_quote_tax(
    *,
    customer,
    address: dict,
    subtotal: Decimal,
    core: Decimal,
    shipping,
    override,
    can_override: bool,
    actor_email: str,
    now,
) -> QuoteTax:
    """Decide el impuesto que se guarda. El permiso se mira antes que el
    contenido del override: sin `tax_exemptions.review` la respuesta es 403
    aunque el override venga mal formado."""
    exempt = is_tax_exempt(customer)
    if override is not None:
        if not can_override:
            raise QuoteTaxError(TAX_OVERRIDE_FORBIDDEN, status=403)
        if exempt:
            raise QuoteTaxError(EXEMPT_TAX_OVERRIDE, field=TAX_OVERRIDE_FIELD)
        amount, reason = _parse_override(override)
        return QuoteTax(
            amount,
            {
                "taxExempt": False,
                "taxSource": "manual",
                "taxRate": None,
                "taxProvider": "manual",
                "taxDescription": "Manual override",
                "taxOverride": {
                    "amount": money(amount),
                    "reason": reason,
                    "by": actor_email,
                    "at": now.isoformat(),
                },
            },
        )

    has_address = bool(address["state"] and address["zip"])
    if not exempt and not has_address:
        taxable = money_decimal(subtotal) + money_decimal(core) + money_decimal(shipping)
        if taxable > 0:
            missing = "shipping_state" if not address["state"] else "shipping_zip"
            raise QuoteTaxError(TAX_ADDRESS_REQUIRED, field=missing)
        # Un borrador sin montos no tiene nada que gravar: se guarda sin
        # dirección y sin llamar a TaxJar.
        return QuoteTax(
            ZERO,
            {
                "taxExempt": False,
                "taxSource": "calculated",
                "taxRate": 0.0,
                "taxProvider": "none",
                "taxDescription": "No taxable amount",
            },
        )

    # `calculate_sales_tax` aplica el nexo (fuera de FL, 0 sin TaxJar) y, si
    # TaxJar falla, cae a la tasa estatal de respaldo.
    estimate = estimate_tax_for_customer(
        {
            "subtotal": subtotal,
            "coreCharge": core,
            "shipping": shipping,
            "state": address["state"],
            "zip": address["zip"],
            "city": address["city"],
            "address1": address["address1"],
        },
        customer,
    )
    return QuoteTax(
        money_decimal(estimate["tax"]),
        {
            "taxExempt": exempt,
            "taxSource": "exempt" if exempt else "calculated",
            "taxRate": float(estimate["rate"]),
            "taxProvider": estimate["provider"],
            "taxDescription": estimate["source"],
        },
    )


def override_changed(previous: dict, override: dict | None) -> bool:
    """Volver a guardar el mismo override (el editor lo reenvía en cada
    guardado) no deja otra entrada en la bitácora."""
    if override is None:
        return False
    before = previous.get("taxOverride") if previous.get("taxSource") == "manual" else None
    if not isinstance(before, dict):
        return True
    return (before.get("amount"), before.get("reason")) != (override["amount"], override["reason"])
