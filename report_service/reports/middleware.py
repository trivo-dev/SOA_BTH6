from django.http import JsonResponse
from . import clients


class AuthServiceMiddleware:
    """Mọi API của Report Service đều phải được Auth Service (bài 2) xác nhận token."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        authorization = request.headers.get("Authorization", "")
        parts = authorization.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return self.unauthorized("Thiếu hoặc sai Authorization: Bearer <token>.")
        try:
            status, body = clients.verify_token(authorization)
        except clients.ServiceUnavailable:
            return JsonResponse({"error": "Không kết nối được Auth Service."}, status=503)
        if status == 401:
            return self.unauthorized(body.get("error", "Token không hợp lệ."))
        if status != 200 or not body.get("authenticated"):
            return JsonResponse({"error": "Auth Service trả kết quả không hợp lệ."}, status=502)
        request.api_user = body.get("user")
        return None

    @staticmethod
    def unauthorized(message):
        response = JsonResponse({"error": message}, status=401)
        response["WWW-Authenticate"] = "Bearer"
        return response
