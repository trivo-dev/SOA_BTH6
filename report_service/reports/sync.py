"""Đồng bộ dữ liệu từ Product Service và Order Service vào database riêng của Report Service.

Mỗi lần đồng bộ thay toàn bộ bản sao (full refresh) trong một transaction, nên dữ liệu đã bị
xóa ở service gốc cũng biến mất khỏi báo cáo. Giá vốn và chi phí là dữ liệu riêng, không bị đụng tới.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from . import clients
from .models import OrderItemRecord, OrderRecord, ProductSnapshot, SyncRun


class InvalidData(Exception):
    pass


def _first(data, *keys, default=None):
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return default


def _decimal(value, field):
    try:
        if isinstance(value, bool):
            raise InvalidOperation()
        number = Decimal(str(value))
        if not number.is_finite():
            raise InvalidOperation()
        return number
    except (InvalidOperation, ValueError, TypeError):
        raise InvalidData(f"Trường {field} không phải số: {value!r}.")


def _int(value, field):
    if isinstance(value, bool):
        raise InvalidData(f"Trường {field} không phải số nguyên: {value!r}.")
    try:
        number = Decimal(str(value))
        if number != number.to_integral_value():
            raise InvalidOperation()
        return int(number)
    except (InvalidOperation, ValueError, TypeError):
        raise InvalidData(f"Trường {field} không phải số nguyên: {value!r}.")


def _datetime(value):
    if not isinstance(value, str) or not value:
        return None
    parsed = parse_datetime(value)
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def normalize_product(data):
    if not isinstance(data, dict):
        raise InvalidData("Mỗi sản phẩm phải là đối tượng JSON.")
    return {
        "product_id": _int(_first(data, "id", "product_id"), "id"),
        "name": str(_first(data, "name", default=""))[:255],
        "price": _decimal(_first(data, "price", default=0), "price"),
        "quantity": _int(_first(data, "quantity", "stock", default=0), "quantity"),
    }


def normalize_order(data):
    if not isinstance(data, dict):
        raise InvalidData("Mỗi đơn hàng phải là đối tượng JSON.")
    order_id = _int(_first(data, "id", "order_id"), "id")
    raw_items = _first(data, "items", "order_items", default=[])
    if not isinstance(raw_items, list):
        raise InvalidData(f"Đơn hàng id={order_id}: items phải là danh sách.")
    items = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise InvalidData(f"Đơn hàng id={order_id}: mỗi item phải là đối tượng JSON.")
        quantity = _int(_first(item, "quantity", default=0), "quantity")
        unit_price = _decimal(_first(item, "unit_price", "price", default=0), "unit_price")
        total = _first(item, "total_price", "subtotal")
        items.append({
            "product_id": _int(_first(item, "product_id", "product"), "product_id"),
            "product_name": str(_first(item, "product_name", "name", default=""))[:255],
            "quantity": quantity,
            "unit_price": unit_price,
            "total_price": unit_price * quantity if total is None else _decimal(total, "total_price"),
        })
    total_amount = _first(data, "total_amount", "total")
    return {
        "order_id": order_id,
        "customer_name": str(_first(data, "customer_name", default=""))[:255],
        "status": str(_first(data, "status", default="pending")).lower()[:50],
        "total_amount": (
            sum((i["total_price"] for i in items), Decimal("0"))
            if total_amount is None else _decimal(total_amount, "total_amount")
        ),
        "ordered_at": _datetime(_first(data, "created_at", "create_at", "order_date", "ordered_at")),
        "items": items,
    }


def sync_products(authorization):
    rows = [normalize_product(row) for row in clients.fetch_products(authorization)]
    now = timezone.now()
    with transaction.atomic():
        ProductSnapshot.objects.all().delete()
        ProductSnapshot.objects.bulk_create(ProductSnapshot(synced_at=now, **row) for row in rows)
    return len(rows)


def sync_orders(authorization):
    orders = [normalize_order(row) for row in clients.fetch_orders(authorization)]
    now = timezone.now()
    with transaction.atomic():
        OrderRecord.objects.all().delete()  # CASCADE xóa luôn order items
        records = OrderRecord.objects.bulk_create(
            OrderRecord(synced_at=now, **{k: v for k, v in order.items() if k != "items"}) for order in orders
        )
        OrderItemRecord.objects.bulk_create(
            OrderItemRecord(order=record, **item)
            for record, order in zip(records, orders)
            for item in order["items"]
        )
    return len(orders)


def run_sync(authorization, sources=("products", "orders")):
    """Chạy đồng bộ từng nguồn; nguồn lỗi không làm hỏng dữ liệu cũ của nguồn đó."""
    workers = {"products": sync_products, "orders": sync_orders}
    results = {}
    for source in sources:
        try:
            count = workers[source](authorization)
            results[source] = {"ok": True, "records": count}
        except clients.ServiceUnavailable:
            name = "Product Service" if source == "products" else "Order Service"
            results[source] = {"ok": False, "status": 503, "error": f"Không kết nối được {name}."}
        except clients.ServiceError as error:
            results[source] = {"ok": False, "status": error.status, "error": str(error)}
        except InvalidData as error:
            results[source] = {"ok": False, "status": 502, "error": f"Dữ liệu không hợp lệ: {error}"}
        result = results[source]
        SyncRun.objects.create(
            source=source, ok=result["ok"], records=result.get("records", 0), message=result.get("error", "")[:500]
        )
    return results


def last_sync():
    info = {}
    for source in ("products", "orders"):
        run = SyncRun.objects.filter(source=source, ok=True).first()
        info[source] = run.ran_at.isoformat() if run else None
    return info
