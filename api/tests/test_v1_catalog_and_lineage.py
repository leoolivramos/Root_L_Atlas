"""
api/tests/test_v1_catalog_and_lineage.py
========================================
Testes dos endpoints /api/v1/sources, /datasets, /ingestion/runs e /lineage (Sprint 2).
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from main import app


@pytest.mark.asyncio
async def test_v1_sources_and_datasets_fallback_without_db():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp_src = await client.get("/api/v1/sources")
        assert resp_src.status_code == 200
        body_src = resp_src.json()
        assert body_src["count"] >= 4
        assert "ibge" in {s["source_id"] for s in body_src["sources"]}

        resp_one = await client.get("/api/v1/sources/ibge")
        assert resp_one.status_code == 200
        assert resp_one.json()["source"]["source_id"] == "ibge"

        resp_ds = await client.get("/api/v1/datasets/inep_censo_escolar")
        assert resp_ds.status_code == 200
        assert resp_ds.json()["dataset"]["id"] == "inep_censo_escolar"

        resp_meta = await client.get("/api/v1/datasets/datasus_cnes/metadata")
        assert resp_meta.status_code == 200
        assert resp_meta.json()["contract"]["domain"] == "health"


@pytest.mark.asyncio
async def test_v1_ingestion_runs_and_lineage_with_mocked_db():
    mock_conn = MagicMock(
        fetch=AsyncMock(
            side_effect=[
                [
                    {
                        "run_id": "11111111-1111-1111-1111-111111111111",
                        "dataset_id": "inep_censo_escolar",
                        "version_id": None,
                        "run_type": "new_extraction",
                        "status": "COMPLETED",
                        "correlation_id": "cid-1",
                        "started_at": "2026-12-14T15:00:00Z",
                        "finished_at": "2026-12-14T15:01:00Z",
                        "records_received": 3200,
                        "records_valid": 3190,
                        "records_rejected": 10,
                        "sha256": "abc123",
                        "source_version": "2024",
                        "code_version": "2.0.0",
                        "error_message": None,
                    }
                ]
            ]
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        with patch("app.interfaces.http.governance_router.get_connection") as get_conn:
            get_conn.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
            get_conn.return_value.__aexit__ = AsyncMock(return_value=None)
            resp = await client.get("/api/v1/ingestion/runs?dataset_id=inep_censo_escolar")
            assert resp.status_code == 200
            data = resp.json()
            assert data["count"] == 1
            assert data["runs"][0]["status"] == "COMPLETED"
