"""
api/app/infrastructure/security.py
==================================
Segurança da API: Rate Limiting por janela deslizante e RBAC por papéis (EP-16 / Seção 13.2).

Papéis suportados (ordem crescente de privilégio):
  public < user < analyst < operator < admin
"""
from __future__ import annotations

import threading
import time
from collections import deque
from enum import Enum
from typing import Callable

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import ORJSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from config import settings


class Role(str, Enum):
    PUBLIC = "public"
    USER = "user"
    ANALYST = "analyst"
    OPERATOR = "operator"
    ADMIN = "admin"


_ROLE_RANK: dict[Role, int] = {
    Role.PUBLIC: 0,
    Role.USER: 1,
    Role.ANALYST: 2,
    Role.OPERATOR: 3,
    Role.ADMIN: 4,
}


class SlidingWindowRateLimiter:
    """Rate limiter thread-safe em memória (janela deslizante de 60s)."""

    def __init__(self, max_requests: int = 120, window_seconds: int = 60) -> None:
        self.max_requests = max(max_requests, 1)
        self.window_seconds = max(window_seconds, 1)
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, limit_override: int | None = None) -> tuple[bool, int]:
        """Retorna `(permitido, retry_after_segundos)`."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        limit = limit_override or self.max_requests

        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(self.window_seconds - (now - q[0])) + 1)
                return False, retry_after
            q.append(now)
            return True, 0


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Aplica limites diferenciados para endpoints gerais, geoespaciais e de IA."""

    def __init__(
        self,
        app,
        *,
        default_rpm: int = 240,
        ai_rpm: int = 30,
        enabled: bool = True,
    ) -> None:
        super().__init__(app)
        self.enabled = enabled
        self.default_rpm = default_rpm
        self.ai_rpm = ai_rpm
        self.limiter = SlidingWindowRateLimiter(max_requests=default_rpm, window_seconds=60)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if not self.enabled or request.url.path in ("/health", "/api/v1/system/health", "/metrics", "/api/v1/system/metrics"):
            return await call_next(request)

        # Tiles MVT têm alto fan-out natural no navegador — não estrangular
        if request.url.path.startswith("/tiles/") or request.url.path.startswith("/api/v1/geo/tiles/"):
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        is_ai = request.url.path.startswith("/api/v1/ai/")
        bucket_key = f"{client_ip}:{'ai' if is_ai else 'api'}"
        limit = self.ai_rpm if is_ai else self.default_rpm

        allowed, retry_after = self.limiter.allow(bucket_key, limit_override=limit)
        if not allowed:
            return ORJSONResponse(
                status_code=429,
                content={
                    "detail": "Limite de requisições excedido. Aguarde antes de tentar novamente.",
                    "retry_after_seconds": retry_after,
                },
                headers={"Retry-After": str(retry_after)},
            )

        return await call_next(request)


def resolve_request_role(request: Request) -> Role:
    """
    Resolve o papel da requisição a partir da API Key configurada (`API_ADMIN_KEYS` / `API_OPERATOR_KEYS`).
    Em desenvolvimento local com `API_AUTH_ENABLED=false`, concede `Role.ADMIN` somente localmente.
    """
    if not settings.api_auth_enabled:
        return Role.ADMIN

    token = (
        request.headers.get("X-API-Key", "").strip()
        or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    )
    if not token:
        return Role.PUBLIC

    if settings.api_admin_key and token == settings.api_admin_key:
        return Role.ADMIN
    if settings.api_operator_key and token == settings.api_operator_key:
        return Role.OPERATOR
    if settings.api_analyst_key and token == settings.api_analyst_key:
        return Role.ANALYST
    return Role.USER


def require_role(min_role: Role):
    """Dependência FastAPI para autorização RBAC baseada em papel mínimo."""

    def _checker(request: Request) -> Role:
        current = resolve_request_role(request)
        if _ROLE_RANK[current] < _ROLE_RANK[min_role]:
            raise HTTPException(
                status_code=403,
                detail=f"Acesso negado: papel mínimo exigido '{min_role.value}' (atual: '{current.value}').",
            )
        return current

    return Depends(_checker)
