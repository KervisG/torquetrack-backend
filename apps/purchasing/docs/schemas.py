"""Serializers solo de documentación: las vistas no los usan para validar."""
from rest_framework import serializers

from apps.checkout.models.order import Carrier
from apps.purchasing.models import PurchaseOrderStatus, ShipToType


class AddressSerializer(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True)
    company = serializers.CharField(required=False, allow_blank=True)
    address1 = serializers.CharField()
    address2 = serializers.CharField(required=False, allow_blank=True)
    city = serializers.CharField()
    state = serializers.CharField()
    zip = serializers.CharField()
    phone = serializers.CharField(required=False, allow_blank=True)
    email = serializers.CharField(required=False, allow_blank=True)


class PurchaseOrderItemSerializer(serializers.Serializer):
    partNumber = serializers.CharField(allow_blank=True)
    title = serializers.CharField()
    quantity = serializers.IntegerField(min_value=1)


class PurchaseOrderWriteSerializer(serializers.Serializer):
    supplierName = serializers.CharField()
    supplierEmail = serializers.EmailField(required=False, allow_blank=True)
    supplierPhone = serializers.CharField(required=False, allow_blank=True)
    shipToType = serializers.ChoiceField(choices=ShipToType.choices)
    shipTo = AddressSerializer()
    orderId = serializers.CharField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    items = PurchaseOrderItemSerializer(many=True)


class PurchaseOrderSerializer(serializers.Serializer):
    id = serializers.CharField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=PurchaseOrderStatus.choices)
    supplierName = serializers.CharField()
    supplierEmail = serializers.CharField()
    supplierPhone = serializers.CharField()
    shipToType = serializers.ChoiceField(choices=ShipToType.choices)
    shipTo = AddressSerializer()
    orderId = serializers.CharField(allow_null=True)
    orderNumber = serializers.CharField(allow_null=True)
    notes = serializers.CharField()
    carrier = serializers.ChoiceField(choices=Carrier.choices, allow_null=True)
    trackingNumber = serializers.CharField(allow_null=True)
    trackingUrl = serializers.CharField(allow_null=True)
    createdBy = serializers.CharField()
    createdAt = serializers.DateTimeField()
    updatedAt = serializers.DateTimeField()
    sentAt = serializers.DateTimeField(allow_null=True)
    items = PurchaseOrderItemSerializer(many=True)


class PurchaseOrderTrackingResponseSerializer(PurchaseOrderSerializer):
    customerNotified = serializers.BooleanField()


class PurchaseOrderStatusRequestSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[PurchaseOrderStatus.RECEIVED, PurchaseOrderStatus.CANCELLED]
    )


class PurchaseOrderTrackingRequestSerializer(serializers.Serializer):
    carrier = serializers.ChoiceField(choices=Carrier.choices)
    trackingNumber = serializers.CharField()


class SupplierSuggestionSerializer(serializers.Serializer):
    name = serializers.CharField()
    email = serializers.CharField()
    phone = serializers.CharField()
    contactName = serializers.CharField()


class SupplierWriteSerializer(serializers.Serializer):
    name = serializers.CharField()
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(required=False, allow_blank=True)
    contactName = serializers.CharField(required=False, allow_blank=True)


class SupplierSerializer(SupplierSuggestionSerializer):
    id = serializers.CharField()


class PurchaseOrderSuggestionsSerializer(serializers.Serializer):
    suppliers = SupplierSuggestionSerializer(many=True)
    warehouseAddress = AddressSerializer(allow_null=True)
