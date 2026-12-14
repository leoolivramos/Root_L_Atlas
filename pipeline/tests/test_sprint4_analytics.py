"""
pipeline/tests/test_sprint4_analytics.py
========================================
Testes da Sprint 4 — Atlas Analytics Engine:
- Leitura de definições formais em `contracts/indicators/mvp_indicators.yaml`
- Cálculo determinístico dos 8 indicadores do MVP com ranking/percentil
- Preservação rigorosa de NULL != 0 quando faltam dados
"""
from __future__ import annotations

from analytics.duckdb_engine import (
    compute_mvp_indicators_from_records,
    load_indicator_definitions,
)


def test_load_indicator_definitions_returns_8_mvp_indicators() -> None:
    defs = load_indicator_definitions()
    ids = {d["id"] for d in defs}
    assert {
        "population_total",
        "population_density",
        "schools_total",
        "schools_per_10k_inhabitants",
        "health_facilities_total",
        "health_facilities_per_10k_inhabitants",
        "sus_beds_per_10k_inhabitants",
        "road_density_km_per_km2",
    }.issubset(ids)


def test_compute_mvp_indicators_ranks_and_preserves_nulls() -> None:
    municipalities = [
        {"cd_municipio": "5103403", "populacao_2022": 600_000, "area_km2": 3000.0},
        {"cd_municipio": "5108402", "populacao_2022": 300_000, "area_km2": 1000.0},
        {"cd_municipio": "5100000", "populacao_2022": None, "area_km2": 500.0},
    ]
    schools = {"5103403": 300, "5108402": 120}
    health = {
        "5103403": {"facilities": 600, "sus_beds": 1200},
        "5108402": {"facilities": 150, "sus_beds": 300},
    }
    roads = {"5103403": 3000.0, "5108402": 1500.0}

    records = compute_mvp_indicators_from_records(
        municipalities,
        schools_by_mun=schools,
        health_by_mun=health,
        roads_by_mun=roads,
    )

    by_key = {(r.indicator_id, r.ibge_code): r for r in records}

    # Densidade demográfica: VG (300 hab/km2) > Cuiabá (200 hab/km2); 5100000 = NULL (nunca 0)
    assert by_key[("population_density", "5108402")].value == 300.0
    assert by_key[("population_density", "5108402")].rank_in_state == 1
    assert by_key[("population_density", "5103403")].value == 200.0
    assert by_key[("population_density", "5103403")].rank_in_state == 2
    assert by_key[("population_density", "5100000")].value is None
    assert by_key[("population_density", "5100000")].rank_in_state is None

    # Escolas por 10k: Cuiabá 300/600k*10k = 5.0; 5100000 sem dado = NULL
    assert by_key[("schools_per_10k_inhabitants", "5103403")].value == 5.0
    assert by_key[("schools_total", "5100000")].value is None

    # Leitos SUS por 10k: Cuiabá 1200/600k*10k = 20.0
    assert by_key[("sus_beds_per_10k_inhabitants", "5103403")].value == 20.0

    # Densidade viária: VG 1500/1000 = 1.5 km/km2
    assert by_key[("road_density_km_per_km2", "5108402")].value == 1.5
