"""Gọi các service khác qua HTTP. Report Service không truy cập database của service khác."""
import json
import urllib.error
import urllib.parse
import urllib.request
from django.conf import settings


class ServiceUnavailable(Exception):
    pass


class ServiceError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def _get(url, authorization):
    request = urllib.request.Request(
        url, headers={"Authorization": authorization, "Accept": "application/json"}, method="GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.SERVICE_TIMEOUT) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read() or b"{}")
        except ValueError:
            body = {}
        return error.code, body
    except ValueError as error:
        raise ServiceError(f"{url} trả dữ liệu không phải JSON.") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ServiceUnavailable(str(error)) from error


def verify_token(authorization):
    """GET /auth của Auth Service (bài 2). Trả (status, body)."""
    try:
        return _get(settings.AUTH_SERVICE_URL, authorization)
    except ServiceError as error:
        raise ServiceUnavailable(str(error)) from error


def _fetch_list(url, authorization, keys, service_name):
    """Lấy danh sách; hỗ trợ trả về dạng [..], {"<key>": [..]} và phân trang {"results", "next"}."""
    rows, seen = [], set()
    while url and url not in seen:
        seen.add(url)
        status, body = _get(url, authorization)
        if status == 401:
            raise ServiceError(f"{service_name} từ chối token.", 401)
        if status != 200:
            raise ServiceError(f"{service_name} trả lỗi HTTP {status}.", 502)
        if isinstance(body, list):
            return rows + body
        page = next((body[k] for k in (*keys, "results", "data") if isinstance(body.get(k), list)), None)
        if page is None:
            raise ServiceError(f"{service_name} trả dữ liệu không đúng định dạng danh sách.", 502)
        rows.extend(page)
        next_url = body.get("next")
        url = urllib.parse.urljoin(url, next_url) if isinstance(next_url, str) and next_url else None
    return rows


def fetch_products(authorization):
    """GET /products của Product Service (bài 3)."""
    return _fetch_list(settings.PRODUCT_SERVICE_URL, authorization, ("products",), "Product Service")


def fetch_order(order_id, authorization):
    """GET /orders/{id} của Order Service. Trả None nếu đơn không tồn tại."""
    status, body = _get(f"{settings.ORDER_SERVICE_URL}/{order_id}", authorization)
    if status == 404:
        return None
    if status != 200:
        raise ServiceError(f"Order Service trả lỗi HTTP {status}.", 401 if status == 401 else 502)
    return body


def fetch_orders(authorization):
    """GET /orders của Order Service (bài 4), mỗi đơn kèm danh sách items."""
    return _fetch_list(settings.ORDER_SERVICE_URL, authorization, ("orders",), "Order Service")
