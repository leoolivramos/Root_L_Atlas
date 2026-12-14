"""
api/app/interfaces/http/geo_router.py
=====================================
Operações espaciais controladas `/api/v1/geo/query` e `/api/v1/geo/accessibility`
(EP-08 / ADR-006).

Regras de segurança:
- Lista fechada (allowlist) de camadas consultáveis
- Limite rígido de feições (`<= 200`) e raio de buffer (`<= 100 km`)
- 100% consultas SQL parametrizadas (zero concatenação de input do usuário)
- Declaração obrigatória de método e limitações em toda métrica de acessibilidade
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import ORJSONResponse
from pydantic import BaseModel, Field

from app.infrastructure.observability import get_correlation_id
from database import get_connection

router = APIRouter(prefix="/geo", tags=["geospatial"])

ALLOWED_SPATIAL_LAYERS: dict[str, tuple[str, str, str, str]] = {
    "municipios": ("atlas.municipios_mt", "cd_municipio", "nm_municipio", "geom"),
    "setores": ("atlas.setores_censitarios", "cd_setor", "COALESCE(nm_bairro, nm_distrito, cd_setor)", "geom"),
    "escolas": ("atlas.escolas", "co_entidade::text", "no_entidade", "geom"),
    "saude": ("atlas.estabelecimentos_saude", "co_cnes", "COALESCE(no_fantasia, no_razao_social)", "geom"),
    "malha_viaria": ("atlas.malha_viaria_osm", "osm_id::text", "COALESCE(name, highway)", "geom"),
}


class SpatialQueryRequest(BaseModel):
    layer: Literal["municipios", "setores", "escolas", "saude", "malha_viaria"]
    operation: Literal["intersects", "within", "buffer"] = "intersects"
    municipality_code: str | None = Field(default=None, pattern=r"^[0-9]{7}$")
    point_lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    point_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    radius_km: float = Field(default=5.0, ge=0.1, le=100.0)
    limit: int = Field(default=50, ge=1, le=200)


class AccessibilityQueryRequest(BaseModel):
    domain: Literal["education", "health"]
    municipality_code: str = Field(..., pattern=r"^[0-9]{7}$")
    threshold_km: float = Field(default=5.0, ge=0.5, le=100.0)


@router.post(
    "/query",
    summary="Consulta espacial controlada (intersects, within, buffer)",
    response_class=ORJSONResponse,
)
async def run_spatial_query(payload: SpatialQueryRequest) -> dict[str, Any]:
    table, id_col, name_col, geom_col = ALLOWED_SPATIAL_LAYERS[payload.layer]

    if payload.operation == "buffer":
        if payload.point_lon is None or payload.point_lat is None:
            raise HTTPException(
                status_code=422,
                detail="Operação 'buffer' exige 'point_lon' e 'point_lat'.",
            )
        sql = f"""
            SELECT
                {id_col} AS id,
                {name_col} AS name,
                ROUND((ST_Distance({geom_col}::geography, ST_SetSRID(ST_MakePoint($1, $2), 4326)::geography) / 1000.0)::numeric, 3)::float8 AS distance_km,
                ST_AsGeoJSON(ST_SimplifyPreserveTopology({geom_col}, 0.0005), 6)::json AS geometry
            FROM {table}
            WHERE ST_DWithin(
                {geom_col}::geography,
                ST_SetSRID(ST_MakePoint($1, $2), 4326)::geography,
                $3 * 1000.0
            )
            ORDER BY distance_km ASC
            LIMIT $4
        """
        params: list[Any] = [payload.point_lon, payload.point_lat, payload.radius_km, payload.limit]
    else:
        if not payload.municipality_code:
            raise HTTPException(
                status_code=422,
                detail=f"Operação '{payload.operation}' exige 'municipality_code' (7 dígitos IBGE).",
            )
        spatial_pred = "ST_Within" if payload.operation == "within" else "ST_Intersects"
        sql = f"""
            SELECT
                t.{id_col} AS id,
                t.{name_col} AS name,
                ST_AsGeoJSON(ST_SimplifyPreserveTopology(t.{geom_col}, 0.0005), 6)::json AS geometry
            FROM {table} t
            JOIN atlas.municipios_mt m ON m.cd_municipio = $1
            WHERE t.{geom_col} && m.geom
              AND {spatial_pred}(t.{geom_col}, m.geom)
            LIMIT $2
        """
        params = [payload.municipality_code, payload.limit]

    async with get_connection() as conn:
        rows = await conn.fetch(sql, *params)

    features = [
        {
            "type": "Feature",
            "id": r["id"],
            "geometry": r["geometry"],
            "properties": {
                k: v for k, v in dict(r).items() if k != "geometry"
            },
        }
        for r in rows
    ]

    return {
        "type": "FeatureCollection",
        "features": features,
        "meta": {
            "layer": payload.layer,
            "operation": payload.operation,
            "count": len(features),
            "limit": payload.limit,
            "crs": "EPSG:4326",
            "method_note": "Buffer calculado sobre elipsoide WGS84 (PostGIS geography) em linha reta.",
        },
        "correlation_id": get_correlation_id(),
    }


@router.post(
    "/accessibility",
    summary="Análise de acessibilidade territorial (Educação ou Saúde)",
    response_class=ORJSONResponse,
)
async def run_accessibility_analysis(payload: AccessibilityQueryRequest) -> dict[str, Any]:
    if payload.domain == "education":
        sql = """
            SELECT
                COUNT(*)::int AS total_setores,
                COALESCE(SUM(s.pop_total), 0)::bigint AS populacao_total,
                COALESCE(SUM(s.pop_total) FILTER (WHERE a.dist_fund_eucl_km <= $2), 0)::bigint AS pop_com_acesso,
                ROUND(AVG(a.distancia_eucl_km)::numeric, 2)::float8 AS dist_media_km,
                ROUND(AVG(a.dist_fund_eucl_km)::numeric, 2)::float8 AS dist_media_alvo_km
            FROM atlas.setores_censitarios s
            LEFT JOIN atlas.acessibilidade_educacional a ON a.cd_setor = s.cd_setor
            WHERE s.cd_municipio = $1
        """
        source = "INEP (Censo Escolar) + IBGE (Setores Censitários 2022)"
        target_label = "escola pública de ensino fundamental"
    else:
        sql = """
            SELECT
                COUNT(*)::int AS total_setores,
                COALESCE(SUM(s.pop_total), 0)::bigint AS populacao_total,
                COALESCE(SUM(s.pop_total) FILTER (WHERE a.distancia_eucl_km <= $2), 0)::bigint AS pop_com_acesso,
                ROUND(AVG(a.distancia_eucl_km)::numeric, 2)::float8 AS dist_media_km,
                ROUND(AVG(a.dist_hospital_eucl_km)::numeric, 2)::float8 AS dist_media_alvo_km
            FROM atlas.setores_censitarios s
            LEFT JOIN atlas.acessibilidade_saude a ON a.cd_setor = s.cd_setor
            WHERE s.cd_municipio = $1
        """
        source = "DATASUS/CNES + IBGE (Setores Censitários 2022)"
        target_label = "estabelecimento de saúde / hospital com leitos"

    async with get_connection() as conn:
        row = await conn.fetchrow(sql, payload.municipality_code, payload.threshold_km)

    if not row or row["total_setores"] == 0:
        raise HTTPException(
            status_code=404,
            detail=f"Sem dados de setores/acessibilidade para o município '{payload.municipality_code}'.",
        )

    pop_total = int(row["populacao_total"] or 0)
    pop_com_acesso = int(row["pop_com_acesso"] or 0)
    pct = round((pop_com_acesso / pop_total * 100.0), 2) if pop_total > 0 else None

    return {
        "domain": payload.domain,
        "municipality_code": payload.municipality_code,
        "threshold_km": payload.threshold_km,
        "method": "distancia_euclidiana",
        "methodological_note": (
            f"ESTIMATIVA: Distância euclidiana (linha reta) até {target_label}. "
            "Não representa tempo de deslocamento real sobre a rede viária."
        ),
        "source": source,
        "summary": {
            "total_sectors": row["total_setores"],
            "population_total": pop_total,
            "population_within_threshold": pop_com_acesso,
            "population_within_threshold_pct": pct,
            "avg_distance_km": row["dist_media_km"],
            "avg_target_distance_km": row["dist_media_alvo_km"],
        },
        "correlation_id": get_correlation_id(),
    }
