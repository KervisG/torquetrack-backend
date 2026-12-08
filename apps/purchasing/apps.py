from django.apps import AppConfig


class PurchasingConfig(AppConfig):
    name = "apps.purchasing"

    def ready(self):
        from apps.purchasing.docs import extensions  # noqa: F401
