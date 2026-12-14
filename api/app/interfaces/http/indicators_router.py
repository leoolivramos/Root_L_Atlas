"""
api/app/interfaces/http/indicators_router.py
============================================
Endpoints `/api/v1/indicators/*`, `/api/v1/territories/{id}/indicators` e
`/api/v1/lineage/indicators/{id}` (EP-09 / EP-10 / EP-12 / MVP-009 a MVP-015).
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import ORJSONResponse
from loguru import logger
from pydantic import BaseModel, Field

from app.domain.analytics import (
    build_territory_comparison,
    compute_time_series_summary,
    rows_to_csv,
)
from app.infrastructure.contracts_loader import (
    load_indicator_contracts,
    resolve_contracts_dir,
)
from app.infrastructure.observability import get_correlation_id
from config import settings
from database import get_connection

router = APIRouter()


class CompareIndicatorsRequest(BaseModel):
    territory_codes: list[str] = Field(..., min_length=2, max_length=10)
    indicator_ids: list[str] = Field(..., min_length=1, max_length=10)
    reference_period: str | None = None


def _extract_ibge(territory_id: str) -> str:
    return territory_id.split(":", 1)[1] if ":" in territory_id else territory_id


@router.get(
    "/indicators",
    tags=["indicators"],
    summary="Listar catálogo formal de indicadores",
    response_class=ORJSONResponse,
)
async def list_indicators(
    domain: str | None = Query(None, description="demography, education, health, infrastructure"),
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    origin = "atlas.indicators"
    try:
        async with get_connection() as conn:
            if domain:
                rows = await conn.fetch(
                    "SELECT * FROM atlas.indicators WHERE domain = $1 ORDER BY indicator_id",
                    domain,
                )
            else:
                rows = await conn.fetch("SELECT * FROM atlas.indicators ORDER BY indicator_id")
            items = [dict(r) for r in rows]
    except Exception as exc:
        logger.debug(f"Fallback para contracts/indicators em /indicators: {exc}")

    if not items:
        origin = "contracts_yaml"
        items = load_indicator_contracts(resolve_contracts_dir(settings.contracts_dir))
        if domain:
            items = [i for i in items if i.get("domain") == domain]

    return {
        "count": len(items),
        "origin": origin,
        "indicators": items,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/indicators/{indicator_id}",
    tags=["indicators"],
    summary="Definição formal, metodologia e períodos disponíveis de um indicador",
    response_class=ORJSONResponse,
)
async def get_indicator_detail(indicator_id: str) -> dict[str, Any]:
    indicator = None
    periods: list[str] = []
    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM atlas.indicators WHERE indicator_id = $1",
                indicator_id,
            )
            if row:
                indicator = dict(row)
            p_rows = await conn.fetch(
                """
                SELECT DISTINCT reference_period
                FROM atlas.indicator_values
                WHERE indicator_id = $1
                ORDER BY reference_period DESC
                """,
                indicator_id,
            )
            periods = [r["reference_period"] for r in p_rows]
    except Exception as exc:
        logger.debug(f"Fallback para YAML em /indicators/{indicator_id}: {exc}")

    if indicator is None:
        contracts = load_indicator_contracts(resolve_contracts_dir(settings.contracts_dir))
        indicator = next((c for c in contracts if c.get("id") == indicator_id), None)

    if indicator is None:
        raise HTTPException(status_code=404, detail=f"Indicador '{indicator_id}' não encontrado")

    return {
        "indicator": indicator,
        "available_periods": periods,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/indicators/{indicator_id}/values",
    tags=["indicators"],
    summary="Valores de um indicador (JSON ou exportação CSV)",
)
async def get_indicator_values(
    indicator_id: str,
    reference_period: str | None = Query(None),
    ibge_code: str | None = Query(None, description="Filtrar por código IBGE"),
    sort: Literal["desc", "asc"] = Query("desc"),
    limit: int = Query(150, ge=1, le=1000),
    format: Literal["json", "csv"] = Query("json"),
) -> Response:
    clauses = ["iv.indicator_id = $1"]
    params: list[Any] = [indicator_id]
    if reference_period:
        params.append(reference_period)
        clauses.append(f"iv.reference_period = ${len(params)}")
    if ibge_code:
        params.append(_extract_ibge(ibge_code))
        clauses.append(f"iv.ibge_code = ${len(params)}")
    params.append(limit)
    order_dir = "ASC" if sort == "asc" else "DESC"

    sql = f"""
        SELECT iv.indicator_id, iv.territory_id, iv.ibge_code,
               COALESCE(t.name, m.nm_municipio, iv.ibge_code) AS territory_name,
               iv.reference_period, iv.value, iv.unit, iv.methodology_version,
               iv.rank_in_state, iv.percentile_in_state::float8 AS percentile_in_state
        FROM atlas.indicator_values iv
        LEFT JOIN atlas.territories t ON t.territory_id = iv.territory_id
        LEFT JOIN atlas.municipios_mt m ON m.cd_municipio = iv.ibge_code
        WHERE {' AND '.join(clauses)}
        ORDER BY iv.value {order_dir} NULLS LAST, iv.ibge_code ASC
        LIMIT ${len(params)}
    """

    async with get_connection() as conn:
        rows = await conn.fetch(sql, *params)

    values = [dict(r) for r in rows]

    if format == "csv":
        csv_text = rows_to_csv(values)
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{indicator_id}_values.csv"'
            },
        )

    return ORJSONResponse(
        content={
            "indicator_id": indicator_id,
            "reference_period": reference_period,
            "count": len(values),
            "values": values,
            "null_semantics": "Valores nulos indicam ausência de dado na fonte; nunca são convertidos para zero.",
            "correlation_id": get_correlation_id(),
        }
    )


@router.get(
    "/indicators/{indicator_id}/series",
    tags=["indicators"],
    summary="Série histórica de um indicador para um território (MVP-014)",
    response_class=ORJSONResponse,
)
async def get_indicator_series(
    indicator_id: str,
    territory_id: str = Query(..., description="Ex: '5103403' ou 'municipality:5103403'"),
) -> dict[str, Any]:
    ibge_code = _extract_ibge(territory_id)
    async with get_connection() as conn:
        rows = await conn.fetch(
            """
            SELECT reference_period, value, unit, methodology_version,
                   rank_in_state, percentile_in_state::float8 AS percentile_in_state
            FROM atlas.indicator_values
            WHERE indicator_id = $1 AND (territory_id = $2 OR ibge_code = $3)
            ORDER BY reference_period ASC
            """,
            indicator_id,
            territory_id,
            ibge_code,
        )

    points = [dict(r) for r in rows]
    summary = compute_time_series_summary(points)

    return {
        "indicator_id": indicator_id,
        "territory_id": f"municipality:{ibge_code}" if len(ibge_code) == 7 else territory_id,
        "ibge_code": ibge_code,
        **summary,
        "correlation_id": get_correlation_id(),
    }


@router.post(
    "/indicators/compare",
    tags=["indicators"],
    summary="Comparação entre municípios/territórios (MVP-013)",
    response_class=ORJSONResponse,
)
async def compare_indicators(payload: CompareIndicatorsRequest) -> dict[str, Any]:
    clean_codes = [_extract_ibge(c) for c in payload.territory_codes]

    clauses = ["ibge_code = ANY($1::text[])", "indicator_id = ANY($2::text[])"]
    params: list[Any] = [clean_codes, payload.indicator_ids]
    if payload.reference_period:
        params.append(payload.reference_period)
        clauses.append(f"reference_period = ${len(params)}")

    sql = f"""
        SELECT DISTINCT ON (ibge_code, indicator_id)
               indicator_id, territory_id, ibge_code, reference_period,
               value, unit, methodology_version, rank_in_state,
               percentile_in_state::float8 AS percentile_in_state
        FROM atlas.indicator_values
        WHERE {' AND '.join(clauses)}
        ORDER BY ibge_code, indicator_id, reference_period DESC
    """

    async with get_connection() as conn:
        rows = await conn.fetch(sql, *params)

    comparison = build_territory_comparison(
        [dict(r) for r in rows],
        territory_codes=clean_codes,
        indicator_ids=payload.indicator_ids,
    )
    return {
        **comparison,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/territories/{territory_id}/indicators",
    tags=["territories"],
    summary="Listar todos os indicadores publicados para um território",
    response_class=ORJSONResponse,
)
async def get_territory_indicators(
    territory_id: str,
    reference_period: str | None = Query(None),
) -> dict[str, Any]:
    ibge_code = _extract_ibge(territory_id)
    params: list[Any] = [territory_id, ibge_code]
    period_clause = ""
    if reference_period:
        params.append(reference_period)
        period_clause = f"AND iv.reference_period = ${len(params)}"

    async with get_connection() as conn:
        rows = await conn.fetch(
            f"""
            SELECT DISTINCT ON (iv.indicator_id)
                   iv.indicator_id, i.name, i.domain, iv.reference_period,
                   iv.value, iv.unit, iv.methodology_version,
                   iv.rank_in_state, iv.percentile_in_state::float8 AS percentile_in_state,
                   i.sources, i.limitations
            FROM atlas.indicator_values iv
            JOIN atlas.indicators i ON i.indicator_id = iv.indicator_id
            WHERE (iv.territory_id = $1 OR iv.ibge_code = $2) {period_clause}
            ORDER BY iv.indicator_id, iv.reference_period DESC
            """,
            *params,
        )

    return {
        "territory_id": territory_id,
        "ibge_code": ibge_code,
        "count": len(rows),
        "indicators": [dict(r) for r in rows],
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/lineage/indicators/{indicator_id}",
    tags=["lineage"],
    summary="Linhagem Nível 3 de um indicador (fórmula -> datasets -> fontes -> ativos)",
    response_class=ORJSONResponse,
)
async def get_indicator_lineage(indicator_id: str) -> dict[str, Any]:
    contracts = load_indicator_contracts(resolve_contracts_dir(settings.contracts_dir))
    indicator = next((c for c in contracts if c.get("id") == indicator_id), None)
    db_indicator = None
    assets: list[dict[str, Any]] = []

    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM atlas.indicators WHERE indicator_id = $1",
                indicator_id,
            )
            if row:
                db_indicator = dict(row)
            dataset_ids = (
                db_indicator.get("datasets", [])
                if db_indicator
                else (indicator.get("datasets", []) if indicator else [])
            )
            if dataset_ids:
                a_rows = await conn.fetch(
                    """
                    SELECT asset_id::text, run_id::text, dataset_id, layer,
                           object_uri, sha256, row_count, schema_version, created_at
                    FROM atlas_meta.data_assets
                    WHERE dataset_id = ANY($1::text[])
                    ORDER BY created_at DESC
                    LIMIT 30
                    """,
                    dataset_ids,
                )
                assets = [dict(r) for r in a_rows]
    except Exception as exc:
        logger.debug(f"Erro ao buscar linhagem de indicador {indicator_id}: {exc}")

    if indicator is None and db_indicator is None:
        raise HTTPException(status_code=404, detail=f"Indicador '{indicator_id}' não encontrado")

    meta = db_indicator or indicator or {}
    return {
        "indicator_id": indicator_id,
        "formula": meta.get("formula"),
        "unit": meta.get("unit"),
        "methodology_version": meta.get("methodology_version"),
        "sources": meta.get("sources", []),
        "datasets": meta.get("datasets", []),
        "limitations": meta.get("limitations", []),
        "recent_assets": assets,
        "correlation_id": get_correlation_id(),
    }
