"""
api/app/infrastructure/metrics.py
=================================
Coletor de métricas no formato Prometheus text exposition 0.0.4 (EP-15 / MVP-019 / RNF-010).

Registra:
- `atlas_http_requests_total` (method, route_group, status_class)
- `atlas_http_request_duration_seconds` (count, sum, buckets para P95)
- `atlas_mvt_tile_requests_total` e `atlas_mvt_tile_duration_seconds`
- `atlas_ai_requests_total`, `atlas_ai_tokens_total`, `atlas_ai_estimated_cost_usd_total`
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

_LATENCY_BUCKETS = (0.025, 0.05, 0.1, 0.25, 0.3, 0.5, 1.0, 2.5, 5.0, 10.0)


def _classify_route_group(path: str) -> str:
    if path.startswith("/tiles/") or path.startswith("/api/v1/geo/tiles/"):
        return "mvt_tiles"
    if path.startswith("/api/v1/ai"):
        return "ai"
    if path.startswith("/api/v1/indicators") or path.startswith("/api/v1/analytics"):
        return "analytics"
    if path.startswith("/api/v1/territories"):
        return "territories"
    if path.startswith("/api/v1/geo"):
        return "geo"
    if path.startswith("/api/v1/sources") or path.startswith("/api/v1/datasets") or path.startswith("/api/v1/lineage"):
        return "governance"
    if path.startswith("/api/v1/system") or path == "/health":
        return "system"
    return "legacy_or_other"


class AtlasMetricsRegistry:
    """Registro thread-safe de métricas Prometheus sem dependências externas obrigatórias."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._http_counts: dict[tuple[str, str, str], int] = {}
        self._duration_buckets: dict[tuple[str, float], int] = {}
        self._duration_sum: dict[str, float] = {}
        self._duration_count: dict[str, int] = {}
        self._ai_requests: dict[str, int] = {}
        self._ai_tokens: int = 0
        self._ai_cost_usd: float = 0.0

    def observe_http(self, method: str, path: str, status_code: int, duration_seconds: float) -> None:
        group = _classify_route_group(path)
        status_class = f"{status_code // 100}xx"
        with self._lock:
            key = (method.upper(), group, status_class)
            self._http_counts[key] = self._http_counts.get(key, 0) + 1
            self._duration_sum[group] = self._duration_sum.get(group, 0.0) + duration_seconds
            self._duration_count[group] = self._duration_count.get(group, 0) + 1
            for b in _LATENCY_BUCKETS:
                if duration_seconds <= b:
                    bkey = (group, b)
                    self._duration_buckets[bkey] = self._duration_buckets.get(bkey, 0) + 1

    def observe_ai(self, status: str, total_tokens: int, cost_usd: float) -> None:
        with self._lock:
            self._ai_requests[status] = self._ai_requests.get(status, 0) + 1
            self._ai_tokens += max(total_tokens, 0)
            self._ai_cost_usd += max(cost_usd, 0.0)

    def render_prometheus(self) -> str:
        """Exporta todas as métricas no formato oficial Prometheus text/plain; version=0.0.4."""
        lines: list[str] = []
        with self._lock:
            lines.append("# HELP atlas_http_requests_total Total de requisições HTTP por método, grupo e status.")
            lines.append("# TYPE atlas_http_requests_total counter")
            for (method, group, st), count in sorted(self._http_counts.items()):
                lines.append(
                    f'atlas_http_requests_total{{method="{method}",route_group="{group}",status_class="{st}"}} {count}'
                )

            lines.append("# HELP atlas_http_request_duration_seconds Histograma de latência HTTP por grupo.")
            lines.append("# TYPE atlas_http_request_duration_seconds histogram")
            for group in sorted(self._duration_count.keys()):
                for b in _LATENCY_BUCKETS:
                    c = self._duration_buckets.get((group, b), 0)
                    lines.append(
                        f'atlas_http_request_duration_seconds_bucket{{route_group="{group}",le="{b}"}} {c}'
                    )
                total_c = self._duration_count[group]
                lines.append(
                    f'atlas_http_request_duration_seconds_bucket{{route_group="{group}",le="+Inf"}} {total_c}'
                )
                lines.append(
                    f'atlas_http_request_duration_seconds_sum{{route_group="{group}"}} {self._duration_sum[group]:.6f}'
                )
                lines.append(
                    f'atlas_http_request_duration_seconds_count{{route_group="{group}"}} {total_c}'
                )

            lines.append("# HELP atlas_ai_requests_total Total de requisições ao Atlas Intelligence.")
            lines.append("# TYPE atlas_ai_requests_total counter")
            for status, count in sorted(self._ai_requests.items()):
                lines.append(f'atlas_ai_requests_total{{status="{status}"}} {count}')

            lines.append("# HELP atlas_ai_tokens_total Total acumulado de tokens OpenAI consumidos.")
            lines.append("# TYPE atlas_ai_tokens_total counter")
            lines.append(f"atlas_ai_tokens_total {self._ai_tokens}")

            lines.append("# HELP atlas_ai_estimated_cost_usd_total Custo estimado acumulado (USD) de chamadas IA.")
            lines.append("# TYPE atlas_ai_estimated_cost_usd_total counter")
            lines.append(f"atlas_ai_estimated_cost_usd_total {self._ai_cost_usd:.6f}")

        return "\n".join(lines) + "\n"


metrics_registry = AtlasMetricsRegistry()


class PrometheusMetricsMiddleware(BaseHTTPMiddleware):
    """Instrumenta todas as requisições HTTP (latência + contagem por grupo/status)."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            elapsed = time.perf_counter() - start
            if request.url.path not in ("/metrics", "/api/v1/system/metrics"):
                metrics_registry.observe_http(
                    request.method,
                    request.url.path,
                    status_code,
                    elapsed,
                )
