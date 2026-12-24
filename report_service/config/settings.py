import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    secret_file = BASE_DIR / ".local-secret"
    try:
        with secret_file.open("x", encoding="utf-8") as stream:
            stream.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    SECRET_KEY = secret_file.read_text(encoding="utf-8").strip()
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
INSTALLED_APPS = ["reports"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "reports.middleware.AuthServiceMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

# Cơ sở dữ liệu riêng của Report Service (không dùng chung với Auth/Product/Order Service).
if os.environ.get("REPORT_DB_ENGINE", "postgres") == "sqlite":
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "reports.sqlite3"}}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("REPORT_DB_NAME", "bth6_report_db"),
            "USER": os.environ.get("REPORT_DB_USER", "postgres"),
            "PASSWORD": os.environ.get("REPORT_DB_PASSWORD", "123456"),
            "HOST": os.environ.get("REPORT_DB_HOST", "localhost"),
            "PORT": os.environ.get("REPORT_DB_PORT", "5432"),
        }
    }
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
USE_TZ = True
TIME_ZONE = "Asia/Ho_Chi_Minh"
APPEND_SLASH = False
DATA_UPLOAD_MAX_MEMORY_SIZE = 65536

# Cổng của service này và địa chỉ các service khác (bài 2, 3, 4).
REPORT_SERVICE_PORT = os.environ.get("REPORT_SERVICE_PORT", "8003")
AUTH_SERVICE_URL = os.environ.get("AUTH_SERVICE_URL", "http://127.0.0.1:8000/auth")
PRODUCT_SERVICE_URL = os.environ.get("PRODUCT_SERVICE_URL", "http://127.0.0.1:8001/products")
ORDER_SERVICE_URL = os.environ.get("ORDER_SERVICE_URL", "http://127.0.0.1:8002/orders")
SERVICE_TIMEOUT = 10

# Trạng thái đơn hàng được tính là "đã bán" khi không truyền ?status=...
REPORT_DEFAULT_STATUSES = [
    s.strip() for s in os.environ.get("REPORT_DEFAULT_STATUSES", "completed").split(",") if s.strip()
]
