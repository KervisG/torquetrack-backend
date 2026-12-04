"""`calculate_sales_tax` es la única implementación del impuesto de venta: las
demás apps la importan de este paquete. `document_tax` decide el impuesto que
guarda una cotización o un pedido editado en el panel."""
from apps.tax.services.document_tax import (
    QUOTE_TAX_KEYS,
    TAX_OVERRIDE_PERMISSION,
    QuoteTaxError,
    override_changed,
    parse_shipping_address,
    resolve_quote_tax,
)
from apps.tax.services.sales_tax import (
    FALLBACK_TAX_RATES,
    calculate_sales_tax,
    estimate_tax,
    estimate_tax_for_customer,
    estimate_tax_with_destination,
    is_tax_exempt,
)

__all__ = [
    "QUOTE_TAX_KEYS",
    "TAX_OVERRIDE_PERMISSION",
    "QuoteTaxError",
    "override_changed",
    "parse_shipping_address",
    "resolve_quote_tax",
    "FALLBACK_TAX_RATES",
    "calculate_sales_tax",
    "estimate_tax",
    "estimate_tax_for_customer",
    "estimate_tax_with_destination",
    "is_tax_exempt",
]
