"""ASGI middleware: CSRF check + the anonymous csrf cookie.

Pure ASGI (not BaseHTTPMiddleware) because it has to read the request body to
find the token and then hand that same body to the route — Starlette's
BaseHTTPMiddleware cannot replay a consumed body.
"""
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

from app.web import csrf


class CSRFMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)

        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")

        if method in csrf.UNSAFE_METHODS and csrf.is_protected(path):
            body = b""
            while True:
                msg = await receive()
                body += msg.get("body", b"")
                if not msg.get("more_body"):
                    break
            request = Request(scope)
            headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                       for k, v in scope.get("headers", [])}
            supplied = (headers.get(csrf.HEADER)
                        or csrf.token_from_body(body, headers.get("content-type", "")))
            if not csrf.verify(request, supplied):
                if path.startswith("/api/"):
                    resp = JSONResponse({"error": "csrf", "message": "csrf_failed"},
                                        status_code=403)
                else:
                    resp = PlainTextResponse("csrf_failed", status_code=403)
                await resp(scope, receive, send)
                return

            sent = False

            async def replay():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            return await self.app(scope, replay, send)

        # Anonymous browsers need a cookie to bind the token to (login/signup).
        needs_cookie = not scope.get("headers") or not _has_cookie(scope, csrf.COOKIE)
        if needs_cookie and not _has_cookie(scope, csrf.SESSION_COOKIE):
            async def send_with_cookie(message):
                if message["type"] == "http.response.start":
                    headers = list(message.get("headers", []))
                    headers.append((b"set-cookie",
                                    f"{csrf.COOKIE}={csrf.new_cookie_value()}; Path=/; "
                                    f"SameSite=Lax; Max-Age=604800".encode()))
                    message = dict(message, headers=headers)
                await send(message)

            return await self.app(scope, receive, send_with_cookie)

        return await self.app(scope, receive, send)


def _has_cookie(scope, name: str) -> bool:
    for k, v in scope.get("headers", []):
        if k.decode("latin-1").lower() == "cookie":
            return (name + "=") in v.decode("latin-1")
    return False
