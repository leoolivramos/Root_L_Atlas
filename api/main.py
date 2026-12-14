"""
api/main.py — Aplicação FastAPI Principal do RootL Atlas (v2.0)
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse
from loguru import logger

from app.infrastructure.metrics import PrometheusMetricsMiddleware, metrics_registry
from app.infrastructure.observability import (
    CORRELATION_ID_HEADER,
    CorrelationIdMiddleware,
    configure_logging,
)
from app.infrastructure.security import RateLimitMiddleware
from app.interfaces.http.v1_router import v1_router
from config import settings
from database import close_db, init_db
from routers.accessibility import router as accessibility_router
from routers.features import router as features_router
from routers.metadata import router as metadata_router
from routers.search import search_router
from routers.tiles import LAYER_FUNCTIONS, router as tiles_router

configure_logging(level=settings.log_level, log_format=settings.log_format)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Gerencia o ciclo de vida da aplicação."""
    logger.info("🗺️  RootL Atlas API iniciando...")
    await init_db()
    logger.success("API pronta para receber requisições.")
    yield
    logger.info("API encerrando...")
    await close_db()


app = FastAPI(
    title=settings.api_title,
    version=settings.api_version,
    description=settings.api_description,
    lifespan=lifespan,
    default_response_class=ORJSONResponse,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_tags=[
        {"name": "system", "description": "Saúde, versão e diagnóstico da plataforma"},
        {"name": "sources", "description": "Catálogo de fontes institucionais (v1)"},
        {"name": "datasets", "description": "Catálogo, versões e contratos de datasets (v1)"},
        {"name": "ingestion", "description": "Execuções e monitoramento de pipelines (v1)"},
        {"name": "lineage", "description": "Proveniência e qualidade em 3 níveis (v1)"},
        {"name": "territories", "description": "Hierarquia territorial canônica e perfil municipal (v1)"},
        {"name": "geospatial", "description": "Consultas espaciais controladas e acessibilidade (v1)"},
        {"name": "indicators", "description": "Catálogo formal, séries históricas e comparação de indicadores (v1)"},
        {"name": "analytics", "description": "Cruzamentos territoriais exploratórios (v1)"},
        {"name": "reports", "description": "Relatórios analíticos municipais reproduzíveis (v1)"},
        {"name": "ai", "description": "Atlas Intelligence — ferramentas e conversas"},
        {"name": "tiles", "description": "Mosaicos Vetoriais (MVT) para MapLibre GL"},
        {"name": "features", "description": "Feições GeoJSON individuais"},
        {"name": "metadados", "description": "Catálogo de fontes e linhagem de dados"},
        {"name": "search", "description": "Busca alfanumérica"},
        {"name": "acessibilidade", "description": "Análise de acessibilidade a infraestruturas"},
        {"name": "saúde", "description": "Verificação legada da API"},
    ],
)

# Middlewares de observabilidade, segurança e correlação (ADR-006 / EP-15 / EP-16)
app.add_middleware(CorrelationIdMiddleware)
app.add_middleware(
    RateLimitMiddleware,
    default_rpm=settings.rate_limit_per_minute,
    ai_rpm=settings.ai_rate_limit_per_minute,
    enabled=settings.rate_limit_enabled,
)
if settings.prometheus_enabled:
    app.add_middleware(PrometheusMetricsMiddleware)

# CORS (habilita GET/POST/OPTIONS para /api/v1 analytics, geo e IA)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=[CORRELATION_ID_HEADER],
)

# API Versionada v1 (ADR-006)
app.include_router(v1_router)

# Routers legados (mantidos temporariamente para compatibilidade com frontend v1)
app.include_router(tiles_router)
app.include_router(features_router)
app.include_router(metadata_router)
app.include_router(search_router)
app.include_router(accessibility_router)


@app.get("/health", tags=["saúde"], summary="Health Check")
async def health_check() -> dict:
    """Verifica se a API e o banco de dados estão operacionais."""
    from database import get_connection
    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                "SELECT COUNT(*) AS setores FROM atlas.setores_censitarios"
            )
        return {
            "status": "healthy",
            "database": "connected",
            "setores_carregados": row["setores"] if row else 0,
        }
    except Exception as e:
        return {
            "status": "degraded",
            "database": "error",
            "detail": str(e),
        }


@app.get("/metrics", tags=["system"], summary="Métricas Prometheus", include_in_schema=False)
async def prometheus_metrics_root():
    from fastapi import Response

    return Response(
        content=metrics_registry.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/", tags=["saúde"], summary="Root")
async def root() -> dict:
    return {
        "name": settings.api_title,
        "version": settings.api_version,
        "api_v1": "/api/v1/system/info",
        "territory": f"{settings.territory_state} (IBGE {settings.territory_state_ibge_code}) — Brasil",
        "docs": "/docs",
        "health": "/health",
        "layers": {
            layer: f"/tiles/{layer}/{{z}}/{{x}}/{{y}}"
            for layer in sorted(LAYER_FUNCTIONS.keys())
        },
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host=settings.api_host, port=settings.api_port, reload=True)
