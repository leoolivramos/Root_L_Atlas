"""
api/tests/test_sprint6_security_and_metrics.py
==============================================
Testes da Sprint 6 — Observabilidade Prometheus, Rate Limiting e RBAC (EP-15 / EP-16).
"""
from __future__ import annotations

from app.infrastructure.metrics import AtlasMetricsRegistry
from app.infrastructure.security import Role, SlidingWindowRateLimiter, _ROLE_RANK


def test_prometheus_metrics_registry_exports_valid_text() -> None:
    reg = AtlasMetricsRegistry()
    reg.observe_http("GET", "/tiles/municipios/7/40/65", 200, 0.045)
    reg.observe_http("POST", "/api/v1/ai/conversations/1/messages", 200, 0.85)
    reg.observe_ai("success", total_tokens=1200, cost_usd=0.0015)

    text = reg.render_prometheus()
    assert 'atlas_http_requests_total{method="GET",route_group="mvt_tiles",status_class="2xx"} 1' in text
    assert 'atlas_http_requests_total{method="POST",route_group="ai",status_class="2xx"} 1' in text
    assert 'atlas_http_request_duration_seconds_count{route_group="mvt_tiles"} 1' in text
    assert "atlas_ai_tokens_total 1200" in text
    assert "atlas_ai_estimated_cost_usd_total 0.001500" in text


def test_sliding_window_rate_limiter_enforces_cap() -> None:
    limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=60)
    assert limiter.allow("client-1") == (True, 0)
    assert limiter.allow("client-1") == (True, 0)
    assert limiter.allow("client-1") == (True, 0)
    allowed, retry_after = limiter.allow("client-1")
    assert allowed is False
    assert retry_after >= 1
    # Outro cliente não é bloqueado
    assert limiter.allow("client-2") == (True, 0)


def test_rbac_role_hierarchy_ordering() -> None:
    assert _ROLE_RANK[Role.PUBLIC] < _ROLE_RANK[Role.USER]
    assert _ROLE_RANK[Role.USER] < _ROLE_RANK[Role.ANALYST]
    assert _ROLE_RANK[Role.ANALYST] < _ROLE_RANK[Role.OPERATOR]
    assert _ROLE_RANK[Role.OPERATOR] < _ROLE_RANK[Role.ADMIN]
