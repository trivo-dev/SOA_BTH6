import json
from datetime import timedelta
from unittest import mock
from django.test import TestCase, override_settings
from django.utils import timezone
from . import clients
from .models import Expense, OrderRecord, ProductCost, ProductSnapshot

AUTH_OK = (200, {"authenticated": True, "user": {"IdUser": 1, "UserName": "admin"}})
HEADERS = {"HTTP_AUTHORIZATION": "Bearer test-token"}

PRODUCTS = {"count": 2, "products": [
    {"id": 1, "name": "Laptop", "price": 100.0, "quantity": 5},
    {"id": 2, "name": "Chuột", "price": 50.0, "quantity": 0},
]}


def orders_payload():
    now = timezone.now()
    # Dùng tên trường giống model của BTH4 (create_at, total_price...).
    return [
        {"id": 1, "customer_name": "An", "status": "completed", "total_amount": "250.00",
         "create_at": now.isoformat(), "items": [
             {"product_id": 1, "product_name": "Laptop", "quantity": 2, "unit_price": "100.00", "total_price": "200.00"},
             {"product_id": 2, "product_name": "Chuột", "quantity": 1, "unit_price": "50.00"},
         ]},
        {"id": 2, "customer_name": "Bình", "status": "canceled", "total_amount": "100.00",
         "create_at": now.isoformat(), "items": [
             {"product_id": 1, "product_name": "Laptop", "quantity": 1, "unit_price": "100.00", "total_price": "100.00"},
         ]},
        {"id": 3, "customer_name": "Cường", "status": "pending", "total_amount": "100.00",
         "created_at": (now - timedelta(days=40)).isoformat(), "items": [
             {"product_id": 2, "product_name": "Chuột", "quantity": 2, "unit_price": "50.00", "total_price": "100.00"},
         ]},
    ]


@mock.patch("reports.clients.verify_token", return_value=AUTH_OK)
class AuthTests(TestCase):
    def test_missing_token(self, verify):
        response = self.client.get("/reports/summary")
        self.assertEqual(response.status_code, 401)
        verify.assert_not_called()

    def test_invalid_token(self, verify):
        verify.return_value = (401, {"error": "Token hết hạn."})
        response = self.client.get("/reports/summary", **HEADERS)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "Token hết hạn.")

    def test_auth_service_down(self, verify):
        verify.side_effect = clients.ServiceUnavailable("down")
        self.assertEqual(self.client.get("/reports/summary", **HEADERS).status_code, 503)


class ReportTestCase(TestCase):
    def setUp(self):
        patcher = mock.patch("reports.clients.verify_token", return_value=AUTH_OK)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, url):
        return self.client.get(url, **HEADERS)

    def send(self, method, url, data):
        return getattr(self.client, method)(url, json.dumps(data), content_type="application/json", **HEADERS)

    def sync(self):
        with mock.patch("reports.clients.fetch_products", return_value=PRODUCTS["products"]), \
             mock.patch("reports.clients.fetch_orders", return_value=orders_payload()):
            response = self.client.post("/reports/sync", **HEADERS)
        self.assertEqual(response.status_code, 200, response.content)
        ProductCost.objects.create(product_id=1, cost_price=60)


class SyncTests(ReportTestCase):
    def test_sync_stores_copies(self):
        self.sync()
        self.assertEqual(ProductSnapshot.objects.count(), 2)
        self.assertEqual(OrderRecord.objects.count(), 3)
        item = OrderRecord.objects.get(pk=1).items.get(product_id=2)
        self.assertEqual(item.total_price, 50)  # tự tính khi thiếu total_price
        self.assertIsNotNone(OrderRecord.objects.get(pk=1).ordered_at)  # đọc được create_at

    def test_resync_removes_deleted_records(self):
        self.sync()
        with mock.patch("reports.clients.fetch_products", return_value=PRODUCTS["products"][:1]), \
             mock.patch("reports.clients.fetch_orders", return_value=orders_payload()[:1]):
            self.client.post("/reports/sync", **HEADERS)
        self.assertEqual(ProductSnapshot.objects.count(), 1)
        self.assertEqual(OrderRecord.objects.count(), 1)
        self.assertTrue(ProductCost.objects.filter(product_id=1).exists())  # dữ liệu riêng được giữ

    def test_partial_failure_keeps_old_data(self):
        self.sync()
        with mock.patch("reports.clients.fetch_products", return_value=PRODUCTS["products"]), \
             mock.patch("reports.clients.fetch_orders", side_effect=clients.ServiceUnavailable("x")):
            response = self.client.post("/reports/sync", **HEADERS)
        self.assertEqual(response.status_code, 207)
        self.assertFalse(response.json()["results"]["orders"]["ok"])
        self.assertEqual(OrderRecord.objects.count(), 3)

    def test_invalid_payload(self):
        with mock.patch("reports.clients.fetch_products", return_value=[{"name": "không có id"}]):
            response = self.client.post("/reports/sync?source=products", **HEADERS)
        self.assertEqual(response.status_code, 502)

    def test_fetch_list_formats(self):
        responses = {
            "http://x/a": (200, {"results": [{"id": 1}], "next": "/b"}),
            "http://x/b": (200, {"results": [{"id": 2}], "next": None}),
        }
        with mock.patch("reports.clients._get", side_effect=lambda url, auth: responses[url]):
            rows = clients._fetch_list("http://x/a", "Bearer t", ("orders",), "Order Service")
        self.assertEqual([r["id"] for r in rows], [1, 2])


class ReportViewTests(ReportTestCase):
    def setUp(self):
        super().setUp()
        self.sync()

    def test_summary_default_counts_completed_only(self):
        data = self.get("/reports/summary").json()
        self.assertEqual(data["inventory"]["stock_quantity"], 5)
        self.assertEqual(data["inventory"]["stock_value"], 500.0)
        self.assertEqual(data["inventory"]["out_of_stock"], 1)
        self.assertEqual(data["sales"]["order_count"], 1)
        self.assertEqual(data["sales"]["sold_quantity"], 3)
        self.assertEqual(data["sales"]["revenue"], 250.0)
        self.assertEqual(data["costs"]["cost_of_goods_sold"], 120.0)
        self.assertEqual(data["profit"]["gross_profit"], 130.0)
        self.assertEqual(data["profit"]["gross_margin_percent"], 52.0)
        self.assertEqual(data["warnings"]["products_missing_cost"], [2])

    def test_summary_with_expenses_and_status_all(self):
        Expense.objects.create(name="Mặt bằng", amount=30, spent_on=timezone.localdate())
        data = self.get("/reports/summary?status=all").json()
        self.assertEqual(data["sales"]["revenue"], 350.0)  # completed + pending, bỏ canceled
        self.assertEqual(data["costs"]["operating_expenses"], 30.0)
        self.assertEqual(data["profit"]["net_profit"], 200.0)

    def test_date_filter(self):
        today = timezone.localdate()
        data = self.get(f"/reports/summary?status=pending&to={today - timedelta(days=30)}").json()
        self.assertEqual(data["sales"]["revenue"], 100.0)
        data = self.get(f"/reports/summary?status=pending&from={today}").json()
        self.assertEqual(data["sales"]["revenue"], 0.0)

    def test_invalid_filters(self):
        self.assertEqual(self.get("/reports/summary?from=2026-13-01").status_code, 400)
        self.assertEqual(self.get("/reports/summary?from=2026-02-01&to=2026-01-01").status_code, 400)
        self.assertEqual(self.get("/reports/products?sort=abc").status_code, 400)

    def test_product_report(self):
        rows = {r["product_id"]: r for r in self.get("/reports/products").json()["products"]}
        self.assertEqual(rows[1]["sold_quantity"], 2)
        self.assertEqual(rows[1]["revenue"], 200.0)
        self.assertEqual(rows[1]["cost"], 120.0)
        self.assertEqual(rows[1]["profit"], 80.0)
        self.assertEqual(rows[1]["stock_quantity"], 5)
        self.assertTrue(rows[2]["cost_missing"])
        first = self.get("/reports/products?sort=-revenue").json()["products"][0]
        self.assertEqual(first["product_id"], 1)

    def test_product_detail(self):
        data = self.get("/reports/products/1?status=all").json()
        self.assertEqual([o["order_id"] for o in data["orders"]], [1])
        self.assertEqual(self.get("/reports/products/999").status_code, 404)

    def test_order_report(self):
        data = self.get("/reports/orders?status=completed,canceled").json()
        self.assertEqual([o["order_id"] for o in data["orders"]], [2, 1])
        detail = self.get("/reports/orders/1").json()
        self.assertEqual(detail["revenue"], 250.0)
        self.assertEqual(detail["cost"], 120.0)
        self.assertEqual(len(detail["items"]), 2)
        self.assertEqual(self.get("/reports/orders/999").status_code, 404)

    def test_inventory(self):
        data = self.get("/reports/inventory?low_stock=0").json()
        self.assertEqual([p["product_id"] for p in data["products"]], [2])
        self.assertEqual(self.get("/reports/inventory?low_stock=-1").status_code, 400)


class CostAndExpenseTests(ReportTestCase):
    def test_cost_crud(self):
        self.assertEqual(self.send("put", "/reports/costs/7", {"cost_price": 12.5}).status_code, 201)
        self.assertEqual(self.send("put", "/reports/costs/7", {"cost_price": 13}).json()["cost_price"], 13.0)
        self.assertEqual(self.send("put", "/reports/costs/7", {"cost_price": -1}).status_code, 400)
        self.assertEqual(self.get("/reports/costs/7").status_code, 200)
        self.assertEqual(self.client.delete("/reports/costs/7", **HEADERS).status_code, 200)
        self.assertEqual(self.get("/reports/costs/7").status_code, 404)

    def test_expense_crud(self):
        response = self.send("post", "/reports/expenses", {"name": "Điện", "amount": 1000, "spent_on": "2026-11-01"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.send("post", "/reports/expenses", {"name": "", "amount": "x"}).status_code, 400)
        listing = self.get("/reports/expenses?from=2026-11-01&to=2026-11-30").json()
        self.assertEqual(listing["total"], 1000.0)
        expense_id = response.json()["id"]
        self.assertEqual(self.client.delete(f"/reports/expenses/{expense_id}", **HEADERS).status_code, 200)

    def test_wrong_content_type(self):
        response = self.client.put("/reports/costs/1", "cost_price=1", content_type="text/plain", **HEADERS)
        self.assertEqual(response.status_code, 415)


class RecordingTests(ReportTestCase):
    """Bài 6: POST /reports/orders và POST /reports/products."""

    BODY = {"order_id": 1, "items": [
        {"product_id": 1, "total_sold": 2, "revenue": 100, "cost": 60},
        {"product_id": 2, "total_sold": 1, "revenue": 50, "cost": 20},
    ]}

    def setUp(self):
        super().setUp()
        orders = {o["id"]: o for o in orders_payload()}
        for name, kwargs in (("fetch_order", {"side_effect": lambda oid, auth: orders.get(oid)}),
                             ("fetch_products", {"return_value": PRODUCTS["products"]})):
            patcher = mock.patch(f"reports.clients.{name}", **kwargs)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_create_reports(self):
        response = self.send("post", "/reports/orders", self.BODY)
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual((data["revenue"], data["cost"], data["profit"]), (250.0, 140.0, 110.0))
        # Gọi lại không cộng dồn
        self.assertEqual(self.send("post", "/reports/orders", self.BODY).status_code, 200)

        response = self.send("post", "/reports/products", self.BODY)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual([p["profit"] for p in response.json()["products"]], [80.0, 30.0])
        self.assertEqual(self.get("/reports/orders/1").json()["profit"], 110.0)
        product = self.get("/reports/products/1").json()
        self.assertEqual((product["sold_quantity"], product["revenue"], product["stock_quantity"]), (2, 200.0, 5))

    def test_products_need_order_report_first(self):
        self.assertEqual(self.send("post", "/reports/products", self.BODY).status_code, 409)

    def test_rejects_wrong_numbers(self):
        for change in ({"total_sold": 3}, {"revenue": 200}, {"product_id": 9}):
            body = {"order_id": 1, "items": [{**self.BODY["items"][0], **change}, self.BODY["items"][1]]}
            self.assertEqual(self.send("post", "/reports/orders", body).status_code, 409, change)
        self.assertEqual(self.send("post", "/reports/orders", {"order_id": 1, "items": []}).status_code, 400)
        bad = {"order_id": 1, "items": [{"product_id": 1, "total_sold": 2, "revenue": 100}]}
        self.assertEqual(self.send("post", "/reports/orders", bad).status_code, 400)
        self.assertEqual(OrderRecord.objects.count(), 0)

    def test_order_state_and_failures(self):
        self.assertEqual(self.send("post", "/reports/orders", {**self.BODY, "order_id": 3}).status_code, 409)
        self.assertEqual(self.send("post", "/reports/orders", {**self.BODY, "order_id": 99}).status_code, 404)
        self.fetch_order.side_effect = clients.ServiceUnavailable("down")
        self.assertEqual(self.send("post", "/reports/orders", self.BODY).status_code, 503)
