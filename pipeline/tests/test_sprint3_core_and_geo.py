"""
pipeline/tests/test_sprint3_core_and_geo.py
===========================================
Testes da Sprint 3 — Atlas Core & Geo:
- EntityResolver (código IBGE exato, fallback spatial_within, recusa de match por nome)
- Acessibilidade euclidiana à Saúde (Haversine + hospitais + nota metodológica)
- Métricas viárias municipais (extensão total/rodovias/urbana, densidade, atribuição ODbL)
"""
from __future__ import annotations

from core.entity_resolver import (
    EntityResolver,
    ResolutionMethod,
    canonical_territory_id,
    normalize_ibge_municipality_code,
)
from transforms.geo_metrics import (
    aggregate_road_metrics_records,
    compute_health_accessibility_records,
    haversine_km,
)


def test_entity_resolver_explicit_methods_never_match_by_name() -> None:
    resolver = EntityResolver(valid_municipality_codes=["5103403", "5108402"])

    assert normalize_ibge_municipality_code("5103403") == "5103403"
    assert normalize_ibge_municipality_code("invalid") is None
    assert canonical_territory_id("municipality", "5103403") == "municipality:5103403"

    # 1. Código IBGE exato (INEP)
    r_exact = resolver.resolve_record(
        dataset_id="inep_censo_escolar",
        entity_type="school",
        external_id="51000123",
        ibge_municipality_code="5103403",
        display_name="Escola Estadual Cuiabá",
    )
    assert r_exact.resolved is True
    assert r_exact.method == ResolutionMethod.INEP_EXACT
    assert r_exact.territory_id == "municipality:5103403"
    assert r_exact.confidence == 1.0

    # 2. Fallback por contenção espacial explícita (CNES sem código válido)
    r_spatial = resolver.resolve_record(
        dataset_id="datasus_cnes",
        entity_type="health_facility",
        external_id="2654321",
        ibge_municipality_code=None,
        spatial_municipality_code="5108402",
        display_name="UBS Várzea Grande",
    )
    assert r_spatial.resolved is True
    assert r_spatial.method == ResolutionMethod.SPATIAL_WITHIN
    assert r_spatial.territory_id == "municipality:5108402"
    assert r_spatial.confidence == 0.95

    # 3. Sem código nem contenção: jamais infere por nome parecido
    r_manual = resolver.resolve_record(
        dataset_id="datasus_cnes",
        entity_type="health_facility",
        external_id="9999999",
        ibge_municipality_code="9999999",
        spatial_municipality_code=None,
        display_name="Cuiabá",
    )
    assert r_manual.resolved is False
    assert r_manual.method == ResolutionMethod.MANUAL_REVIEW
    assert r_manual.territory_id is None


def test_health_accessibility_records_calculation() -> None:
    # Distância conhecida ~0 km para mesmo ponto
    assert haversine_km(-15.601, -56.097, -15.601, -56.097) == 0.0

    sectors = [
        {"cd_setor": "510340305000001", "lat": -15.601, "lon": -56.097, "pop_total": 500},
        {"cd_setor": "510340305000002", "lat": -14.000, "lon": -56.097, "pop_total": 200},
    ]
    facilities = [
        {"co_cnes": "0000001", "lat": -15.602, "lon": -56.097, "qt_leitos_total": 0, "qt_leitos_sus": 0},
        {"co_cnes": "0000002", "lat": -15.620, "lon": -56.097, "qt_leitos_total": 80, "qt_leitos_sus": 60},
    ]

    out = compute_health_accessibility_records(sectors, facilities)
    assert len(out) == 2

    s1, s2 = out[0], out[1]
    assert s1["co_cnes_mais_proximo"] == "0000001"
    assert s1["co_cnes_hospital_prox"] == "0000002"
    assert s1["qt_unidades_5km"] == 2
    assert s1["leitos_sus_10km"] == 60
    assert s1["pop_sem_acesso_proxy"] == 0
    assert s1["metodo_calculo"] == "distancia_euclidiana"

    # Setor distante (>10km) contabiliza população proxy sem acesso
    assert s2["distancia_eucl_km"] > 100.0
    assert s2["pop_sem_acesso_proxy"] == 200


def test_road_network_metrics_aggregation() -> None:
    segments = [
        {"co_municipio": "5103403", "highway": "primary", "length_m": 10_000.0},
        {"co_municipio": "5103403", "highway": "residential", "length_m": 5_000.0},
        {"co_municipio": "5108402", "highway": "trunk", "length_m": 4_000.0},
    ]
    areas = {"5103403": 3000.0, "5108402": 1000.0}

    rows = aggregate_road_metrics_records(segments, areas)
    by_mun = {r["co_municipio"]: r for r in rows}

    assert by_mun["5103403"]["extensao_total_km"] == 15.0
    assert by_mun["5103403"]["extensao_rodovias_km"] == 10.0
    assert by_mun["5103403"]["extensao_urbana_km"] == 5.0
    assert by_mun["5103403"]["densidade_viaria_km_km2"] == 0.005
    assert "ODbL 1.0" in by_mun["5103403"]["atribuicao_licenca"]
    assert by_mun["5108402"]["qt_segmentos"] == 1
