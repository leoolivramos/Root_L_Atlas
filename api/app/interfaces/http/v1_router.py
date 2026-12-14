"""
api/app/interfaces/http/v1_router.py
====================================
Agregador oficial de rotas `/api/v1` (ADR-006).

Expõe:
- `/api/v1/system/health` e `/api/v1/system/info`
- `/api/v1/datasets` (via contratos versionados em `contracts/datasets/`)
- `/api/v1/indicators` (via contratos versionados em `contracts/indicators/`)
- `/api/v1/ai/tools` (catálogo read-only das ferramentas declaradas em `contracts/ai-tools/`)
- Montagem dos módulos geoespaciais e de metadados existentes sob `/api/v1/geo/*`
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import ORJSONResponse

from app.infrastructure.contracts_loader import (
    load_ai_tool_contracts,
    load_dataset_contracts,
    load_indicator_contracts,
    resolve_contracts_dir,
)
from app.infrastructure.observability import get_correlation_id
from app.interfaces.http.catalog_router import router as catalog_v1_router
from app.interfaces.http.geo_router import router as geo_v1_router
from app.interfaces.http.governance_router import router as governance_v1_router
from app.interfaces.http.territories_router import router as territories_v1_router
from config import settings
from database import get_connection
from routers.accessibility import router as accessibility_router
from routers.features import router as features_router
from routers.metadata import router as metadata_router
from routers.search import search_router
from routers.tiles import LAYER_FUNCTIONS, router as tiles_router

v1_router = APIRouter(prefix="/api/v1")

# Sub-routers nativos v2.0 (Catálogo, Ingestão, Linhagem, Territórios e Geo)
v1_router.include_router(catalog_v1_router)
v1_router.include_router(governance_v1_router)
# search_router ANTES de territories_v1_router para que /territories/search não colida com /{territory_id}
v1_router.include_router(search_router, prefix="/territories")
v1_router.include_router(territories_v1_router)
v1_router.include_router(geo_v1_router)

# Sub-routers geoespaciais versionados (compatibilidade progressiva com frontend)
v1_router.include_router(tiles_router, prefix="/geo")
v1_router.include_router(features_router, prefix="/geo")
v1_router.include_router(accessibility_router, prefix="/geo")
v1_router.include_router(metadata_router, prefix="/catalog")


@v1_router.get(
    "/system/health",
    tags=["system"],
    summary="Health Check v1",
    response_class=ORJSONResponse,
)
async def v1_health(request: Request) -> dict:
    """Verifica conectividade com o banco e retorna correlation_id."""
    correlation_id = getattr(request.state, "correlation_id", get_correlation_id())
    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                "SELECT COUNT(*) AS setores FROM atlas.setores_censitarios"
            )
            meta_exists = await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'atlas_meta')"
            )
        return {
            "status": "healthy",
            "version": settings.api_version,
            "database": "connected",
            "atlas_meta_ready": bool(meta_exists),
            "setores_carregados": row["setores"] if row else 0,
            "correlation_id": correlation_id,
        }
    except Exception as exc:
        return {
            "status": "degraded",
            "version": settings.api_version,
            "database": "error",
            "detail": str(exc),
            "correlation_id": correlation_id,
        }


@v1_router.get(
    "/system/info",
    tags=["system"],
    summary="Informações da Plataforma v2.0",
    response_class=ORJSONResponse,
)
async def v1_info() -> dict:
    contracts_dir = resolve_contracts_dir(settings.contracts_dir)
    datasets = load_dataset_contracts(contracts_dir)
    indicators = load_indicator_contracts(contracts_dir)
    ai_tools = load_ai_tool_contracts(contracts_dir)
    return {
        "product": settings.api_title,
        "version": settings.api_version,
        "api_prefix": "/api/v1",
        "initial_territory": {
            "state": settings.territory_state,
            "ibge_code": settings.territory_state_ibge_code,
            "architecture_scope": "BR",
        },
        "mvt_layers": sorted(LAYER_FUNCTIONS.keys()),
        "contracts_loaded": {
            "datasets": len(datasets),
            "indicators": len(indicators),
            "ai_tools": len(ai_tools),
        },
        "correlation_id": get_correlation_id(),
    }


@v1_router.get(
    "/indicators",
    tags=["indicators"],
    summary="Listar catálogo formal de indicadores (v1)",
    response_class=ORJSONResponse,
)
async def v1_list_indicators() -> dict:
    contracts_dir = resolve_contracts_dir(settings.contracts_dir)
    indicators = load_indicator_contracts(contracts_dir)
    return {
        "count": len(indicators),
        "indicators": indicators,
        "correlation_id": get_correlation_id(),
    }


@v1_router.get(
    "/ai/tools",
    tags=["ai"],
    summary="Listar catálogo de ferramentas controladas da IA (read-only)",
    response_class=ORJSONResponse,
)
async def v1_list_ai_tools() -> dict:
    contracts_dir = resolve_contracts_dir(settings.contracts_dir)
    tools = load_ai_tool_contracts(contracts_dir)
    return {
        "count": len(tools),
        "tools": tools,
        "correlation_id": get_correlation_id(),
    }
