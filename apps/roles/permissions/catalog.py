"""Catálogo de permisos del panel.

`code` es el permiso con punto (`dashboard.view`) que usan el panel y la API;
`app_label` + `codename` es el `Permission` de Django que lo respalda, colgado
del modelo de dominio. Solo datos y su traducción: no importa nada del proyecto.
"""

# (code, app_label, model, codename)
STAFF_PERMISSIONS = [
    ("dashboard.view", "roles", "role", "view_dashboard"),
    ("products.view", "catalog", "product", "view_product"),
    ("products.edit", "catalog", "product", "change_product"),
    ("pricing.edit", "catalog", "product", "edit_pricing"),
    ("costs.view", "catalog", "product", "view_costs"),
    ("quotes.view", "quotes", "quote", "view_quote"),
    ("quotes.create", "quotes", "quote", "add_quote"),
    ("quotes.edit", "quotes", "quote", "change_quote"),
    ("quotes.send", "quotes", "quote", "send_quote"),
    ("quotes.convert", "quotes", "quote", "convert_quote"),
    ("quotes.delete", "quotes", "quote", "delete_quote"),
    ("carts.view", "cart", "cart", "view_cart"),
    ("orders.view", "checkout", "order", "view_order"),
    ("orders.status", "checkout", "order", "change_status"),
    ("orders.cancel", "checkout", "order", "cancel_order"),
    ("payments.take", "checkout", "payment", "take_payment"),
    ("payments.refund", "checkout", "payment", "refund_payment"),
    ("payments.transaction_id", "checkout", "payment", "view_transaction_id"),
    ("cores.manage", "checkout", "order", "manage_cores"),
    ("returns.manage", "checkout", "order", "manage_returns"),
    # Editar o borrar notas internas; agregarlas solo pide `orders.status`.
    ("order_notes.manage", "checkout", "order", "manage_notes"),
    ("purchase_orders.view", "purchasing", "purchaseorder", "view_purchaseorder"),
    ("purchase_orders.manage", "purchasing", "purchaseorder", "manage_purchaseorder"),
    ("customers.view", "customers", "customer", "view_customer"),
    ("customers.edit", "customers", "customer", "change_customer"),
    ("customers.delete", "customers", "customer", "delete_customer"),
    ("tax_exemptions.review", "customers", "customer", "review_tax_exemption"),
    ("activity.view", "audit", "activitylog", "view_activitylog"),
    ("users.manage", "roles", "role", "manage_users"),
]

# Lo que recibe el Role `employee` que siembra `0002_seed_roles`.
DEFAULT_EMPLOYEE_PERMISSIONS = [
    "dashboard.view",
    "products.view",
    "quotes.view",
    "quotes.create",
    "quotes.edit",
    "quotes.send",
    "quotes.convert",
    "carts.view",
    "orders.view",
    "orders.status",
    "payments.take",
    "cores.manage",
    "returns.manage",
    "customers.view",
    "customers.edit",
]

CODE_TO_PERMISSION = {
    code: (app_label, codename) for code, app_label, _model, codename in STAFF_PERMISSIONS
}

PERMISSION_TO_CODE = {
    (app_label, codename): code for code, app_label, _model, codename in STAFF_PERMISSIONS
}


def resolve_staff_permission(permission: str) -> tuple[str, str] | None:
    mapped = CODE_TO_PERMISSION.get(permission)
    if mapped is not None:
        return mapped
    if "." not in permission:
        return None
    app_label, codename = permission.split(".", 1)
    if (app_label, codename) in PERMISSION_TO_CODE:
        return app_label, codename
    return None


ALL_PERMISSION_CODENAMES = [code for code, *_rest in STAFF_PERMISSIONS]
