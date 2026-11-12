"""
api/routers/search.py — Busca alfanumérica de feições
api/routers/accessibility.py — Métricas de acessibilidade
"""

# ── search.py ────────────────────────────────────────────────────────────────
from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import ORJSONResponse
from loguru import logger

from database import get_connection

search_router = APIRouter(prefix="/search", tags=["search"])


@search_router.get(
    "",
    summary="Busca de feições por texto",
    response_class=ORJSONResponse,
)
async def search_features(
    q: str = Query(..., min_length=2, description="Texto de busca"),
    layer: str = Query("all", description="Camada: municipios, escolas, setores, all"),
    limit: int = Query(20, ge=1, le=100),
) -> dict:
    """
    Busca textual usando pg_trgm (similaridade fuzzy).
    Retorna lista de feições com id, nome e bounding box.
    """
    results = []

    async with get_connection() as conn:
        if layer in ("municipios", "all"):
            rows = await conn.fetch(
                """
                SELECT
                    'municipio' AS tipo,
                    cd_municipio AS id,
                    nm_municipio AS nome,
                    ST_XMin(geom::box2d) AS xmin,
                    ST_YMin(geom::box2d) AS ymin,
                    ST_XMax(geom::box2d) AS xmax,
                    ST_YMax(geom::box2d) AS ymax,
                    similarity(unaccent(nm_municipio), unaccent($1)) AS score
                FROM atlas.municipios_mt
                WHERE unaccent(nm_municipio) % unaccent($1)
                   OR unaccent(nm_municipio) ILIKE '%' || unaccent($1) || '%'
                ORDER BY score DESC, nm_municipio
                LIMIT $2
                """,
                q, limit,
            )
            results.extend([dict(r) for r in rows])

        if layer in ("escolas", "all"):
            rows = await conn.fetch(
                """
                SELECT
                    'escola' AS tipo,
                    co_entidade::text AS id,
                    no_entidade AS nome,
                    ST_X(geom) - 0.01 AS xmin,
                    ST_Y(geom) - 0.01 AS ymin,
                    ST_X(geom) + 0.01 AS xmax,
                    ST_Y(geom) + 0.01 AS ymax,
                    similarity(unaccent(no_entidade), unaccent($1)) AS score,
                    no_municipio AS municipio,
                    nm_dependencia AS rede
                FROM atlas.escolas
                WHERE unaccent(no_entidade) % unaccent($1)
                   OR unaccent(no_entidade) ILIKE '%' || unaccent($1) || '%'
                ORDER BY score DESC, no_entidade
                LIMIT $2
                """,
                q, limit,
            )
            results.extend([dict(r) for r in rows])

        if layer in ("assentamentos", "all"):
            try:
                rows = await conn.fetch(
                    """
                    SELECT
                        'assentamento' AS tipo,
                        cd_sipra AS id,
                        nm_assentamento AS nome,
                        ST_XMin(geom::box2d) AS xmin,
                        ST_YMin(geom::box2d) AS ymin,
                        ST_XMax(geom::box2d) AS xmax,
                        ST_YMax(geom::box2d) AS ymax,
                        similarity(unaccent(nm_assentamento), unaccent($1)) AS score,
                        nm_municipio AS municipio,
                        modalidade AS rede
                    FROM atlas.assentamentos_rurais
                    WHERE unaccent(nm_assentamento) % unaccent($1)
                       OR unaccent(nm_assentamento) ILIKE '%' || unaccent($1) || '%'
                    ORDER BY score DESC, nm_assentamento
                    LIMIT $2
                    """,
                    q, limit,
                )
                results.extend([dict(r) for r in rows])
            except Exception as exc:
                logger.debug(f"Busca em assentamentos ignorada: {exc}")

        if layer in ("areas_uso_restrito", "all"):
            try:
                rows = await conn.fetch(
                    """
                    SELECT
                        'area_uso_restrito' AS tipo,
                        codigo_aru::text AS id,
                        nm_area AS nome,
                        ST_XMin(geom::box2d) AS xmin,
                        ST_YMin(geom::box2d) AS ymin,
                        ST_XMax(geom::box2d) AS xmax,
                        ST_YMax(geom::box2d) AS ymax,
                        similarity(unaccent(nm_area), unaccent($1)) AS score,
                        nm_municipio AS municipio,
                        categoria AS rede
                    FROM atlas.areas_uso_restrito
                    WHERE unaccent(nm_area) % unaccent($1)
                       OR unaccent(nm_area) ILIKE '%' || unaccent($1) || '%'
                    ORDER BY score DESC, nm_area
                    LIMIT $2
                    """,
                    q, limit,
                )
                results.extend([dict(r) for r in rows])
            except Exception as exc:
                logger.debug(f"Busca em areas_uso_restrito ignorada: {exc}")

        if layer in ("favelas", "all"):
            try:
                rows = await conn.fetch(
                    """
                    SELECT
                        'favela' AS tipo,
                        cd_fcu AS id,
                        nm_fcu AS nome,
                        ST_XMin(geom::box2d) AS xmin,
                        ST_YMin(geom::box2d) AS ymin,
                        ST_XMax(geom::box2d) AS xmax,
                        ST_YMax(geom::box2d) AS ymax,
                        similarity(unaccent(nm_fcu), unaccent($1)) AS score,
                        nm_municipio AS municipio,
                        'Comunidade Urbana' AS rede
                    FROM atlas.favelas_comunidades_urbanas
                    WHERE unaccent(nm_fcu) % unaccent($1)
                       OR unaccent(nm_fcu) ILIKE '%' || unaccent($1) || '%'
                    ORDER BY score DESC, nm_fcu
                    LIMIT $2
                    """,
                    q, limit,
                )
                results.extend([dict(r) for r in rows])
            except Exception as exc:
                logger.debug(f"Busca em favelas ignorada: {exc}")

        if layer in ("quilombolas", "all"):
            try:
                rows = await conn.fetch(
                    """
                    SELECT
                        'quilombola' AS tipo,
                        cd_tq AS id,
                        nm_comunidade AS nome,
                        ST_XMin(geom::box2d) AS xmin,
                        ST_YMin(geom::box2d) AS ymin,
                        ST_XMax(geom::box2d) AS xmax,
                        ST_YMax(geom::box2d) AS ymax,
                        similarity(unaccent(nm_comunidade), unaccent($1)) AS score,
                        nm_municipio AS municipio,
                        status_delimitacao AS rede
                    FROM atlas.territorios_quilombolas
                    WHERE unaccent(nm_comunidade) % unaccent($1)
                       OR unaccent(nm_comunidade) ILIKE '%' || unaccent($1) || '%'
                    ORDER BY score DESC, nm_comunidade
                    LIMIT $2
                    """,
                    q, limit,
                )
                results.extend([dict(r) for r in rows])
            except Exception as exc:
                logger.debug(f"Busca em quilombolas ignorada: {exc}")

        if layer in ("localidades", "all"):
            try:
                rows = await conn.fetch(
                    """
                    SELECT
                        'localidade' AS tipo,
                        cd_localidade AS id,
                        nm_localidade AS nome,
                        lat - 0.02 AS ymin,
                        lon - 0.02 AS xmin,
                        lat + 0.02 AS ymax,
                        lon + 0.02 AS xmax,
                        similarity(unaccent(nm_localidade), unaccent($1)) AS score,
                        nm_municipio AS municipio,
                        categoria AS rede
                    FROM atlas.localidades_ibge
                    WHERE unaccent(nm_localidade) % unaccent($1)
                       OR unaccent(nm_localidade) ILIKE '%' || unaccent($1) || '%'
                    ORDER BY score DESC, nm_localidade
                    LIMIT $2
                    """,
                    q, limit,
                )
                results.extend([dict(r) for r in rows])
            except Exception as exc:
                logger.debug(f"Busca em localidades ignorada: {exc}")

    # Ordena globalmente por score
    results.sort(key=lambda x: x.get("score", 0), reverse=True)

    return {
        "query": q,
        "count": len(results),
        "results": results[:limit],
    }
