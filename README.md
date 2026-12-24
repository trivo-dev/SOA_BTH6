# Bài thực hành 6 — Kết nối quy trình và kiểm thử các dịch vụ

Quy trình bán hàng nối bốn dịch vụ của các bài trước, có giao diện web và bộ kiểm thử Postman.

| Thành phần | Cổng | Mã nguồn | Cơ sở dữ liệu |
|---|---|---|---|
| Auth Service | 8000 | `BTH2` (giữ nguyên) | SQLite của BTH2 |
| Product Service | 8001 | `BTH3` (giữ nguyên) | PostgreSQL `bth6_product_db` |
| Order Service | 8002 | `BTH6/order_service` (nâng cấp từ BTH4) | PostgreSQL `bth6_order_db` |
| Report Service | 8003 | `BTH6/report_service` (nâng cấp từ BTH5) | PostgreSQL `bth6_report_db` |
| Giao diện web | 8080 | `BTH6/client` | không có |

## Chạy

Cần PostgreSQL đang chạy (`postgres` / `123456`), các thư mục BTH2 đến BTH5 nằm cạnh BTH6 và đã có môi trường ảo.

```powershell
cd D:\SOA\BTH6
python run.py setup    # lần đầu: tạo database, migrate, nạp 5 sản phẩm mẫu
python run.py          # chạy tất cả và mở http://localhost:8080, Ctrl+C để dừng
```

Đăng nhập **admin / 123456**. Nếu báo cổng đang được dùng, hãy dừng các service đang chạy của bài trước.

Order Service dùng môi trường ảo của BTH4, Report Service dùng của BTH5. Muốn tách riêng thì tạo `venv` trong
`order_service` hoặc `report_service` rồi cài `requirements.txt`; `run.py` sẽ ưu tiên dùng.

## Quy trình

| Bước | API | Ghi chú |
|---|---|---|
| 0. Đăng nhập | `POST :8000/` | Lấy token, gửi kèm mọi API sau |
| 1. Chọn sản phẩm | `GET :8001/products` | |
| 2. Tạo đơn | `POST :8002/orders` | Đơn `pending`, chưa có sản phẩm |
| 3. Thêm sản phẩm | `POST :8002/order_items` | Kiểm tra tồn kho và giá |
| 4. Trừ kho | `PUT :8001/products/{id}` | Số lượng mới = tồn kho − số lượng đặt |
| 5. Thanh toán, giao xong | `PUT :8002/orders/{id}` | `{"status": "completed"}` |
| 6. Tạo báo cáo | `POST :8003/reports/orders`, rồi `POST :8003/reports/products` | |
| 7. Thống kê | `GET :8003/reports/orders[/{id}]`, `GET :8003/reports/products[/{id}]` | |

Nếu bước 3 hoặc 4 lỗi, giao diện trả lại phần kho đã trừ và chuyển đơn sang `canceled`.
Hủy một đơn `pending` cũng trả hàng về kho.

### Tham số

```jsonc
// POST /orders
{"customer_name": "Nguyễn Văn A", "customer_email": "a@example.com"}

// POST /order_items
{"order_id": 1, "items": [{"product_id": 1, "quantity": 2, "unit_price": 15990000}]}

// POST /reports/orders và POST /reports/products (cùng một body)
{"order_id": 1, "items": [{"product_id": 1, "total_sold": 2, "revenue": 15990000, "cost": 13200000}]}
```

Theo đề, `revenue` gửi lên là **đơn giá** lúc đặt hàng và `cost` là **giá gốc** của một sản phẩm. Trong kết quả
thống kê, `revenue` và `cost` là **tổng** của số lượng đã bán, `profit = revenue − cost`.

### Quy tắc nghiệp vụ

- `unit_price` khác giá hiện tại của Product Service: 409. Không đủ hàng: 400.
- Trạng thái: `pending` → `completed` hoặc `canceled`. Đơn chưa có sản phẩm không thể hoàn thành.
- Chỉ tạo báo cáo cho đơn `completed`. Số liệu được đối chiếu với đơn thật ở Order Service, sai thì trả 409.
- Tạo báo cáo lại cho cùng một đơn không làm số liệu cộng dồn.
- Phải tạo báo cáo đơn hàng trước báo cáo sản phẩm.

## Thay đổi so với bài trước

- **BTH4:** thêm `POST /order_items`; `POST /orders` cho phép bỏ `items`; `PUT /orders/{id}` nhận `status`;
  bỏ kiểm tra tồn kho khi hoàn thành, vì kho đã được trừ lúc đặt hàng.
- **BTH5:** thêm `POST /reports/orders` và `POST /reports/products` (`reports/recording.py`).

## Kiểm thử

**Postman:** chạy hệ thống, import `BTH6.postman_collection.json`, chọn **Run collection**. Các biến token, mã đơn,
mã sản phẩm được lưu tự động. Mỗi tài khoản chỉ có một token hiện hành, nên đăng nhập ở Postman sẽ làm giao diện
web phải đăng nhập lại, và ngược lại.

**Unit test:**

```powershell
cd D:\SOA\BTH6\order_service
..\..\BTH4\order_service\venv\Scripts\python.exe manage.py test orders
cd ..\report_service
..\..\BTH5\venv\Scripts\python.exe manage.py test
```

**Trên giao diện:** mục "Các API đã gọi" ở cuối trang liệt kê từng API và mã trạng thái trả về.

## Giới hạn

- `PUT /products/{id}` ghi số lượng tuyệt đối, nên hai khách đặt cùng một sản phẩm đúng cùng lúc có thể trừ kho sai.
  Cách xử lý triệt để là thêm API trừ kho nguyên tử ở Product Service.
- Nếu đóng trình duyệt giữa bước 3 và 4, đơn vẫn `pending` dù kho chưa trừ; hủy đơn đó sẽ cộng dư vào kho.
- Lợi nhuận tính theo giá gốc mới nhất của sản phẩm, kể cả với đơn cũ (giữ cách tính của BTH5).
