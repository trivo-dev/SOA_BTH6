"""Tính toán báo cáo từ dữ liệu trong database của Report Service.

Định nghĩa:
- Doanh thu (revenue)      = tổng total_price của các dòng đơn hàng được tính là đã bán.
- Giá vốn hàng bán (cogs)  = số lượng bán x giá vốn (cost_price) của sản phẩm.
- Lợi nhuận gộp (profit)   = doanh thu - giá vốn hàng bán.
- Lợi nhuận ròng           = lợi nhuận gộp - chi phí vận hành (bảng expenses), chỉ có ở báo cáo tổng.
Sản phẩm chưa khai báo giá vốn được tính giá vốn = 0 và đánh dấu cost_missing = true.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from django.conf import settings
from django.db.models import Sum
from django.utils import timezone
from .models import Expense, OrderItemRecord, OrderRecord, ProductCost, ProductSnapshot

ZERO = Decimal("0")


class FilterError(Exception):
    def __init__(self, errors):
        self.errors = errors


@dataclass
class Filters:
    date_from: date | None
    date_to: date | None
    statuses: list[str] | None  # None = mọi trạng thái trừ canceled

    def describe(self):
        return {
            "from": self.date_from.isoformat() if self.date_from else None,
            "to": self.date_to.isoformat() if self.date_to else None,
            "status": self.statuses if self.statuses is not None else "all (trừ canceled)",
        }


def parse_filters(params):
    errors, values = {}, {}
    for key in ("from", "to"):
        raw = params.get(key, "").strip()
        values[key] = None
        if raw:
            try:
                values[key] = date.fromisoformat(raw)
            except ValueError:
                errors[key] = "Định dạng YYYY-MM-DD."
    if values["from"] and values["to"] and values["from"] > values["to"]:
        errors["from"] = "from phải nhỏ hơn hoặc bằng to."
    raw_status = params.get("status", "").strip().lower()
    if not raw_status:
        statuses = list(settings.REPORT_DEFAULT_STATUSES)
    elif raw_status == "all":
        statuses = None
    else:
        statuses = [s.strip() for s in raw_status.split(",") if s.strip()]
    if errors:
        raise FilterError(errors)
    return Filters(values["from"], values["to"], statuses)


def _orders_queryset(filters):
    orders = OrderRecord.objects.all()
    if filters.statuses is None:
        orders = orders.exclude(status="canceled")
    else:
        orders = orders.filter(status__in=filters.statuses)
    tz = timezone.get_current_timezone()
    if filters.date_from:
        orders = orders.filter(ordered_at__gte=datetime.combine(filters.date_from, time.min, tzinfo=tz))
    if filters.date_to:
        end = datetime.combine(filters.date_to + timedelta(days=1), time.min, tzinfo=tz)
        orders = orders.filter(ordered_at__lt=end)
    return orders


def money(value):
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def margin(profit, revenue):
    if not revenue:
        return None
    return float((Decimal(profit) * 100 / Decimal(revenue)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _costs():
    return {c.product_id: c.cost_price for c in ProductCost.objects.all()}


def _finance(revenue, cogs, cost_missing):
    profit = revenue - cogs
    return {
        "revenue": money(revenue),
        "cost": money(cogs),
        "profit": money(profit),
        "margin_percent": margin(profit, revenue),
        "cost_missing": cost_missing,
    }


# ---------------------------------------------------------------- Theo sản phẩm

def product_rows(filters, product_id=None):
    costs = _costs()
    snapshots = ProductSnapshot.objects.all()
    items = OrderItemRecord.objects.filter(order__in=_orders_queryset(filters))
    if product_id is not None:
        snapshots = snapshots.filter(product_id=product_id)
        items = items.filter(product_id=product_id)

    sold = defaultdict(lambda: {"quantity": 0, "revenue": ZERO, "orders": set(), "name": ""})
    for item in items.only("order_id", "product_id", "product_name", "quantity", "total_price"):
        entry = sold[item.product_id]
        entry["quantity"] += item.quantity
        entry["revenue"] += item.total_price
        entry["orders"].add(item.order_id)
        entry["name"] = entry["name"] or item.product_name

    snapshot_map = {s.product_id: s for s in snapshots}
    rows = []
    for pid in sorted(set(snapshot_map) | set(sold)):
        snap, sale, cost_price = snapshot_map.get(pid), sold[pid], costs.get(pid)
        stock = snap.quantity if snap else 0
        unit_cost = cost_price if cost_price is not None else ZERO
        cogs = unit_cost * sale["quantity"]
        rows.append({
            "product_id": pid,
            "name": snap.name if snap else sale["name"],
            "exists_in_product_service": snap is not None,
            "price": money(snap.price) if snap else None,
            "cost_price": money(cost_price) if cost_price is not None else None,
            "stock_quantity": stock,
            "stock_value": money(snap.price * stock) if snap else 0.0,
            "stock_cost_value": money(unit_cost * stock),
            "sold_quantity": sale["quantity"],
            "order_count": len(sale["orders"]),
            **_finance(sale["revenue"], cogs, cost_price is None and (sale["quantity"] > 0 or stock > 0)),
        })
    return rows


PRODUCT_SORT_KEYS = {
    "id": "product_id", "name": "name", "stock": "stock_quantity", "sold": "sold_quantity",
    "revenue": "revenue", "cost": "cost", "profit": "profit",
}


def sort_rows(rows, sort, keys, default):
    """sort=revenue (tăng dần) hoặc sort=-revenue (giảm dần)."""
    sort = (sort or default).strip()
    descending = sort.startswith("-")
    field = keys.get(sort.lstrip("-"))
    if field is None:
        raise FilterError({"sort": "Giá trị hợp lệ: " + ", ".join(f"{k} / -{k}" for k in keys)})
    return sorted(rows, key=lambda r: (r[field] is None, r[field] if r[field] is not None else 0),
                  reverse=descending)


def product_detail(filters, product_id):
    rows = product_rows(filters, product_id)
    if not rows:
        return None
    row = rows[0]
    cost_price = _costs().get(product_id)
    unit_cost = cost_price if cost_price is not None else ZERO
    lines = (
        OrderItemRecord.objects.filter(order__in=_orders_queryset(filters), product_id=product_id)
        .select_related("order").order_by("-order__ordered_at", "-order_id")
    )
    row["orders"] = [{
        "order_id": line.order_id,
        "customer_name": line.order.customer_name,
        "status": line.order.status,
        "ordered_at": line.order.ordered_at.isoformat() if line.order.ordered_at else None,
        "quantity": line.quantity,
        "unit_price": money(line.unit_price),
        **_finance(line.total_price, unit_cost * line.quantity, cost_price is None),
    } for line in lines]
    return row


def inventory_rows(low_stock=None):
    costs = _costs()
    rows = []
    for snap in ProductSnapshot.objects.all():
        if low_stock is not None and snap.quantity > low_stock:
            continue
        cost_price = costs.get(snap.product_id)
        rows.append({
            "product_id": snap.product_id,
            "name": snap.name,
            "stock_quantity": snap.quantity,
            "price": money(snap.price),
            "cost_price": money(cost_price) if cost_price is not None else None,
            "stock_value": money(snap.price * snap.quantity),
            "stock_cost_value": money((cost_price or ZERO) * snap.quantity),
            "cost_missing": cost_price is None,
            "synced_at": snap.synced_at.isoformat(),
        })
    return rows


# ---------------------------------------------------------------- Theo đơn hàng

def _order_dict(order, costs, with_items):
    revenue, cogs, quantity, missing, lines = ZERO, ZERO, 0, False, []
    for item in order.items.all():
        cost_price = costs.get(item.product_id)
        line_cost = (cost_price if cost_price is not None else ZERO) * item.quantity
        revenue += item.total_price
        cogs += line_cost
        quantity += item.quantity
        missing = missing or cost_price is None
        if with_items:
            lines.append({
                "product_id": item.product_id,
                "product_name": item.product_name,
                "quantity": item.quantity,
                "unit_price": money(item.unit_price),
                "cost_price": money(cost_price) if cost_price is not None else None,
                **_finance(item.total_price, line_cost, cost_price is None),
            })
    data = {
        "order_id": order.order_id,
        "customer_name": order.customer_name,
        "status": order.status,
        "ordered_at": order.ordered_at.isoformat() if order.ordered_at else None,
        "total_amount": money(order.total_amount),
        "item_count": len(order.items.all()),
        "quantity": quantity,
        **_finance(revenue, cogs, missing),
    }
    if with_items:
        data["items"] = lines
    return data


ORDER_SORT_KEYS = {
    "id": "order_id", "date": "ordered_at", "quantity": "quantity",
    "revenue": "revenue", "cost": "cost", "profit": "profit",
}


def order_rows(filters):
    costs = _costs()
    orders = _orders_queryset(filters).prefetch_related("items")
    return [_order_dict(order, costs, with_items=False) for order in orders]


def order_detail(order_id):
    order = OrderRecord.objects.filter(pk=order_id).prefetch_related("items").first()
    return _order_dict(order, _costs(), with_items=True) if order else None


# ---------------------------------------------------------------- Tổng hợp

def summary(filters):
    products = product_rows(filters)
    orders = _orders_queryset(filters)
    revenue = sum((Decimal(str(r["revenue"])) for r in products), ZERO)
    cogs = sum((Decimal(str(r["cost"])) for r in products), ZERO)
    expenses = Expense.objects.all()
    if filters.date_from:
        expenses = expenses.filter(spent_on__gte=filters.date_from)
    if filters.date_to:
        expenses = expenses.filter(spent_on__lte=filters.date_to)
    expense_total = expenses.aggregate(s=Sum("amount"))["s"] or ZERO
    gross = revenue - cogs
    net = gross - expense_total
    in_stock = [r for r in products if r["exists_in_product_service"]]
    by_status = {}
    for status in OrderRecord.objects.values_list("status", flat=True).distinct():
        by_status[status] = _orders_queryset(Filters(filters.date_from, filters.date_to, [status])).count()

    def top(field):
        ranked = sorted((r for r in products if r["sold_quantity"] > 0), key=lambda r: r[field], reverse=True)
        return [{"product_id": r["product_id"], "name": r["name"], field: r[field]} for r in ranked[:5]]

    return {
        "inventory": {
            "product_count": len(in_stock),
            "stock_quantity": sum(r["stock_quantity"] for r in in_stock),
            "stock_value": money(sum((Decimal(str(r["stock_value"])) for r in in_stock), ZERO)),
            "stock_cost_value": money(sum((Decimal(str(r["stock_cost_value"])) for r in in_stock), ZERO)),
            "out_of_stock": sum(1 for r in in_stock if r["stock_quantity"] == 0),
        },
        "sales": {
            "order_count": orders.count(),
            "orders_by_status": by_status,
            "sold_quantity": sum(r["sold_quantity"] for r in products),
            "revenue": money(revenue),
        },
        "costs": {
            "cost_of_goods_sold": money(cogs),
            "operating_expenses": money(expense_total),
            "total": money(cogs + expense_total),
        },
        "profit": {
            "gross_profit": money(gross),
            "gross_margin_percent": margin(gross, revenue),
            "net_profit": money(net),
            "net_margin_percent": margin(net, revenue),
        },
        "warnings": {
            "products_missing_cost": [r["product_id"] for r in products if r["cost_missing"]],
        },
        "top_products_by_revenue": top("revenue"),
        "top_products_by_sold_quantity": top("sold_quantity"),
    }
