from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings


class ProductServiceError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def get_product(product_id, auth_header=None):
    """Gọi GET /products/{id} của Product Service (BTH3). Trả {id, name, price, quantity}."""
    url = settings.PRODUCT_SERVICE_URL + settings.PRODUCT_DETAIL_PATH.format(id=product_id)
    headers = {"Accept": "application/json"}
    if auth_header:
        headers["Authorization"] = auth_header
    try:
        resp = requests.get(url, headers=headers, timeout=settings.SERVICE_TIMEOUT)
    except requests.RequestException:
        raise ProductServiceError("Không kết nối được Product Service.", 503)

    if resp.status_code == 404:
        raise ProductServiceError(f"Sản phẩm id={product_id} không tồn tại.", 404)
    if resp.status_code == 401:
        raise ProductServiceError("Product Service từ chối token.", 401)
    if resp.status_code != 200:
        raise ProductServiceError(f"Product Service trả lỗi HTTP {resp.status_code}.", 502)

    try:
        data = resp.json()
        return {
            "id": product_id,
            "name": str(data["name"]),
            "price": Decimal(str(data["price"])),
            "quantity": int(data["quantity"]),
        }
    except (ValueError, KeyError, TypeError, InvalidOperation):
        raise ProductServiceError("Product Service trả dữ liệu không hợp lệ.", 502)


def check_stock(product_id, quantity, auth_header=None):
    """Kiểm tra tồn kho đủ `quantity`; trả thông tin sản phẩm (tên, giá) để lưu vào đơn."""
    product = get_product(product_id, auth_header)
    if product["quantity"] < quantity:
        raise ProductServiceError(
            f"Sản phẩm '{product['name']}' (id={product_id}) chỉ còn {product['quantity']}, "
            f"không đủ {quantity}.",
            400,
        )
    return product
