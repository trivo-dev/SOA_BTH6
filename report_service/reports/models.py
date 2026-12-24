from decimal import Decimal
from django.db import models


class ProductSnapshot(models.Model):
    """Bản sao sản phẩm (tên, giá bán, tồn kho) đồng bộ từ Product Service."""

    product_id = models.IntegerField(primary_key=True)
    name = models.CharField(max_length=255)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    quantity = models.IntegerField()
    synced_at = models.DateTimeField()

    class Meta:
        db_table = "report_products"
        ordering = ["product_id"]


class ProductCost(models.Model):
    """Giá vốn của sản phẩm: dữ liệu do Report Service sở hữu (Product Service không có)."""

    product_id = models.IntegerField(primary_key=True)
    cost_price = models.DecimalField(max_digits=12, decimal_places=2)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "report_product_costs"
        ordering = ["product_id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(cost_price__gte=0), name="report_cost_price_gte_0"),
        ]


class OrderRecord(models.Model):
    """Bản sao đơn hàng đồng bộ từ Order Service."""

    order_id = models.IntegerField(primary_key=True)
    customer_name = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=50)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    ordered_at = models.DateTimeField(null=True)
    synced_at = models.DateTimeField()

    class Meta:
        db_table = "report_orders"
        ordering = ["-order_id"]
        indexes = [models.Index(fields=["status", "ordered_at"])]


class OrderItemRecord(models.Model):
    order = models.ForeignKey(OrderRecord, related_name="items", on_delete=models.CASCADE)
    product_id = models.IntegerField(db_index=True)
    product_name = models.CharField(max_length=255, blank=True, default="")
    quantity = models.IntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    total_price = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        db_table = "report_order_items"
        ordering = ["id"]


class Expense(models.Model):
    """Chi phí vận hành khác (mặt bằng, vận chuyển, lương...), trừ vào lợi nhuận tổng."""

    name = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    spent_on = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "report_expenses"
        ordering = ["-spent_on", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="report_expense_amount_gte_0"),
        ]

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "amount": float(self.amount),
            "spent_on": self.spent_on.isoformat(),
            "created_at": self.created_at.isoformat(),
        }


class SyncRun(models.Model):
    """Nhật ký các lần đồng bộ dữ liệu."""

    source = models.CharField(max_length=20)  # products | orders
    ok = models.BooleanField()
    records = models.IntegerField(default=0)
    message = models.CharField(max_length=500, blank=True, default="")
    ran_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "report_sync_runs"
        ordering = ["-id"]
