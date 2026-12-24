"""Cài đặt và chạy toàn bộ hệ thống bán hàng của bài 6 (chỉ dùng thư viện chuẩn).

    python run.py setup   # lần đầu: tạo database, migrate, nạp sản phẩm mẫu
    python run.py         # chạy 4 dịch vụ + giao diện, Ctrl+C để dừng
"""
import os
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOA = ROOT.parent
CLIENT_PORT = 8080

# Tên database riêng của bài 6 để không lẫn với dữ liệu của các bài trước.
ENV = {
    **os.environ,
    "PYTHONUTF8": "1",
    "PRODUCT_DB_NAME": "bth6_product_db",
    "DB_NAME": "bth6_order_db",
    "REPORT_DB_NAME": "bth6_report_db",
}
DATABASES = [ENV["PRODUCT_DB_NAME"], ENV["DB_NAME"], ENV["REPORT_DB_NAME"]]


def python(*candidates):
    for folder in candidates:
        exe = folder / "Scripts" / "python.exe"
        if exe.exists():
            return str(exe)
    sys.exit(f"Không tìm thấy môi trường ảo: {candidates[-1]}. Xem mục Cài đặt trong README.md.")


# (tên, thư mục, python của môi trường ảo, cổng)
SERVICES = [
    ("Auth", SOA / "BTH2", python(SOA / "BTH2/.venv"), 8000),
    ("Product", SOA / "BTH3", python(SOA / "BTH3/venv"), 8001),
    ("Order", ROOT / "order_service", python(ROOT / "order_service/venv", SOA / "BTH4/order_service/venv"), 8002),
    ("Report", ROOT / "report_service", python(ROOT / "report_service/venv", SOA / "BTH5/venv"), 8003),
]

CREATE_DB = """
import os, sys, psycopg
from psycopg import sql
with psycopg.connect(host=os.environ.get("REPORT_DB_HOST", "localhost"), port=os.environ.get("REPORT_DB_PORT", "5432"),
                     user=os.environ.get("REPORT_DB_USER", "postgres"),
                     password=os.environ.get("REPORT_DB_PASSWORD", "123456"),
                     dbname="postgres", autocommit=True) as conn:
    for name in sys.argv[1:]:
        if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            print("Đã có database", name)
        else:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            print("Đã tạo database", name)
"""

SEED_PRODUCTS = """
from products.models import Product
if Product.objects.exists():
    print("Đã có sản phẩm, không nạp mẫu.")
else:
    for name, description, price, quantity in [
        ("Laptop Lenovo ThinkPad", "Core i5, RAM 16GB, SSD 512GB", 15990000, 10),
        ("Chuột Logitech M331", "Không dây, giảm ồn", 390000, 50),
        ("Bàn phím cơ Akko", "75%, switch tactile", 1290000, 15),
        ("Màn hình Dell 24 inch", "IPS, Full HD, 100Hz", 3490000, 12),
        ("Tai nghe Sony WH-CH520", "Bluetooth, pin 50 giờ", 1190000, 3),
    ]:
        Product.objects.create(name=name, description=description, price=price, quantity=quantity)
    print("Đã nạp 5 sản phẩm mẫu.")
"""


def manage(service, *args):
    name, folder, exe, _ = service
    print(f"--- {name}: manage.py {args[0]}", flush=True)
    subprocess.run([exe, "manage.py", *args], cwd=folder, env=ENV, check=True)


def setup():
    auth, product, order, report = SERVICES
    subprocess.run([report[2], "-c", CREATE_DB, *DATABASES], env=ENV, check=True)
    for service in SERVICES:
        manage(service, "migrate", "--verbosity", "0")
    manage(auth, "create_demo_user")
    manage(product, "shell", "-c", SEED_PRODUCTS)
    print("\nCài đặt xong. Chạy hệ thống: python run.py")


def port_open(port):
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def serve():
    ports = [s[3] for s in SERVICES] + [CLIENT_PORT]
    busy = [str(p) for p in ports if port_open(p)]
    if busy:
        sys.exit(f"Cổng đang được dùng: {', '.join(busy)}. Hãy dừng các service cũ trước khi chạy.")
    processes = []
    try:
        for name, folder, exe, port in SERVICES:
            processes.append((name, subprocess.Popen(
                [exe, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"], cwd=folder, env=ENV)))
        processes.append(("Client", subprocess.Popen(
            [sys.executable, str(ROOT / "client" / "server.py"), str(CLIENT_PORT)], env=ENV)))
        deadline = time.time() + 40
        while not all(port_open(p) for p in ports):
            if time.time() > deadline or any(p.poll() is not None for _, p in processes):
                sys.exit("Có service không khởi động được, xem lỗi ở trên.")
            time.sleep(0.5)
        url = f"http://localhost:{CLIENT_PORT}"
        print(f"\nHệ thống đã sẵn sàng: {url}  (admin / 123456). Ctrl+C để dừng.\n", flush=True)
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        while True:
            for name, process in processes:
                if process.poll() is not None:
                    sys.exit(f"{name} Service đã dừng (mã {process.returncode}).")
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nĐang dừng...")
    finally:
        for _, process in processes:
            process.terminate()


if __name__ == "__main__":
    if sys.argv[1:2] == ["setup"]:
        setup()
    else:
        serve()
