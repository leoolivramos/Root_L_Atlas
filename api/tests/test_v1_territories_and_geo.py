"""
api/tests/test_v1_territories_and_geo.py
========================================
Testes dos endpoints /api/v1/territories e /api/v1/geo (Sprint 3).
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from main import app


@pytest.mark.asyncio
async def test_v1_municipality_profile_endpoint():
    mock_conn = MagicMock(
        fetchrow=AsyncMock(
            side_effect=[
                {
                    "cd_municipio": "5103403",
                    "nm_municipio": "Cuiabá",
                    "cd_uf": "51",
                    "sg_uf": "MT",
                    "area_km2": 3291.8,
                    "populacao_2022": 650877,
                    "densidade_demografica": 197.73,
                    "qt_setores": 950,
                    "domicilios_total": 240000,
                    "qt_escolas_total": 310,
                    "qt_escolas_publicas": 210,
                    "qt_matriculas_basicas": 135000,
                    "qt_estabelecimentos_saude": 1200,
                    "qt_hospitais": 25,
                    "qt_leitos_total": 2200,
                    "qt_leitos_sus": 1500,
                    "extensao_viaria_km": 4200.5,
                    "densidade_viaria_km_km2": 1.276,
                },
                {"dist_media_escola_km": 0.85, "dist_media_fund_pub_km": 1.12},
                {"dist_media_unidade_saude_km": 0.95, "dist_media_hospital_km": 3.4},
            ]
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        with patch("app.interfaces.http.territories_router.get_connection") as get_conn:
            get_conn.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
            get_conn.return_value.__aexit__ = AsyncMock(return_value=None)
            resp = await client.get("/api/v1/territories/municipality:5103403/profile")
            assert resp.status_code == 200
            data = resp.json()
            assert data["ibge_code"] == "5103403"
            assert data["education"]["schools_active_total"] == 310
            assert data["health"]["beds_sus"] == 1500
            assert data["infrastructure"]["road_network_km"] == 4200.5
            assert len(data["limitations"]) >= 1


@pytest.mark.asyncio
async def test_v1_geo_query_validation_and_accessibility_health():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Buffer sem coordenadas deve retornar 422
        bad = await client.post(
            "/api/v1/geo/query",
            json={"layer": "escolas", "operation": "buffer", "radius_km": 5.0},
        )
        assert bad.status_code == 422

        # Acessibilidade de saúde com banco mockado
        mock_conn = MagicMock(
            fetchrow=AsyncMock(
                return_value={
                    "total_setores": 100,
                    "populacao_total": 50000,
                    "pop_com_acesso": 42000,
                    "dist_media_km": 1.8,
                    "dist_media_alvo_km": 4.2,
                }
            )
        )
        with patch("app.interfaces.http.geo_router.get_connection") as get_conn:
            get_conn.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
            get_conn.return_value.__aexit__ = AsyncMock(return_value=None)
            resp = await client.post(
                "/api/v1/geo/accessibility",
                json={"domain": "health", "municipality_code": "5103403", "threshold_km": 5.0},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["domain"] == "health"
            assert body["method"] == "distancia_euclidiana"
            assert body["summary"]["population_within_threshold_pct"] == 84.0
