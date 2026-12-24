from rest_framework import serializers

from .models import Order, OrderItem


# ---------- Dữ liệu trả về ----------

class OrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItem
        fields = ["id", "order", "product_id", "product_name", "quantity", "unit_price", "total_price"]
        read_only_fields = fields


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = [
            "id", "customer_name", "customer_email", "total_amount", "status",
            "created_by", "created_at", "updated_at", "items",
        ]
        read_only_fields = fields


# ---------- Dữ liệu gửi lên ----------

class ItemInputSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)


class OrderCreateSerializer(serializers.Serializer):
    customer_name = serializers.CharField(max_length=255)
    customer_email = serializers.EmailField(max_length=255)
    # Có thể bỏ trống: sản phẩm được thêm sau bằng POST /order_items.
    items = ItemInputSerializer(many=True, allow_empty=False, required=False, default=list)

    def validate_items(self, items):
        ids = [item["product_id"] for item in items]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Mỗi product_id chỉ xuất hiện một lần trong đơn.")
        return items


class PricedItemSerializer(ItemInputSerializer):
    unit_price = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)


class OrderItemsCreateSerializer(serializers.Serializer):
    """POST /order_items: thêm danh sách sản phẩm vào một đơn đã tạo."""

    order_id = serializers.IntegerField(min_value=1)
    items = PricedItemSerializer(many=True, allow_empty=False)

    def validate_items(self, items):
        ids = [item["product_id"] for item in items]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Mỗi product_id chỉ xuất hiện một lần trong danh sách.")
        return items


class OrderUpdateSerializer(serializers.Serializer):
    """PUT /orders/{id}: sửa thông tin khách hàng và/hoặc trạng thái đơn."""

    status = serializers.ChoiceField(choices=Order.Status.choices, required=False)

    customer_name = serializers.CharField(max_length=255, required=False)
    customer_email = serializers.EmailField(max_length=255, required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Cần ít nhất một trường: customer_name, customer_email, status.")
        return attrs


class ItemQuantitySerializer(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)


class OrderStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Order.Status.choices)
