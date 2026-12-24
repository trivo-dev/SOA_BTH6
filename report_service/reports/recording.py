"""Tạo báo cáo cho một đơn hàng đã hoàn thành (POST /reports/orders, POST /reports/products).

Body chung: {"order_id": 1, "items": [{"product_id", "total_sold", "revenue", "cost"}]}
- total_sold: số lượng bán trong đơn; revenue: đơn giá bán lúc đặt; cost: giá gốc một sản phẩm.
Số liệu client gửi được đối chiếu với đơn hàng thật, nên gọi lại nhiều lần không cộng dồn sai.
"""
from decimal import Decimal, InvalidOperation
from django.db import transaction
from django.utils import timezone
from . import clients, sync
from .models import OrderItemRecord, OrderRecord, ProductCost, ProductSnapshot

MAX_COST = Decimal("9999999999.99")
FIELDS = ("product_id", "total_sold", "revenue", "cost")


class RecordError(Exception):
    def __init__(self, message, status, details=None):
        super().__init__(message)
        self.status = status
        self.details = details


def _money(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    if not number.is_finite() or not 0 <= number <= MAX_COST or number.as_tuple().exponent < -2:
        return None
    return number


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 2147483647


def clean(data):
    """Trả (order_id, {product_id: {total_sold, revenue, cost}})."""
    errors, items = {}, {}
    if not _positive_int(data.get("order_id")):
        errors["order_id"] = "Bắt buộc, là số nguyên dương."
    rows = data.get("items")
    if not isinstance(rows, list) or not rows:
        errors["items"] = "Bắt buộc, là danh sách không rỗng gồm " + ", ".join(FIELDS) + "."
        rows = []
    for index, row in enumerate(rows):
        key = f"items[{index}]"
        if not isinstance(row, dict):
            errors[key] = "Phải là đối tượng JSON."
            continue
        revenue, cost = _money(row.get("revenue")), _money(row.get("cost"))
        if not _positive_int(row.get("product_id")) or not _positive_int(row.get("total_sold")):
            errors[key] = "product_id và total_sold phải là số nguyên dương."
        elif revenue is None or cost is None:
            errors[key] = "revenue và cost phải là số từ 0, tối đa 2 chữ số thập phân."
        elif row["product_id"] in items:
            errors[key] = "product_id bị lặp."
        else:
            items[row["product_id"]] = {"total_sold": row["total_sold"], "revenue": revenue, "cost": cost}
    if errors:
        raise RecordError("Dữ liệu không hợp lệ.", 400, errors)
    return data["order_id"], items


def _check_matches(items, sold):
    """sold: {product_id: (số lượng, đơn giá)} lấy từ đơn hàng."""
    errors = {}
    for pid in sorted(set(items) | set(sold)):
        if pid not in items:
            errors[str(pid)] = "Thiếu sản phẩm có trong đơn hàng."
        elif pid not in sold:
            errors[str(pid)] = "Sản phẩm không có trong đơn hàng."
        elif (items[pid]["total_sold"], items[pid]["revenue"]) != sold[pid]:
            errors[str(pid)] = f"Đơn hàng ghi total_sold={sold[pid][0]}, revenue (đơn giá)={sold[pid][1]}."
    if errors:
        raise RecordError("Số liệu không khớp với đơn hàng.", 409, errors)


def _save_costs(items):
    for pid, item in items.items():
        ProductCost.objects.update_or_create(product_id=pid, defaults={"cost_price": item["cost"]})


def record_order(data, authorization):
    """Lấy đơn từ Order Service, lưu vào report_db. Trả (order_id, created)."""
    order_id, items = clean(data)
    raw = clients.fetch_order(order_id, authorization)
    if raw is None:
        raise RecordError(f"Không tìm thấy đơn hàng id={order_id}.", 404)
    order = sync.normalize_order(raw)
    if order["status"] != "completed":
        raise RecordError(f"Chỉ tạo báo cáo cho đơn completed (hiện tại: {order['status']}).", 409)
    lines = order.pop("items")
    _check_matches(items, {line["product_id"]: (line["quantity"], line["unit_price"]) for line in lines})
    order.pop("order_id")
    with transaction.atomic():
        record, created = OrderRecord.objects.update_or_create(
            order_id=order_id, defaults={**order, "synced_at": timezone.now()})
        record.items.all().delete()
        OrderItemRecord.objects.bulk_create(OrderItemRecord(order=record, **line) for line in lines)
        _save_costs(items)
    return order_id, created


def record_products(data, authorization):
    """Cập nhật tên, giá, tồn kho, giá gốc của các sản phẩm trong đơn đã có báo cáo. Trả danh sách id."""
    order_id, items = clean(data)
    record = OrderRecord.objects.filter(pk=order_id).first()
    if record is None:
        raise RecordError(f"Chưa có báo cáo đơn hàng id={order_id}; gọi POST /reports/orders trước.", 409)
    _check_matches(items, {line.product_id: (line.quantity, line.unit_price) for line in record.items.all()})
    products = [sync.normalize_product(row) for row in clients.fetch_products(authorization)]
    with transaction.atomic():
        for product in products:
            if product["product_id"] in items:
                pid = product.pop("product_id")
                ProductSnapshot.objects.update_or_create(
                    product_id=pid, defaults={**product, "synced_at": timezone.now()})
        _save_costs(items)
    return sorted(items)
