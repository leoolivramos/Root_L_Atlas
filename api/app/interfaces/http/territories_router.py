"""
api/app/interfaces/http/territories_router.py
=============================================
Endpoints `/api/v1/territories/*` (EP-07 / MVP-007 / MVP-008).

Suporta a hierarquia nacional `atlas.territories` (country -> state -> municipality
-> district -> census_sector) com compatibilidade graciosa com `atlas.municipios_mt`
e perfil municipal consolidado a partir de `atlas.mv_municipality_summary`.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import ORJSONResponse
from loguru import logger

from app.infrastructure.observability import get_correlation_id
from database import get_connection

router = APIRouter(prefix="/territories", tags=["territories"])


def _extract_ibge_code(territory_id: str) -> str:
    """Aceita tanto `municipality:5103403` quanto `5103403`."""
    return territory_id.split(":", 1)[1] if ":" in territory_id else territory_id


@router.get(
    "",
    summary="Listar territórios canônicos",
    response_class=ORJSONResponse,
)
async def list_territories(
    type: str | None = Query(None, description="country, state, municipality, district, census_sector"),
    state_code: str | None = Query(None, description="Código IBGE da UF (ex: 51)"),
    parent_id: str | None = Query(None, description="territory_id do território pai"),
    q: str | None = Query(None, min_length=2, description="Busca textual por nome ou código IBGE"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    clauses = ["1=1"]
    params: list[Any] = []
    if type:
        params.append(type)
        clauses.append(f"type = ${len(params)}")
    if state_code:
        params.append(state_code)
        clauses.append(f"state_code = ${len(params)}")
    if parent_id:
        params.append(parent_id)
        clauses.append(f"parent_id = ${len(params)}")
    if q:
        params.append(q)
        p = len(params)
        clauses.append(
            f"(ibge_code = ${p} OR name_ascii ILIKE '%' || unaccent(${p}) || '%')"
        )

    params.extend([limit, offset])
    sql = f"""
        SELECT territory_id, ibge_code, name, type, parent_id,
               state_code, state_abbr, area_km2::float8 AS area_km2,
               valid_from, valid_to, metadata
        FROM atlas.territories
        WHERE {' AND '.join(clauses)}
        ORDER BY type, name
        LIMIT ${len(params) - 1} OFFSET ${len(params)}
    """

    rows_list: list[dict[str, Any]] = []
    origin = "atlas.territories"
    try:
        async with get_connection() as conn:
            rows = await conn.fetch(sql, *params)
            rows_list = [dict(r) for r in rows]
    except Exception as exc:
        logger.debug(f"Fallback para municipios_mt em /territories: {exc}")

    # Fallback para municipios_mt se atlas.territories ainda estiver vazia
    if not rows_list and (type in (None, "municipality")) and not parent_id:
        origin = "atlas.municipios_mt_fallback"
        try:
            fb_clauses = ["1=1"]
            fb_params: list[Any] = []
            if state_code:
                fb_params.append(state_code)
                fb_clauses.append(f"cd_uf = ${len(fb_params)}")
            if q:
                fb_params.append(q)
                p = len(fb_params)
                fb_clauses.append(
                    f"(cd_municipio = ${p} OR nm_municipio_ascii ILIKE '%' || unaccent(${p}) || '%')"
                )
            fb_params.extend([limit, offset])
            async with get_connection() as conn:
                rows = await conn.fetch(
                    f"""
                    SELECT 'municipality:' || cd_municipio AS territory_id,
                           cd_municipio AS ibge_code,
                           nm_municipio AS name,
                           'municipality' AS type,
                           'state:' || cd_uf AS parent_id,
                           cd_uf AS state_code,
                           sg_uf AS state_abbr,
                           area_km2::float8 AS area_km2
                    FROM atlas.municipios_mt
                    WHERE {' AND '.join(fb_clauses)}
                    ORDER BY nm_municipio
                    LIMIT ${len(fb_params) - 1} OFFSET ${len(fb_params)}
                    """,
                    *fb_params,
                )
                rows_list = [dict(r) for r in rows]
        except Exception as exc:
            logger.debug(f"Fallback municipios_mt também indisponível: {exc}")

    return {
        "count": len(rows_list),
        "origin": origin,
        "territories": rows_list,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/{territory_id}",
    summary="Detalhe de uma unidade territorial",
    response_class=ORJSONResponse,
)
async def get_territory(
    territory_id: str,
    include_geometry: bool = Query(False, description="Incluir geometria GeoJSON simplificada"),
) -> dict[str, Any]:
    geom_expr = "ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, 0.001), 6)::json" if include_geometry else "NULL"
    ibge_code = _extract_ibge_code(territory_id)

    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT territory_id, ibge_code, name, type, parent_id,
                       state_code, state_abbr, area_km2::float8 AS area_km2,
                       valid_from, valid_to, metadata,
                       {geom_expr} AS geometry
                FROM atlas.territories
                WHERE territory_id = $1 OR ibge_code = $2
                ORDER BY (territory_id = $1) DESC
                LIMIT 1
                """,
                territory_id,
                ibge_code,
            )
            if row:
                return {
                    "territory": dict(row),
                    "correlation_id": get_correlation_id(),
                }
    except Exception as exc:
        logger.debug(f"Erro em atlas.territories/{territory_id}: {exc}")

    raise HTTPException(status_code=404, detail=f"Território '{territory_id}' não encontrado")


@router.get(
    "/{territory_id}/children",
    summary="Listar territórios filhos na hierarquia geográfica",
    response_class=ORJSONResponse,
)
async def get_territory_children(
    territory_id: str,
    limit: int = Query(200, ge=1, le=500),
) -> dict[str, Any]:
    try:
        async with get_connection() as conn:
            rows = await conn.fetch(
                """
                SELECT territory_id, ibge_code, name, type, parent_id,
                       state_code, state_abbr, area_km2::float8 AS area_km2
                FROM atlas.territories
                WHERE parent_id = $1
                ORDER BY name
                LIMIT $2
                """,
                territory_id,
                limit,
            )
            children = [dict(r) for r in rows]
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Erro ao consultar hierarquia territorial: {exc}")

    return {
        "parent_id": territory_id,
        "count": len(children),
        "children": children,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/{territory_id}/profile",
    summary="Perfil territorial consolidado de um município (MVP-008)",
    response_class=ORJSONResponse,
)
async def get_municipality_profile(territory_id: str) -> dict[str, Any]:
    """
    Consolida demografia (IBGE), educação (INEP), saúde (DATASUS/CNES) e
    infraestrutura viária (OSM) para um município, preservando fontes e limitações.
    """
    cd_mun = _extract_ibge_code(territory_id)
    if len(cd_mun) != 7 or not cd_mun.isdigit():
        raise HTTPException(
            status_code=400,
            detail="Perfil municipal exige código IBGE de 7 dígitos (ex: '5103403' ou 'municipality:5103403').",
        )

    try:
        async with get_connection() as conn:
            summary = await conn.fetchrow(
                """
                SELECT * FROM atlas.mv_municipality_summary
                WHERE cd_municipio = $1
                """,
                cd_mun,
            )
            if not summary:
                raise HTTPException(status_code=404, detail=f"Município '{cd_mun}' não encontrado")

            edu_acc = await conn.fetchrow(
                """
                SELECT
                    ROUND(AVG(a.distancia_eucl_km)::numeric, 2)::float8 AS dist_media_escola_km,
                    ROUND(AVG(a.dist_fund_eucl_km)::numeric, 2)::float8 AS dist_media_fund_pub_km
                FROM atlas.setores_censitarios s
                LEFT JOIN atlas.acessibilidade_educacional a ON a.cd_setor = s.cd_setor
                WHERE s.cd_municipio = $1
                """,
                cd_mun,
            )
            health_acc = await conn.fetchrow(
                """
                SELECT
                    ROUND(AVG(a.distancia_eucl_km)::numeric, 2)::float8 AS dist_media_unidade_saude_km,
                    ROUND(AVG(a.dist_hospital_eucl_km)::numeric, 2)::float8 AS dist_media_hospital_km
                FROM atlas.setores_censitarios s
                LEFT JOIN atlas.acessibilidade_saude a ON a.cd_setor = s.cd_setor
                WHERE s.cd_municipio = $1
                """,
                cd_mun,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Erro ao montar perfil municipal: {exc}")

    s = dict(summary)
    pop = s.get("populacao_2022") or 0
    schools_per_10k = round(s["qt_escolas_total"] / pop * 10_000, 2) if pop > 0 else None
    health_per_10k = round(s["qt_estabelecimentos_saude"] / pop * 10_000, 2) if pop > 0 else None
    sus_beds_per_10k = round(s["qt_leitos_sus"] / pop * 10_000, 2) if pop > 0 else None

    return {
        "territory_id": f"municipality:{cd_mun}",
        "ibge_code": cd_mun,
        "name": s["nm_municipio"],
        "state": {"code": s["cd_uf"], "abbr": s["sg_uf"]},
        "demography": {
            "population_2022": s["populacao_2022"],
            "area_km2": float(s["area_km2"]) if s["area_km2"] is not None else None,
            "population_density_per_km2": s["densidade_demografica"],
            "census_sectors": s["qt_setores"],
            "households_total": s["domicilios_total"],
        },
        "education": {
            "schools_active_total": s["qt_escolas_total"],
            "schools_public": s["qt_escolas_publicas"],
            "enrollments_basic": s["qt_matriculas_basicas"],
            "schools_per_10k_inhabitants": schools_per_10k,
            "avg_euclidean_dist_school_km": edu_acc["dist_media_escola_km"] if edu_acc else None,
            "avg_euclidean_dist_public_fund_km": edu_acc["dist_media_fund_pub_km"] if edu_acc else None,
        },
        "health": {
            "facilities_total": s["qt_estabelecimentos_saude"],
            "hospitals_with_beds": s["qt_hospitais"],
            "beds_total": s["qt_leitos_total"],
            "beds_sus": s["qt_leitos_sus"],
            "facilities_per_10k_inhabitants": health_per_10k,
            "sus_beds_per_10k_inhabitants": sus_beds_per_10k,
            "avg_euclidean_dist_facility_km": health_acc["dist_media_unidade_saude_km"] if health_acc else None,
            "avg_euclidean_dist_hospital_km": health_acc["dist_media_hospital_km"] if health_acc else None,
        },
        "infrastructure": {
            "road_network_km": s["extensao_viaria_km"],
            "road_density_km_per_km2": s["densidade_viaria_km_km2"],
        },
        "sources": [
            "IBGE — Censo Demográfico 2022",
            "INEP — Censo Escolar da Educação Básica",
            "DATASUS / Ministério da Saúde — CNES",
            "© OpenStreetMap contributors (ODbL 1.0)",
        ],
        "limitations": [
            "Distâncias de acessibilidade correspondem a estimativas euclidianas (linha reta), não tempo real de viagem.",
            "Indicadores per capita cruzam população do Censo 2022 com cadastros mais recentes (INEP/CNES).",
            "Extensão viária OSM depende da completude colaborativa em áreas rurais.",
        ],
        "correlation_id": get_correlation_id(),
    }
