"""
api/app/interfaces/http/analytics_router.py
===========================================
Endpoints `/api/v1/analytics/*` e `/api/v1/reports/*` (EP-10 / EP-12):
- Cruzamentos territoriais exploratórios (População x Escolas, População x Saúde, Rede Viária x Escolas)
- Relatório analítico municipal reproduzível (JSON, CSV ou Markdown)
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Query, Response
from fastapi.responses import ORJSONResponse
from pydantic import BaseModel, Field

from app.domain.analytics import municipality_report_to_markdown, rows_to_csv
from app.infrastructure.observability import get_correlation_id
from app.interfaces.http.territories_router import get_municipality_profile
from database import get_connection

router = APIRouter()

_NON_CAUSALITY_NOTE = (
    "NOTA METODOLÓGICA: Cruzamentos territoriais evidenciam associações espaciais e "
    "disparidades relativas entre indicadores; correlação não demonstra causalidade."
)


class CrossAnalysisRequest(BaseModel):
    analysis_type: Literal["population_vs_schools", "population_vs_health", "roads_vs_schools"]
    state_code: str | None = Field(default=None, pattern=r"^[0-9]{2}$")
    min_population: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=150)


@router.post(
    "/analytics/cross-analysis",
    tags=["analytics"],
    summary="Cruzamentos territoriais exploratórios entre domínios",
    response_class=ORJSONResponse,
)
async def run_cross_analysis(payload: CrossAnalysisRequest) -> dict[str, Any]:
    clauses = ["COALESCE(populacao_2022, 0) >= $1"]
    params: list[Any] = [payload.min_population]
    if payload.state_code:
        params.append(payload.state_code)
        clauses.append(f"cd_uf = ${len(params)}")
    params.append(payload.limit)
    where_sql = " AND ".join(clauses)

    if payload.analysis_type == "population_vs_schools":
        question = "Onde há maior concentração populacional com menor oferta proporcional de escolas ativas?"
        sql = f"""
            SELECT cd_municipio, nm_municipio, sg_uf, populacao_2022, qt_escolas_total,
                   ROUND((qt_escolas_total::numeric / NULLIF(populacao_2022, 0) * 10000), 2)::float8 AS escolas_por_10k
            FROM atlas.mv_municipality_summary
            WHERE {where_sql} AND populacao_2022 > 0
            ORDER BY escolas_por_10k ASC NULLS LAST, populacao_2022 DESC
            LIMIT ${len(params)}
        """
    elif payload.analysis_type == "population_vs_health":
        question = "Onde há menor proporção de estabelecimentos CNES e leitos SUS por 10 mil habitantes?"
        sql = f"""
            SELECT cd_municipio, nm_municipio, sg_uf, populacao_2022,
                   qt_estabelecimentos_saude, qt_leitos_sus,
                   ROUND((qt_estabelecimentos_saude::numeric / NULLIF(populacao_2022, 0) * 10000), 2)::float8 AS unidades_saude_por_10k,
                   ROUND((qt_leitos_sus::numeric / NULLIF(populacao_2022, 0) * 10000), 2)::float8 AS leitos_sus_por_10k
            FROM atlas.mv_municipality_summary
            WHERE {where_sql} AND populacao_2022 > 0
            ORDER BY leitos_sus_por_10k ASC NULLS LAST, populacao_2022 DESC
            LIMIT ${len(params)}
        """
    else:
        question = "Quais municípios combinam menor densidade viária OSM com maior população por escola?"
        sql = f"""
            SELECT cd_municipio, nm_municipio, sg_uf, populacao_2022, qt_escolas_total,
                   extensao_viaria_km, densidade_viaria_km_km2,
                   ROUND((populacao_2022::numeric / NULLIF(qt_escolas_total, 0)), 1)::float8 AS hab_por_escola
            FROM atlas.mv_municipality_summary
            WHERE {where_sql} AND populacao_2022 > 0
            ORDER BY densidade_viaria_km_km2 ASC NULLS LAST, hab_por_escola DESC NULLS LAST
            LIMIT ${len(params)}
        """

    async with get_connection() as conn:
        rows = await conn.fetch(sql, *params)

    return {
        "analysis_type": payload.analysis_type,
        "question": question,
        "methodology_version": "1.0",
        "count": len(rows),
        "results": [dict(r) for r in rows],
        "methodological_note": _NON_CAUSALITY_NOTE,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/reports/municipality/{ibge_code}",
    tags=["reports"],
    summary="Gerar relatório analítico estruturado de um município (JSON, CSV ou Markdown)",
)
async def generate_municipality_report(
    ibge_code: str,
    format: Literal["json", "csv", "markdown"] = Query("json"),
) -> Response:
    profile = await get_municipality_profile(ibge_code)

    if format == "markdown":
        md = municipality_report_to_markdown(profile)
        return Response(
            content=md,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="relatorio_{profile["ibge_code"]}.md"'
            },
        )

    if format == "csv":
        flat = {
            "ibge_code": profile["ibge_code"],
            "name": profile["name"],
            "state": profile["state"]["abbr"],
            **{f"demo_{k}": v for k, v in profile["demography"].items()},
            **{f"edu_{k}": v for k, v in profile["education"].items()},
            **{f"health_{k}": v for k, v in profile["health"].items()},
            **{f"infra_{k}": v for k, v in profile["infrastructure"].items()},
        }
        return Response(
            content=rows_to_csv([flat]),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="relatorio_{profile["ibge_code"]}.csv"'
            },
        )

    return ORJSONResponse(content=profile)
