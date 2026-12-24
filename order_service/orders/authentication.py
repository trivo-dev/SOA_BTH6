import requests
from django.conf import settings
from rest_framework import authentication, exceptions


class AuthServiceUnavailable(exceptions.APIException):
    status_code = 503
    default_detail = "Không kết nối được Auth Service."


class RemoteUser:
    """Người dùng do Auth Service (BTH2) xác nhận; Order Service không lưu bảng User."""

    is_authenticated = True

    def __init__(self, data):
        user = data.get("user") or {}
        self.id = user.get("IdUser", user.get("id"))
        self.username = user.get("UserName", user.get("username", ""))


class RemoteTokenAuthentication(authentication.BaseAuthentication):
    """Chuyển nguyên header Authorization sang GET /auth của Auth Service."""

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        parts = header.split()
        if not header:
            return None  # DRF trả 401 "chưa xác thực"
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise exceptions.AuthenticationFailed("Sai định dạng, dùng Authorization: Bearer <token>.")

        try:
            resp = requests.get(
                settings.AUTH_SERVICE_URL,
                headers={"Authorization": header, "Accept": "application/json"},
                timeout=settings.SERVICE_TIMEOUT,
            )
        except requests.RequestException:
            raise AuthServiceUnavailable()

        if resp.status_code == 401:
            raise exceptions.AuthenticationFailed("Token không hợp lệ hoặc đã hết hạn.")
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code != 200 or not body.get("authenticated"):
            raise exceptions.AuthenticationFailed("Auth Service không xác nhận token.")
        return RemoteUser(body), header

    def authenticate_header(self, request):
        return "Bearer"
