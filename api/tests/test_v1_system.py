"""
api/tests/test_v1_system.py — Testes dos endpoints /api/v1, contratos e X-Correlation-ID (Sprint 1).
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from main import app


@pytest.mark.asyncio
async def test_v1_system_info_and_correlation_id_generated():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get("/api/v1/system/info")
        assert resp.status_code == 200
        assert "X-Correlation-ID" in resp.headers
        data = resp.json()
        assert data["api_prefix"] == "/api/v1"
        assert data["contracts_loaded"]["datasets"] >= 4
        assert data["contracts_loaded"]["indicators"] >= 8
        assert data["contracts_loaded"]["ai_tools"] == 14
        assert data["correlation_id"] == resp.headers["X-Correlation-ID"]


@pytest.mark.asyncio
async def test_v1_preserves_incoming_correlation_id():
    custom_cid = "cid-sprint1-test-12345"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(
            "/api/v1/system/info",
            headers={"X-Correlation-ID": custom_cid},
        )
        assert resp.status_code == 200
        assert resp.headers["X-Correlation-ID"] == custom_cid
        assert resp.json()["correlation_id"] == custom_cid


@pytest.mark.asyncio
async def test_v1_health_endpoint_with_mocked_db():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        mock_conn = MagicMock(
            fetchrow=AsyncMock(return_value={"setores": 9381}),
            fetchval=AsyncMock(return_value=True),
        )
        with patch("app.interfaces.http.v1_router.get_connection") as get_conn:
            get_conn.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
            get_conn.return_value.__aexit__ = AsyncMock(return_value=None)
            resp = await client.get("/api/v1/system/health")
            assert resp.status_code == 200
            body = resp.json()
            assert body["status"] == "healthy"
            assert body["atlas_meta_ready"] is True
            assert body["setores_carregados"] == 9381


@pytest.mark.asyncio
async def test_v1_contracts_endpoints():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        ds_resp = await client.get("/api/v1/datasets")
        assert ds_resp.status_code == 200
        ds_ids = {d["id"] for d in ds_resp.json()["datasets"]}
        assert {
            "ibge_censo_2022_territorio",
            "inep_censo_escolar",
            "datasus_cnes",
            "osm_malha_viaria",
        }.issubset(ds_ids)

        ind_resp = await client.get("/api/v1/indicators")
        assert ind_resp.status_code == 200
        assert ind_resp.json()["count"] >= 8

        tools_resp = await client.get("/api/v1/ai/tools")
        assert tools_resp.status_code == 200
        assert tools_resp.json()["count"] == 14
        assert all(t["read_only"] is True for t in tools_resp.json()["tools"])
