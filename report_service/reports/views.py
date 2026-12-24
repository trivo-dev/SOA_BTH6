import json
from datetime import date
from decimal import Decimal, InvalidOperation
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from . import analytics, clients, recording, sync
from .models import Expense, ProductCost, ProductSnapshot

MAX_MONEY = Decimal("9999999999.99")


def bad_request(errors):
    return JsonResponse({"error": "Tham số không hợp lệ.", "details": errors}, status=400)


def read_json(request):
    if request.content_type != "application/json":
        return None, JsonResponse({"error": "Sử dụng Content-Type: application/json."}, status=415)
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeError):
        return None, JsonResponse({"error": "Body không phải JSON hợp lệ."}, status=400)
    if not isinstance(data, dict):
        return None, JsonResponse({"error": "Body phải là một đối tượng JSON."}, status=400)
    return data, None


def parse_money(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    if not number.is_finite() or number < 0 or number > MAX_MONEY or number.as_tuple().exponent < -2:
        return None
    return number


def with_filters(view):
    """Đọc ?from=&to=&status= và trả 400 nếu sai."""
    def wrapper(request, *args, **kwargs):
        try:
            filters = analytics.parse_filters(request.GET)
            return view(request, filters, *args, **kwargs)
        except analytics.FilterError as exc:
            return bad_request(exc.errors)
    wrapper.__name__ = view.__name__
    return wrapper


# ------------------------------------------------------------------ Đồng bộ

@csrf_exempt
@require_http_methods(["GET", "POST"])
def sync_view(request):
    if request.method == "GET":
        return JsonResponse({"last_success": sync.last_sync()})
    source = request.GET.get("source", "all")
    sources = {"all": ("products", "orders"), "products": ("products",), "orders": ("orders",)}.get(source)
    if sources is None:
        return bad_request({"source": "Giá trị hợp lệ: all, products, orders."})
    results = sync.run_sync(request.headers["Authorization"], sources)
    failed = [r for r in results.values() if not r["ok"]]
    if not failed:
        status = 200
    elif len(failed) < len(results):
        status = 207  # Multi-Status: một nguồn thành công, một nguồn lỗi
    else:
        status = failed[0]["status"]
    return JsonResponse({"results": results, "last_success": sync.last_sync()}, status=status)


# ------------------------------------------------------------------ Tạo báo cáo cho đơn hàng

def run_recording(worker, request):
    """Trả (kết quả, None) hoặc (None, response lỗi)."""
    data, error = read_json(request)
    if error:
        return None, error
    try:
        return worker(data, request.headers["Authorization"]), None
    except recording.RecordError as exc:
        body = {"error": str(exc)}
        if exc.details:
            body["details"] = exc.details
        return None, JsonResponse(body, status=exc.status)
    except clients.ServiceUnavailable:
        return None, JsonResponse({"error": "Không kết nối được Order/Product Service."}, status=503)
    except clients.ServiceError as exc:
        return None, JsonResponse({"error": str(exc)}, status=exc.status)
    except sync.InvalidData as exc:
        return None, JsonResponse({"error": f"Dữ liệu không hợp lệ: {exc}"}, status=502)


# ------------------------------------------------------------------ Báo cáo

@require_http_methods(["GET"])
@with_filters
def summary_view(request, filters):
    return JsonResponse({"filters": filters.describe(), "last_sync": sync.last_sync(), **analytics.summary(filters)})


@require_http_methods(["GET"])
def inventory_view(request):
    low_stock = request.GET.get("low_stock", "").strip()
    threshold = None
    if low_stock:
        if not low_stock.isdigit():
            return bad_request({"low_stock": "Số nguyên không âm."})
        threshold = int(low_stock)
    try:
        rows = analytics.sort_rows(analytics.inventory_rows(threshold), request.GET.get("sort"),
                                   {"id": "product_id", "name": "name", "stock": "stock_quantity",
                                    "value": "stock_value"}, "id")
    except analytics.FilterError as exc:
        return bad_request(exc.errors)
    return JsonResponse({
        "count": len(rows),
        "stock_quantity": sum(r["stock_quantity"] for r in rows),
        "stock_value": analytics.money(sum(Decimal(str(r["stock_value"])) for r in rows)),
        "stock_cost_value": analytics.money(sum(Decimal(str(r["stock_cost_value"])) for r in rows)),
        "products": rows,
    })


@csrf_exempt
@require_http_methods(["GET", "POST"])
@with_filters
def product_report(request, filters):
    if request.method == "POST":
        ids, error = run_recording(recording.record_products, request)
        if error:
            return error
        rows = [row for row in analytics.product_rows(filters) if row["product_id"] in ids]
        return JsonResponse({"count": len(rows), "products": rows}, status=201)
    rows = analytics.sort_rows(analytics.product_rows(filters), request.GET.get("sort"),
                               analytics.PRODUCT_SORT_KEYS, "id")
    return JsonResponse({"filters": filters.describe(), "count": len(rows), "products": rows})


@require_http_methods(["GET"])
@with_filters
def product_report_detail(request, filters, product_id):
    row = analytics.product_detail(filters, product_id)
    if row is None:
        return JsonResponse({"error": f"Không có dữ liệu cho sản phẩm id={product_id}."}, status=404)
    return JsonResponse({"filters": filters.describe(), **row})


@csrf_exempt
@require_http_methods(["GET", "POST"])
@with_filters
def order_report(request, filters):
    if request.method == "POST":
        result, error = run_recording(recording.record_order, request)
        if error:
            return error
        order_id, created = result
        response = JsonResponse(analytics.order_detail(order_id), status=201 if created else 200)
        response["Location"] = f"/reports/orders/{order_id}"
        return response
    rows = analytics.sort_rows(analytics.order_rows(filters), request.GET.get("sort"),
                               analytics.ORDER_SORT_KEYS, "-id")
    return JsonResponse({"filters": filters.describe(), "count": len(rows), "orders": rows})


@require_http_methods(["GET"])
def order_report_detail(request, order_id):
    data = analytics.order_detail(order_id)
    if data is None:
        return JsonResponse({"error": f"Không có dữ liệu cho đơn hàng id={order_id}."}, status=404)
    return JsonResponse(data)


# ------------------------------------------------------------------ Giá vốn

def cost_dict(cost, names):
    return {
        "product_id": cost.product_id,
        "name": names.get(cost.product_id),
        "cost_price": float(cost.cost_price),
        "updated_at": cost.updated_at.isoformat(),
    }


@require_http_methods(["GET"])
def cost_list(request):
    names = dict(ProductSnapshot.objects.values_list("product_id", "name"))
    costs = [cost_dict(c, names) for c in ProductCost.objects.all()]
    missing = sorted(set(names) - {c["product_id"] for c in costs})
    return JsonResponse({"count": len(costs), "costs": costs, "products_missing_cost": missing})


@csrf_exempt
@require_http_methods(["GET", "PUT", "DELETE"])
def cost_detail(request, product_id):
    names = dict(ProductSnapshot.objects.filter(product_id=product_id).values_list("product_id", "name"))
    cost = ProductCost.objects.filter(pk=product_id).first()
    if request.method == "PUT":
        data, error = read_json(request)
        if error:
            return error
        value = parse_money(data.get("cost_price"))
        if value is None or set(data) != {"cost_price"}:
            return JsonResponse({"error": "Dữ liệu không hợp lệ.", "details": {
                "cost_price": "Bắt buộc và là trường duy nhất; số từ 0, tối đa 2 chữ số thập phân."}}, status=400)
        cost, created = ProductCost.objects.update_or_create(product_id=product_id, defaults={"cost_price": value})
        return JsonResponse(cost_dict(cost, names), status=201 if created else 200)
    if cost is None:
        return JsonResponse({"error": f"Sản phẩm id={product_id} chưa có giá vốn."}, status=404)
    if request.method == "DELETE":
        cost.delete()
        return JsonResponse({"message": f"Đã xóa giá vốn của sản phẩm id={product_id}."})
    return JsonResponse(cost_dict(cost, names))


# ------------------------------------------------------------------ Chi phí vận hành

def clean_expense(data):
    errors, cleaned = {}, {}
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 255:
        errors["name"] = "Bắt buộc, chuỗi 1–255 ký tự."
    else:
        cleaned["name"] = name.strip()
    amount = parse_money(data.get("amount"))
    if amount is None:
        errors["amount"] = "Bắt buộc, số từ 0, tối đa 2 chữ số thập phân."
    else:
        cleaned["amount"] = amount
    spent_on = data.get("spent_on")
    try:
        cleaned["spent_on"] = date.fromisoformat(spent_on) if spent_on is not None else timezone.localdate()
    except (TypeError, ValueError):
        errors["spent_on"] = "Định dạng YYYY-MM-DD."
    unknown = set(data) - {"name", "amount", "spent_on"}
    if unknown:
        errors["fields"] = "Trường không được hỗ trợ: " + ", ".join(sorted(unknown))
    if errors:
        raise analytics.FilterError(errors)
    return cleaned


@csrf_exempt
@require_http_methods(["GET", "POST"])
def expense_list(request):
    if request.method == "POST":
        data, error = read_json(request)
        if error:
            return error
        try:
            expense = Expense.objects.create(**clean_expense(data))
        except analytics.FilterError as exc:
            return JsonResponse({"error": "Dữ liệu không hợp lệ.", "details": exc.errors}, status=400)
        expense.refresh_from_db()
        response = JsonResponse(expense.to_dict(), status=201)
        response["Location"] = f"/reports/expenses/{expense.id}"
        return response
    try:
        filters = analytics.parse_filters(request.GET)
    except analytics.FilterError as exc:
        return bad_request(exc.errors)
    expenses = Expense.objects.all()
    if filters.date_from:
        expenses = expenses.filter(spent_on__gte=filters.date_from)
    if filters.date_to:
        expenses = expenses.filter(spent_on__lte=filters.date_to)
    rows = [e.to_dict() for e in expenses]
    return JsonResponse({
        "count": len(rows),
        "total": analytics.money(sum((e.amount for e in expenses), Decimal("0"))),
        "expenses": rows,
    })


@csrf_exempt
@require_http_methods(["GET", "DELETE"])
def expense_detail(request, expense_id):
    expense = Expense.objects.filter(pk=expense_id).first()
    if expense is None:
        return JsonResponse({"error": f"Không tìm thấy chi phí id={expense_id}."}, status=404)
    if request.method == "DELETE":
        expense.delete()
        return JsonResponse({"message": f"Đã xóa chi phí id={expense_id}."})
    return JsonResponse(expense.to_dict())
