from decimal import Decimal
from unittest import mock

import requests
from rest_framework.test import APITestCase

from .models import Order

TOKEN = "Bearer good-token"

# Kho giả của Product Service: id -> dữ liệu như GET /products/{id} của BTH3
PRODUCTS = {
    1: {"id": 1, "name": "Laptop", "price": 15000000.0, "quantity": 10},
    2: {"id": 2, "name": "Chuột", "price": 200000.5, "quantity": 3},
}


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code, self.body = status_code, body

    def json(self):
        return self.body


def fake_get(url, headers=None, timeout=None):
    if url.endswith("/auth"):
        if headers.get("Authorization") == TOKEN:
            return FakeResponse(200, {"authenticated": True, "user": {"IdUser": 7, "UserName": "admin"}})
        return FakeResponse(401, {"error": "Token không hợp lệ."})
    product_id = int(url.rstrip("/").rsplit("/", 1)[1])
    if product_id in PRODUCTS:
        return FakeResponse(200, PRODUCTS[product_id])
    return FakeResponse(404, {"error": "not found"})


@mock.patch("requests.get", side_effect=fake_get)
class OrderApiTests(APITestCase):
    def setUp(self):
        self.client.credentials(HTTP_AUTHORIZATION=TOKEN)

    def create_order(self, items=None):
        return self.client.post("/orders", {
            "customer_name": "Nguyễn Văn A",
            "customer_email": "a@example.com",
            "items": items or [{"product_id": 1, "quantity": 2}, {"product_id": 2, "quantity": 1}],
        }, format="json")

    # ---- Xác thực ----
    def test_missing_token_401(self, _):
        self.client.credentials()
        self.assertEqual(self.client.get("/orders").status_code, 401)

    def test_bad_token_401(self, _):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer bad")
        self.assertEqual(self.client.get("/orders").status_code, 401)

    def test_auth_service_down_503(self, get):
        get.side_effect = requests.ConnectionError()
        self.assertEqual(self.client.get("/orders").status_code, 503)

    # ---- Tạo / xem ----
    def test_create_order(self, _):
        resp = self.create_order()
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp["Location"], f"/orders/{resp.data['id']}")
        self.assertEqual(resp.data["status"], "pending")
        self.assertEqual(resp.data["created_by"], 7)
        self.assertEqual(Decimal(resp.data["total_amount"]), Decimal("30200000.50"))
        self.assertEqual(resp.data["items"][0]["product_name"], "Laptop")

    def test_create_out_of_stock_400(self, _):
        resp = self.create_order([{"product_id": 2, "quantity": 5}])
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)

    def test_create_unknown_product_404(self, _):
        self.assertEqual(self.create_order([{"product_id": 99, "quantity": 1}]).status_code, 404)
        self.assertEqual(Order.objects.count(), 0)

    def test_create_product_service_down_503(self, get):
        def down(url, headers=None, timeout=None):
            if url.endswith("/auth"):
                return fake_get(url, headers, timeout)
            raise requests.ConnectionError()
        get.side_effect = down
        self.assertEqual(self.create_order().status_code, 503)

    def test_create_invalid_400(self, _):
        resp = self.client.post("/orders", {"customer_name": "", "customer_email": "x", "items": []}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(set(resp.data), {"customer_name", "customer_email", "items"})
        resp = self.create_order([{"product_id": 1, "quantity": 1}, {"product_id": 1, "quantity": 1}])
        self.assertEqual(resp.status_code, 400)

    def test_list_and_detail(self, _):
        order_id = self.create_order().data["id"]
        resp = self.client.get("/orders")
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(len(resp.data["orders"][0]["items"]), 2)
        self.assertEqual(self.client.get(f"/orders/{order_id}").status_code, 200)
        self.assertEqual(self.client.get("/orders/999").status_code, 404)
        self.assertEqual(self.client.get("/orders?status=completed").data["count"], 0)
        self.assertEqual(self.client.get("/orders?status=abc").status_code, 400)

    # ---- Cập nhật ----
    def test_update_customer(self, _):
        order_id = self.create_order().data["id"]
        resp = self.client.put(f"/orders/{order_id}", {"customer_name": "Trần B"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["customer_name"], "Trần B")
        self.assertEqual(self.client.put(f"/orders/{order_id}", {}, format="json").status_code, 400)

    def test_items_add_update_delete(self, _):
        order = self.create_order([{"product_id": 1, "quantity": 1}]).data
        url = f"/orders/{order['id']}/items"
        resp = self.client.post(url, {"product_id": 2, "quantity": 2}, format="json")
        self.assertEqual(resp.status_code, 201)
        resp = self.client.post(url, {"product_id": 2, "quantity": 1}, format="json")  # cộng dồn = 3
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["items"][1]["quantity"], 3)
        self.assertEqual(self.client.post(url, {"product_id": 2, "quantity": 1}, format="json").status_code, 400)

        item_id = resp.data["items"][1]["id"]
        resp = self.client.put(f"{url}/{item_id}", {"quantity": 1}, format="json")
        self.assertEqual(Decimal(resp.data["total_amount"]), Decimal("15200000.50"))
        self.assertEqual(self.client.put(f"{url}/{item_id}", {"quantity": 9}, format="json").status_code, 400)

        resp = self.client.delete(f"{url}/{item_id}")
        self.assertEqual(Decimal(resp.data["total_amount"]), Decimal("15000000.00"))
        last_id = resp.data["items"][0]["id"]
        self.assertEqual(self.client.delete(f"{url}/{last_id}").status_code, 400)
        self.assertEqual(self.client.get(url).data["count"], 1)

    # ---- Trạng thái ----
    def test_status_flow(self, _):
        order_id = self.create_order().data["id"]
        url = f"/orders/{order_id}/status"
        self.assertEqual(self.client.put(url, {"status": "abc"}, format="json").status_code, 400)
        resp = self.client.patch(url, {"status": "completed"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "completed")
        self.assertEqual(self.client.put(url, {"status": "canceled"}, format="json").status_code, 400)
        # Đơn đã hoàn thành: không sửa, không xóa
        self.assertEqual(self.client.put(f"/orders/{order_id}", {"customer_name": "X"}, format="json").status_code, 400)
        self.assertEqual(self.client.delete(f"/orders/{order_id}").status_code, 400)

    # ---- Quy trình bài 6 ----
    def new_order(self):
        resp = self.client.post("/orders", {"customer_name": "A", "customer_email": "a@example.com"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        return resp.data["id"]

    def add_items(self, order_id, *items):
        return self.client.post("/order_items", {"order_id": order_id, "items": [
            dict(zip(("product_id", "quantity", "unit_price"), item)) for item in items]}, format="json")

    def test_order_items_flow(self, _):
        order_id = self.new_order()
        resp = self.add_items(order_id, (1, 2, 15000000), (2, 3, "200000.50"))
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(Decimal(resp.data["total_amount"]), Decimal("30600001.50"))
        self.assertEqual(self.add_items(order_id, (1, 1, 15000000)).status_code, 409)  # đã có trong đơn
        # Kho đã bị trừ hết vẫn hoàn thành được đơn
        with mock.patch.dict(PRODUCTS, {2: {**PRODUCTS[2], "quantity": 0}}):
            resp = self.client.put(f"/orders/{order_id}", {"status": "completed"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["status"], "completed")
        self.assertEqual(self.client.put(f"/orders/{order_id}", {"status": "pending"}, format="json").status_code, 400)
        self.assertEqual(self.add_items(order_id, (1, 1, 15000000)).status_code, 400)

    def test_order_items_errors_write_nothing(self, _):
        order_id = self.new_order()
        self.assertEqual(self.add_items(order_id, (1, 1, 15000000), (2, 1, 1)).status_code, 409)  # sai giá
        self.assertEqual(self.add_items(order_id, (1, 1, 15000000), (2, 4, "200000.50")).status_code, 400)  # hết hàng
        self.assertEqual(self.add_items(order_id, (99, 1, 1)).status_code, 404)
        self.assertEqual(self.add_items(999, (1, 1, 15000000)).status_code, 404)
        self.assertEqual(self.add_items(order_id).status_code, 400)
        self.assertEqual(Order.objects.get(pk=order_id).items.count(), 0)

    def test_empty_order_cannot_complete(self, _):
        url = f"/orders/{self.new_order()}"
        self.assertEqual(self.client.put(url, {"status": "completed"}, format="json").status_code, 400)
        self.assertEqual(self.client.put(url, {"status": "canceled"}, format="json").status_code, 200)

    # ---- Xóa ----
    def test_cancel_then_delete(self, _):
        order_id = self.create_order().data["id"]
        self.client.put(f"/orders/{order_id}/status", {"status": "canceled"}, format="json")
        self.assertEqual(self.client.delete(f"/orders/{order_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/orders/{order_id}").status_code, 404)
