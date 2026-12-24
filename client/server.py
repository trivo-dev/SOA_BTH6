"""Web client của bài 6: phục vụ giao diện và chuyển tiếp /api/* tới các dịch vụ.

Nhờ chuyển tiếp, trình duyệt chỉ gọi một địa chỉ nên các dịch vụ không cần bật CORS.
    /api/auth/...     -> http://127.0.0.1:8000/...
    /api/product/...  -> http://127.0.0.1:8001/...
    /api/order/...    -> http://127.0.0.1:8002/...
    /api/report/...   -> http://127.0.0.1:8003/...
"""
import json
import sys
import urllib.error
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SERVICES = {
    "auth": "http://127.0.0.1:8000",
    "product": "http://127.0.0.1:8001",
    "order": "http://127.0.0.1:8002",
    "report": "http://127.0.0.1:8003",
}
MAX_BODY = 65536


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/"):
            self.proxy()
        else:
            super().do_GET()

    def do_POST(self):
        self.proxy()

    do_PUT = do_DELETE = do_POST

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def reply(self, status, body, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, status, message):
        self.reply(status, json.dumps({"error": message}, ensure_ascii=False).encode())

    def proxy(self):
        parts = self.path.split("/", 3)  # "", "api", service, rest
        if len(parts) != 4 or parts[1] != "api" or parts[2] not in SERVICES:
            return self.error(404, "Không có dịch vụ này.")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self.error(413, "Dữ liệu gửi lên quá lớn.")
        headers = {k: self.headers[k] for k in ("Authorization", "Content-Type") if self.headers[k]}
        request = urllib.request.Request(
            f"{SERVICES[parts[2]]}/{parts[3]}", method=self.command, headers=headers,
            data=self.rfile.read(length) if length else None)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                self.reply(response.status, response.read(), response.headers.get("Content-Type", "application/json"))
        except urllib.error.HTTPError as error:
            self.reply(error.code, error.read(), error.headers.get("Content-Type", "application/json"))
        except OSError:
            self.error(503, f"Không kết nối được {parts[2].capitalize()} Service.")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    handler = partial(Handler, directory=str(Path(__file__).parent / "static"))
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()
