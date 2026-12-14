"""
pipeline/transforms/geo_metrics.py
==================================
Métricas geoespaciais do Atlas Geo (Sprint 3 / EP-08):
1. Acessibilidade territorial a estabelecimentos de saúde (CNES/DATASUS)
2. Métricas municipais de malha viária (OpenStreetMap — ODbL 1.0)

Princípio metodológico:
- Distância euclidiana (linha reta) é sempre explicitamente rotulada e nunca
  apresentada como tempo real de deslocamento em rede viária.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

_NOTA_ACESSIB_SAUDE = (
    "ESTIMATIVA: Distância euclidiana (linha reta) entre centróide do setor censitário "
    "e estabelecimentos CNES. Não representa tempo real de deslocamento em rede viária."
)

_HIGHWAY_RODOVIAS = {
    "motorway", "trunk", "primary", "secondary",
    "motorway_link", "trunk_link", "primary_link", "secondary_link",
}
_HIGHWAY_URBANAS = {"tertiary", "tertiary_link", "residential", "unclassified", "service"}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância geodésica aproximada em quilômetros (fórmula de Haversine)."""
    r = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 3)


def compute_health_accessibility_records(
    sectors: list[dict[str, Any]],
    facilities: list[dict[str, Any]],
    *,
    pipeline_version: str = "2.0.0-alpha.3",
) -> list[dict[str, Any]]:
    """
    Calcula acessibilidade euclidiana (Haversine) setor <-> estabelecimentos CNES em Python puro.
    Retorna lista de dicts pronta para DataFrame/Parquet/PostGIS (`atlas.acessibilidade_saude`).
    """
    valid_facs = [
        f
        for f in facilities
        if f.get("lat") is not None and f.get("lon") is not None and f.get("co_cnes")
    ]
    hospitals = [f for f in valid_facs if int(f.get("qt_leitos_total") or 0) > 0]
    now_iso = datetime.now(timezone.utc).isoformat()
    results: list[dict[str, Any]] = []

    for sec in sectors:
        cd_setor = str(sec["cd_setor"])
        slat, slon = sec.get("lat"), sec.get("lon")
        pop_total = int(sec.get("pop_total") or 0)

        if slat is None or slon is None or not valid_facs:
            results.append(
                {
                    "cd_setor": cd_setor,
                    "co_cnes_mais_proximo": None,
                    "distancia_eucl_km": None,
                    "co_cnes_hospital_prox": None,
                    "dist_hospital_eucl_km": None,
                    "qt_unidades_5km": 0,
                    "qt_unidades_10km": 0,
                    "qt_hospitais_10km": 0,
                    "leitos_sus_10km": 0,
                    "pop_sem_acesso_proxy": pop_total,
                    "metodo_calculo": "distancia_euclidiana",
                    "nota_metodologica": _NOTA_ACESSIB_SAUDE,
                    "data_calculo": now_iso,
                    "versao_pipeline": pipeline_version,
                }
            )
            continue

        nearest_cnes = None
        nearest_dist = float("inf")
        qt_5 = 0
        qt_10 = 0
        leitos_sus_10 = 0

        for f in valid_facs:
            d = haversine_km(float(slat), float(slon), float(f["lat"]), float(f["lon"]))
            if d < nearest_dist:
                nearest_dist = d
                nearest_cnes = str(f["co_cnes"])
            if d <= 5.0:
                qt_5 += 1
            if d <= 10.0:
                qt_10 += 1
                leitos_sus_10 += int(f.get("qt_leitos_sus") or 0)

        nearest_hosp = None
        nearest_hosp_dist: float | None = None
        qt_hosp_10 = 0
        if hospitals:
            min_hd = float("inf")
            for h in hospitals:
                d = haversine_km(float(slat), float(slon), float(h["lat"]), float(h["lon"]))
                if d < min_hd:
                    min_hd = d
                    nearest_hosp = str(h["co_cnes"])
                if d <= 10.0:
                    qt_hosp_10 += 1
            nearest_hosp_dist = round(min_hd, 3)

        pop_sem_acesso = pop_total if nearest_dist > 10.0 else 0

        results.append(
            {
                "cd_setor": cd_setor,
                "co_cnes_mais_proximo": nearest_cnes,
                "distancia_eucl_km": round(nearest_dist, 3),
                "co_cnes_hospital_prox": nearest_hosp,
                "dist_hospital_eucl_km": nearest_hosp_dist,
                "qt_unidades_5km": qt_5,
                "qt_unidades_10km": qt_10,
                "qt_hospitais_10km": qt_hosp_10,
                "leitos_sus_10km": leitos_sus_10,
                "pop_sem_acesso_proxy": pop_sem_acesso,
                "metodo_calculo": "distancia_euclidiana",
                "nota_metodologica": _NOTA_ACESSIB_SAUDE,
                "data_calculo": now_iso,
                "versao_pipeline": pipeline_version,
            }
        )

    return results


def compute_health_accessibility_euclidean(
    setores_gold_path: Path,
    cnes_gold_path: Path,
    gold_path: Path,
) -> Path:
    """
    Calcula acessibilidade educacional/saúde (saúde CNES) a partir dos GeoParquets Gold
    usando projeção métrica SIRGAS 2000 / UTM ou KDTree quando disponível.
    """
    import geopandas as gpd
    import pandas as pd

    logger.info("[Atlas Geo] Calculando acessibilidade euclidiana à Saúde (CNES)...")
    setores = gpd.read_parquet(setores_gold_path)
    cnes = gpd.read_parquet(cnes_gold_path)

    setores_pts = setores.copy()
    if "centroide" in setores_pts.columns and setores_pts["centroide"].notna().any():
        cent = gpd.GeoSeries(setores_pts["centroide"], crs="EPSG:4326")
    else:
        cent = setores_pts.geometry.to_crs("EPSG:5880").centroid.to_crs("EPSG:4326")

    sec_records = [
        {
            "cd_setor": row["cd_setor"],
            "pop_total": row.get("pop_total", 0),
            "lat": pt.y if pt is not None and not pt.is_empty else None,
            "lon": pt.x if pt is not None and not pt.is_empty else None,
        }
        for (_, row), pt in zip(setores_pts.iterrows(), cent)
    ]

    fac_records = [
        {
            "co_cnes": row["co_cnes"],
            "qt_leitos_total": row.get("qt_leitos_total", 0),
            "qt_leitos_sus": row.get("qt_leitos_sus", 0),
            "lat": geom.y if geom is not None and not geom.is_empty else None,
            "lon": geom.x if geom is not None and not geom.is_empty else None,
        }
        for (_, row), geom in zip(cnes.iterrows(), cnes.geometry)
    ]

    rows = compute_health_accessibility_records(sec_records, fac_records)
    df_out = pd.DataFrame(rows)
    gold_path.mkdir(parents=True, exist_ok=True)
    out_file = gold_path / "acessibilidade_saude.parquet"
    df_out.to_parquet(out_file, index=False, compression="snappy")
    logger.success(f"[Atlas Geo] Acessibilidade Saúde salva: {out_file} ({len(df_out):,} setores)")
    return out_file


def aggregate_road_metrics_records(
    road_segments: list[dict[str, Any]],
    municipality_areas_km2: dict[str, float],
) -> list[dict[str, Any]]:
    """
    Agrega métricas viárias por município a partir de segmentos já atribuídos a `co_municipio`.
    Função pura e determinística (testável sem GeoPandas).
    """
    agg: dict[str, dict[str, float | int]] = {}
    for seg in road_segments:
        co_mun = str(seg.get("co_municipio") or "").strip()
        if not co_mun:
            continue
        length_km = float(seg.get("length_m") or 0.0) / 1000.0
        highway = str(seg.get("highway") or "").strip().lower()

        bucket = agg.setdefault(
            co_mun,
            {"total_km": 0.0, "rodovias_km": 0.0, "urbana_km": 0.0, "qt_segmentos": 0},
        )
        bucket["total_km"] += length_km
        if highway in _HIGHWAY_RODOVIAS:
            bucket["rodovias_km"] += length_km
        elif highway in _HIGHWAY_URBANAS:
            bucket["urbana_km"] += length_km
        bucket["qt_segmentos"] = int(bucket["qt_segmentos"]) + 1

    now_iso = datetime.now(timezone.utc).isoformat()
    output: list[dict[str, Any]] = []
    for co_mun, area_km2 in sorted(municipality_areas_km2.items()):
        stats = agg.get(co_mun, {"total_km": 0.0, "rodovias_km": 0.0, "urbana_km": 0.0, "qt_segmentos": 0})
        total_km = round(float(stats["total_km"]), 3)
        density = round(total_km / area_km2, 4) if area_km2 and area_km2 > 0 else None
        output.append(
            {
                "co_municipio": co_mun,
                "extensao_total_km": total_km,
                "extensao_rodovias_km": round(float(stats["rodovias_km"]), 3),
                "extensao_urbana_km": round(float(stats["urbana_km"]), 3),
                "densidade_viaria_km_km2": density,
                "qt_segmentos": int(stats["qt_segmentos"]),
                "atribuicao_licenca": "© OpenStreetMap contributors (ODbL 1.0)",
                "data_calculo": now_iso,
            }
        )
    return output


def compute_road_network_metrics(
    osm_gold_path: Path,
    municipios_gold_path: Path,
    gold_path: Path,
) -> Path:
    """Cruza espacialmente a malha viária OSM Gold com polígonos municipais e calcula extensão/densidade."""
    import geopandas as gpd
    import pandas as pd

    logger.info("[Atlas Geo] Calculando métricas viárias municipais (OSM ODbL 1.0)...")
    roads = gpd.read_parquet(osm_gold_path)
    mun = gpd.read_parquet(municipios_gold_path)

    joined = gpd.sjoin(
        roads[["osm_id", "highway", "length_m", "geometry"]],
        mun[["cd_municipio", "geometry"]],
        how="inner",
        predicate="intersects",
    )

    areas = {
        str(row["cd_municipio"]): float(row.get("area_km2") or 0.0)
        for _, row in mun.iterrows()
    }
    seg_records = [
        {
            "co_municipio": row["cd_municipio"],
            "highway": row.get("highway"),
            "length_m": row.get("length_m", 0.0),
        }
        for _, row in joined.iterrows()
    ]
    rows = aggregate_road_metrics_records(seg_records, areas)
    df_out = pd.DataFrame(rows)
    gold_path.mkdir(parents=True, exist_ok=True)
    out_file = gold_path / "metricas_viarias_municipais.parquet"
    df_out.to_parquet(out_file, index=False, compression="snappy")
    logger.success(
        f"[Atlas Geo] Métricas viárias salvas: {out_file} ({len(df_out):,} municípios)"
    )
    return out_file
