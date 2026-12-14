"""
api/tests/test_v1_indicators_and_analytics.py
=============================================
Testes da Sprint 4: domínio analítico, séries históricas, comparação municipal,
cruzamentos exploratórios e exportações CSV/Markdown.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.domain.analytics import (
    build_territory_comparison,
    check_methodology_compatible,
    compute_time_series_summary,
    municipality_report_to_markdown,
    rows_to_csv,
)
from main import app


def test_domain_analytics_series_comparison_and_exporters() -> None:
    # Compatibilidade metodológica
    ok, _ = check_methodology_compatible(
        {"id": "a", "unit": "schools_per_10k", "methodology_version": "1.0"},
        {"id": "b", "unit": "schools_per_10k", "methodology_version": "1.0"},
    )
    assert ok is True
    bad, reason = check_methodology_compatible(
        {"id": "a", "unit": "schools", "methodology_version": "1.0"},
        {"id": "b", "unit": "inhabitants_per_km2", "methodology_version": "1.0"},
    )
    assert bad is False and "Unidades incompatíveis" in reason

    # Série histórica consistente + CAGR
    series = compute_time_series_summary(
        [
            {"reference_period": "2022", "value": 100.0, "methodology_version": "1.0"},
            {"reference_period": "2023", "value": None, "methodology_version": "1.0"},
            {"reference_period": "2024", "value": 121.0, "methodology_version": "1.0"},
        ]
    )
    assert series["methodology_consistent"] is True
    assert series["abs_change"] == 21.0
    assert series["pct_change"] == 21.0
    assert series["cagr_pct"] == 10.0
    assert series["null_points_count"] == 1

    # Quebra metodológica bloqueia variação direta
    broken = compute_time_series_summary(
        [
            {"reference_period": "2022", "value": 100.0, "methodology_version": "1.0"},
            {"reference_period": "2024", "value": 150.0, "methodology_version": "2.0"},
        ]
    )
    assert broken["methodology_consistent"] is False
    assert broken["abs_change"] is None

    # Comparação entre municípios + detecção de divergência de período e ausência
    comp = build_territory_comparison(
        [
            {"ibge_code": "5103403", "indicator_id": "schools_total", "value": 300, "unit": "schools", "reference_period": "2024", "methodology_version": "1.0"},
            {"ibge_code": "5108402", "indicator_id": "schools_total", "value": 120, "unit": "schools", "reference_period": "2023", "methodology_version": "1.0"},
        ],
        territory_codes=["5103403", "5108402", "5107602"],
        indicator_ids=["schools_total"],
    )
    assert comp["indicator_stats"]["schools_total"]["mean"] == 210.0
    assert len(comp["missing_pairs"]) == 1
    assert comp["missing_pairs"][0]["ibge_code"] == "5107602"
    assert len(comp["warnings"]) == 1

    # CSV e Markdown
    csv_out = rows_to_csv([{"ibge_code": "5103403", "value": 300}])
    assert "ibge_code,value" in csv_out and "5103403,300" in csv_out

    md = municipality_report_to_markdown(
        {
            "ibge_code": "5103403",
            "name": "Cuiabá",
            "state": {"abbr": "MT"},
            "demography": {"population_2022": 650877},
            "education": {"schools_active_total": 310},
            "health": {"beds_sus": 1500},
            "infrastructure": {"road_network_km": 4200},
            "sources": ["IBGE"],
            "limitations": ["Distância euclidiana."],
        }
    )
    assert "# Diagnóstico Territorial — Cuiabá (MT)" in md


@pytest.mark.asyncio
async def test_v1_indicators_csv_export_and_cross_analysis():
    mock_conn = MagicMock(
        fetch=AsyncMock(
            return_value=[
                {
                    "indicator_id": "population_density",
                    "territory_id": "municipality:5103403",
                    "ibge_code": "5103403",
                    "territory_name": "Cuiabá",
                    "reference_period": "2022",
                    "value": 197.73,
                    "unit": "inhabitants_per_km2",
                    "methodology_version": "1.0",
                    "rank_in_state": 2,
                    "percentile_in_state": 99.0,
                }
            ]
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        with patch("app.interfaces.http.indicators_router.get_connection") as get_conn:
            get_conn.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
            get_conn.return_value.__aexit__ = AsyncMock(return_value=None)
            resp = await client.get("/api/v1/indicators/population_density/values?format=csv")
            assert resp.status_code == 200
            assert "text/csv" in resp.headers["content-type"]
            assert "5103403" in resp.text

        with patch("app.interfaces.http.analytics_router.get_connection") as get_conn2:
            get_conn2.return_value.__aenter__ = AsyncMock(
                return_value=MagicMock(
                    fetch=AsyncMock(
                        return_value=[
                            {
                                "cd_municipio": "5103403",
                                "nm_municipio": "Cuiabá",
                                "sg_uf": "MT",
                                "populacao_2022": 650877,
                                "qt_escolas_total": 310,
                                "escolas_por_10k": 4.76,
                            }
                        ]
                    )
                )
            )
            get_conn2.return_value.__aexit__ = AsyncMock(return_value=None)
            resp2 = await client.post(
                "/api/v1/analytics/cross-analysis",
                json={"analysis_type": "population_vs_schools", "limit": 10},
            )
            assert resp2.status_code == 200
            body2 = resp2.json()
            assert body2["count"] == 1
            assert "causalidade" in body2["methodological_note"]
