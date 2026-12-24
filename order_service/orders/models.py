from decimal import Decimal

from django.db import models
from django.db.models import Sum


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Chờ xử lý"
        COMPLETED = "completed", "Hoàn thành"
        CANCELED = "canceled", "Đã hủy"

    customer_name = models.CharField(max_length=255)
    customer_email = models.EmailField(max_length=255)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    status = models.CharField(max_length=50, choices=Status.choices, default=Status.PENDING)
    created_by = models.IntegerField(null=True, blank=True)  # IdUser từ Auth Service
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "orders"
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(total_amount__gte=0), name="orders_total_amount_gte_0"),
        ]

    def recalculate_total(self):
        self.total_amount = self.items.aggregate(s=Sum("total_price"))["s"] or Decimal("0.00")
        self.save(update_fields=["total_amount", "updated_at"])


class OrderItem(models.Model):
    order = models.ForeignKey(Order, related_name="items", on_delete=models.CASCADE)
    product_id = models.IntegerField()  # id sản phẩm bên Product Service (không dùng khóa ngoại)
    product_name = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    total_price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        db_table = "order_items"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["order", "product_id"], name="order_items_unique_product"),
            models.CheckConstraint(condition=models.Q(quantity__gte=1), name="order_items_quantity_gte_1"),
        ]

    def save(self, *args, **kwargs):
        self.total_price = self.unit_price * self.quantity
        super().save(*args, **kwargs)
