"""Número legible de cliente, de la misma serie que pedidos y cotizaciones."""
from apps.numbering.services import next_document_number


def next_customer_number() -> str:
    return next_document_number("customer", "C")
