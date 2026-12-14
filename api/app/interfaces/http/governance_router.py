"""
api/app/interfaces/http/governance_router.py
============================================
Endpoints `/api/v1/ingestion/*` e `/api/v1/lineage/*` (EP-04 / EP-14 / MVP-005 / MVP-006).

Permite rastrear execuções, ativos do Lakehouse (Bronze/Silver/Gold/Quarantine) e
relatórios de qualidade ponta a ponta.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import ORJSONResponse
from loguru import logger

from app.infrastructure.observability import get_correlation_id
from database import get_connection

router = APIRouter()


@router.get(
    "/ingestion/runs",
    tags=["ingestion"],
    summary="Listar execuções de ingestão",
    response_class=ORJSONResponse,
)
async def list_ingestion_runs(
    dataset_id: str | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    clauses = ["1=1"]
    params: list[Any] = []
    if dataset_id:
        params.append(dataset_id)
        clauses.append(f"dataset_id = ${len(params)}")
    if status:
        params.append(status.upper())
        clauses.append(f"status = ${len(params)}")
    params.append(limit)

    sql = f"""
        SELECT run_id::text, dataset_id, version_id::text, run_type, status,
               correlation_id, started_at, finished_at, records_received,
               records_valid, records_rejected, sha256, source_version,
               code_version, error_message
        FROM atlas_meta.ingestion_runs
        WHERE {' AND '.join(clauses)}
        ORDER BY started_at DESC
        LIMIT ${len(params)}
    """
    runs: list[dict[str, Any]] = []
    try:
        async with get_connection() as conn:
            rows = await conn.fetch(sql, *params)
            runs = [dict(r) for r in rows]
    except Exception as exc:
        logger.debug(f"Tabela atlas_meta.ingestion_runs indisponível: {exc}")

    return {
        "count": len(runs),
        "runs": runs,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/ingestion/runs/{run_id}",
    tags=["ingestion"],
    summary="Detalhe de uma execução com ativos e relatórios de qualidade",
    response_class=ORJSONResponse,
)
async def get_ingestion_run(run_id: str) -> dict[str, Any]:
    try:
        async with get_connection() as conn:
            run_row = await conn.fetchrow(
                """
                SELECT run_id::text, dataset_id, version_id::text, run_type, status,
                       correlation_id, started_at, finished_at, records_received,
                       records_valid, records_rejected, sha256, source_version,
                       code_version, parameters, error_message
                FROM atlas_meta.ingestion_runs
                WHERE run_id::text = $1
                """,
                run_id,
            )
            if not run_row:
                raise HTTPException(status_code=404, detail=f"Execução '{run_id}' não encontrada")

            assets = await conn.fetch(
                """
                SELECT asset_id::text, layer, object_uri, file_format, sha256,
                       size_bytes, row_count, schema_version, crs, metadata, created_at
                FROM atlas_meta.data_assets
                WHERE run_id::text = $1
                ORDER BY created_at ASC
                """,
                run_id,
            )
            quality = await conn.fetch(
                """
                SELECT report_id::text, layer, passed, total_records, valid_records,
                       rejected_records, duplicate_rate, completeness_rate,
                       referential_consistency, geometric_validity_rate, quarantine_uri,
                       checks, created_at
                FROM atlas_meta.quality_reports
                WHERE run_id::text = $1
                ORDER BY created_at ASC
                """,
                run_id,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Erro ao consultar execução: {exc}")

    return {
        "run": dict(run_row),
        "assets": [dict(a) for a in assets],
        "quality_reports": [dict(q) for q in quality],
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/lineage/datasets/{dataset_id}",
    tags=["lineage"],
    summary="Linhagem completa de um dataset (Fonte -> Versões -> Execuções -> Ativos -> Qualidade)",
    response_class=ORJSONResponse,
)
async def get_dataset_lineage(dataset_id: str) -> dict[str, Any]:
    try:
        async with get_connection() as conn:
            ds_row = await conn.fetchrow(
                """
                SELECT d.*, s.name AS source_name, s.institution, s.license, s.access_url
                FROM atlas_meta.datasets d
                JOIN atlas_meta.sources s ON s.source_id = d.source_id
                WHERE d.dataset_id = $1
                """,
                dataset_id,
            )
            if not ds_row:
                raise HTTPException(status_code=404, detail=f"Dataset '{dataset_id}' não registrado em atlas_meta")

            versions = await conn.fetch(
                """
                SELECT version_id::text, source_version, reference_period, published_at,
                       extracted_at, schema_version, checksum_sha256
                FROM atlas_meta.dataset_versions
                WHERE dataset_id = $1
                ORDER BY extracted_at DESC
                LIMIT 20
                """,
                dataset_id,
            )
            runs = await conn.fetch(
                """
                SELECT run_id::text, run_type, status, started_at, finished_at,
                       records_received, records_valid, records_rejected, sha256, code_version
                FROM atlas_meta.ingestion_runs
                WHERE dataset_id = $1
                ORDER BY started_at DESC
                LIMIT 20
                """,
                dataset_id,
            )
            assets = await conn.fetch(
                """
                SELECT asset_id::text, run_id::text, layer, object_uri, file_format,
                       sha256, size_bytes, row_count, schema_version, created_at
                FROM atlas_meta.data_assets
                WHERE dataset_id = $1
                ORDER BY created_at DESC
                LIMIT 50
                """,
                dataset_id,
            )
            quality = await conn.fetch(
                """
                SELECT report_id::text, run_id::text, layer, passed, total_records,
                       valid_records, rejected_records, quarantine_uri, created_at
                FROM atlas_meta.quality_reports
                WHERE dataset_id = $1
                ORDER BY created_at DESC
                LIMIT 20
                """,
                dataset_id,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Erro ao consultar linhagem: {exc}")

    return {
        "dataset": dict(ds_row),
        "versions": [dict(v) for v in versions],
        "runs": [dict(r) for r in runs],
        "assets": [dict(a) for a in assets],
        "quality_reports": [dict(q) for q in quality],
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/lineage/assets/{asset_id}",
    tags=["lineage"],
    summary="Linhagem de um ativo específico (Bronze/Silver/Gold/Quarantine)",
    response_class=ORJSONResponse,
)
async def get_asset_lineage(asset_id: str) -> dict[str, Any]:
    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                """
                SELECT a.asset_id::text, a.run_id::text, a.dataset_id, a.layer,
                       a.object_uri, a.file_format, a.sha256, a.size_bytes,
                       a.row_count, a.schema_version, a.crs, a.metadata, a.created_at,
                       r.run_type, r.status AS run_status, r.source_version, r.code_version
                FROM atlas_meta.data_assets a
                JOIN atlas_meta.ingestion_runs r ON r.run_id = a.run_id
                WHERE a.asset_id::text = $1
                """,
                asset_id,
            )
            if not row:
                raise HTTPException(status_code=404, detail=f"Ativo '{asset_id}' não encontrado")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Erro ao consultar ativo: {exc}")

    return {
        "asset": dict(row),
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/lineage/runs/{run_id}",
    tags=["lineage"],
    summary="Linhagem completa de uma execução",
    response_class=ORJSONResponse,
)
async def get_run_lineage(run_id: str) -> dict[str, Any]:
    return await get_ingestion_run(run_id)
