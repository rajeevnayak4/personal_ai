"""Per-launch bearer token check.

The desktop app generates a random token at startup and hands it to both the
backend (environment) and the renderer (IPC). Other local processes and web
pages cannot call the API because they do not know the token.
"""

from __future__ import annotations

import hmac

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

PUBLIC_PATHS = frozenset({"/api/health"})


class TokenAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str | None):
        super().__init__(app)
        self._token = token

    async def dispatch(self, request: Request, call_next):
        if self._token is None or request.method == "OPTIONS" or request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        header = request.headers.get("authorization", "")
        scheme, _, supplied = header.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(supplied, self._token):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        return await call_next(request)
