from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Order, OrderItem
from .product_client import ProductServiceError, check_stock
from .serializers import (
    ItemInputSerializer,
    ItemQuantitySerializer,
    OrderCreateSerializer,
    OrderItemsCreateSerializer,
    OrderItemSerializer,
    OrderSerializer,
    OrderStatusSerializer,
    OrderUpdateSerializer,
)

# Chuyển trạng thái hợp lệ: completed và canceled là trạng thái cuối.
ALLOWED_TRANSITIONS = {
    Order.Status.PENDING: {Order.Status.COMPLETED, Order.Status.CANCELED},
    Order.Status.COMPLETED: set(),
    Order.Status.CANCELED: set(),
}


class ApiError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def error_response(exc):
    return Response({"detail": str(exc)}, status=exc.status_code)


def get_order(order_id, lock=False):
    qs = Order.objects.select_for_update() if lock else Order.objects
    order = qs.filter(pk=order_id).first()
    if order is None:
        raise ApiError(f"Không tìm thấy đơn hàng id={order_id}.", 404)
    return order


def get_item(order, item_id):
    item = order.items.filter(pk=item_id).first()
    if item is None:
        raise ApiError(f"Đơn hàng id={order.id} không có dòng sản phẩm id={item_id}.", 404)
    return item


def ensure_pending(order, action="sửa"):
    if order.status != Order.Status.PENDING:
        raise ApiError(f"Chỉ {action} được đơn hàng ở trạng thái pending (hiện tại: {order.status}).", 400)


def change_status(order, new_status):
    """Đổi trạng thái đơn đã khóa. Kho được trừ ngay sau khi thêm sản phẩm vào đơn
    (PUT /products/{id}), nên lúc hoàn thành không kiểm tra lại tồn kho."""
    if new_status not in ALLOWED_TRANSITIONS[order.status]:
        raise ApiError(f"Không chuyển được trạng thái từ {order.status} sang {new_status}.", 400)
    if new_status == Order.Status.COMPLETED and not order.items.exists():
        raise ApiError("Đơn hàng chưa có sản phẩm nên không thể hoàn thành.", 400)
    order.status = new_status


def auth_header(request):
    return request.headers.get("Authorization")


def order_data(order):
    order = Order.objects.prefetch_related("items").get(pk=order.pk)
    return OrderSerializer(order).data


class OrderListView(APIView):
    """GET /orders: danh sách đơn (lọc ?status=...). POST /orders: tạo đơn mới."""

    def get(self, request):
        orders = Order.objects.prefetch_related("items")
        status_filter = request.query_params.get("status")
        if status_filter:
            statuses = [s.strip().lower() for s in status_filter.split(",") if s.strip()]
            invalid = set(statuses) - set(Order.Status.values)
            if invalid:
                return Response({"detail": f"Trạng thái không hợp lệ: {', '.join(sorted(invalid))}."}, status=400)
            orders = orders.filter(status__in=statuses)
        data = OrderSerializer(orders, many=True).data
        return Response({"count": len(data), "orders": data})

    def post(self, request):
        serializer = OrderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # Kiểm tra tồn kho của mọi sản phẩm qua Product Service trước khi ghi database.
        try:
            products = [
                (item, check_stock(item["product_id"], item["quantity"], auth_header(request)))
                for item in data["items"]
            ]
        except ProductServiceError as exc:
            return error_response(exc)

        with transaction.atomic():
            order = Order.objects.create(
                customer_name=data["customer_name"],
                customer_email=data["customer_email"],
                created_by=getattr(request.user, "id", None),
            )
            for item, product in products:
                OrderItem.objects.create(
                    order=order,
                    product_id=item["product_id"],
                    product_name=product["name"],
                    quantity=item["quantity"],
                    unit_price=product["price"],
                )
            order.recalculate_total()

        response = Response(order_data(order), status=status.HTTP_201_CREATED)
        response["Location"] = f"/orders/{order.id}"
        return response


class OrderDetailView(APIView):
    """GET / PUT (thông tin khách hàng, trạng thái) / DELETE /orders/{id}."""

    def get(self, request, order_id):
        try:
            return Response(order_data(get_order(order_id)))
        except ApiError as exc:
            return error_response(exc)

    def put(self, request, order_id):
        serializer = OrderUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                order = get_order(order_id, lock=True)
                data = dict(serializer.validated_data)
                new_status = data.pop("status", None)
                if data:
                    ensure_pending(order)
                for field, value in data.items():
                    setattr(order, field, value)
                if new_status is not None:
                    change_status(order, new_status)
                order.save()
        except ApiError as exc:
            return error_response(exc)
        return Response(order_data(order))

    def delete(self, request, order_id):
        try:
            with transaction.atomic():
                order = get_order(order_id, lock=True)
                if order.status == Order.Status.COMPLETED:
                    raise ApiError("Không xóa được đơn đã hoàn thành (completed).", 400)
                order.delete()
        except ApiError as exc:
            return error_response(exc)
        return Response({"detail": f"Đã xóa đơn hàng id={order_id}."})


class OrderStatusView(APIView):
    """PUT/PATCH /orders/{id}/status: pending → completed | canceled."""

    def put(self, request, order_id):
        serializer = OrderStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                order = get_order(order_id, lock=True)
                change_status(order, serializer.validated_data["status"])
                order.save(update_fields=["status", "updated_at"])
        except ApiError as exc:
            return error_response(exc)
        return Response(order_data(order))

    patch = put


class OrderItemListView(APIView):
    """GET /orders/{id}/items: các sản phẩm trong đơn. POST: thêm sản phẩm vào đơn."""

    def get(self, request, order_id):
        try:
            order = get_order(order_id)
        except ApiError as exc:
            return error_response(exc)
        data = OrderItemSerializer(order.items.all(), many=True).data
        return Response({"count": len(data), "items": data})

    def post(self, request, order_id):
        serializer = ItemInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product_id = serializer.validated_data["product_id"]
        quantity = serializer.validated_data["quantity"]
        try:
            order = get_order(order_id)
            ensure_pending(order)
            existing = order.items.filter(product_id=product_id).first()
            total_quantity = quantity + (existing.quantity if existing else 0)
            product = check_stock(product_id, total_quantity, auth_header(request))

            with transaction.atomic():
                order = get_order(order_id, lock=True)
                ensure_pending(order)
                item, created = OrderItem.objects.get_or_create(
                    order=order,
                    product_id=product_id,
                    defaults={"product_name": product["name"], "quantity": quantity, "unit_price": product["price"]},
                )
                if not created:  # sản phẩm đã có trong đơn: cộng thêm số lượng
                    item.quantity += quantity
                    item.save()
                order.recalculate_total()
        except (ApiError, ProductServiceError) as exc:
            return error_response(exc)
        return Response(order_data(order), status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class OrderItemDetailView(APIView):
    """PUT /orders/{id}/items/{item_id}: đổi số lượng. DELETE: bỏ sản phẩm khỏi đơn."""

    def put(self, request, order_id, item_id):
        serializer = ItemQuantitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        quantity = serializer.validated_data["quantity"]
        try:
            order = get_order(order_id)
            ensure_pending(order)
            item = get_item(order, item_id)
            check_stock(item.product_id, quantity, auth_header(request))

            with transaction.atomic():
                order = get_order(order_id, lock=True)
                ensure_pending(order)
                item = get_item(order, item_id)
                item.quantity = quantity
                item.save()
                order.recalculate_total()
        except (ApiError, ProductServiceError) as exc:
            return error_response(exc)
        return Response(order_data(order))

    def delete(self, request, order_id, item_id):
        try:
            with transaction.atomic():
                order = get_order(order_id, lock=True)
                ensure_pending(order)
                item = get_item(order, item_id)
                if order.items.count() == 1:
                    raise ApiError("Đơn hàng phải còn ít nhất một sản phẩm; muốn bỏ hết hãy hủy đơn.", 400)
                item.delete()
                order.recalculate_total()
        except ApiError as exc:
            return error_response(exc)
        return Response(order_data(order))


class OrderItemsCreateView(APIView):
    """POST /order_items: thêm danh sách sản phẩm (product_id, quantity, unit_price) vào đơn."""

    def post(self, request):
        serializer = OrderItemsCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order_id = serializer.validated_data["order_id"]
        items = serializer.validated_data["items"]
        try:
            ensure_pending(get_order(order_id))
            products = {}
            for item in items:
                product = check_stock(item["product_id"], item["quantity"], auth_header(request))
                # Không tin giá client gửi lên: phải trùng giá hiện tại của Product Service.
                if product["price"] != item["unit_price"]:
                    raise ApiError(
                        f"Giá sản phẩm '{product['name']}' (id={item['product_id']}) hiện là "
                        f"{product['price']}, khác giá gửi lên {item['unit_price']}.", 409)
                products[item["product_id"]] = product

            with transaction.atomic():
                order = get_order(order_id, lock=True)
                ensure_pending(order)
                existing = order.items.filter(product_id__in=products).values_list("product_id", flat=True)
                if existing:
                    ids = ", ".join(str(pid) for pid in sorted(existing))
                    raise ApiError(f"Sản phẩm đã có trong đơn hàng: {ids}.", 409)
                for item in items:
                    OrderItem.objects.create(
                        order=order, product_name=products[item["product_id"]]["name"], **item)
                order.recalculate_total()
        except (ApiError, ProductServiceError) as exc:
            return error_response(exc)
        return Response(order_data(order), status=status.HTTP_201_CREATED)
