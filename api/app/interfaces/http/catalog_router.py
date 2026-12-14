"""
api/app/interfaces/http/catalog_router.py
=========================================
Endpoints `/api/v1/sources` e `/api/v1/datasets` (EP-02 / MVP-001 / MVP-002).

Lê prioritariamente de `atlas_meta.sources`, `atlas_meta.datasets` e
`atlas_meta.dataset_versions`, com fallback transparente para os contratos YAML
em `contracts/datasets/` caso o banco ainda não tenha sido sincronizado.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import ORJSONResponse
from loguru import logger

from app.infrastructure.contracts_loader import (
    load_dataset_contracts,
    resolve_contracts_dir,
)
from app.infrastructure.observability import get_correlation_id
from config import settings
from database import get_connection

router = APIRouter()


def _fallback_sources_from_contracts() -> list[dict[str, Any]]:
    datasets = load_dataset_contracts(resolve_contracts_dir(settings.contracts_dir))
    by_source: dict[str, dict[str, Any]] = {}
    for ds in datasets:
        sid = ds["source_id"]
        if sid not in by_source:
            by_source[sid] = {
                "source_id": sid,
                "name": ds.get("institution") or sid,
                "institution": ds.get("institution") or sid,
                "license": ds.get("license"),
                "operational_status": ds.get("operational_status", "active"),
                "geographic_coverage": "BR",
                "_origin": "contracts_yaml_fallback",
            }
    return list(by_source.values())


@router.get(
    "/sources",
    tags=["sources"],
    summary="Listar fontes de dados cadastradas",
    response_class=ORJSONResponse,
)
async def list_sources(
    status: str | None = Query(None, description="Filtrar por operational_status"),
) -> dict[str, Any]:
    rows_list: list[dict[str, Any]] = []
    origin = "atlas_meta"
    try:
        async with get_connection() as conn:
            if status:
                rows = await conn.fetch(
                    "SELECT * FROM atlas_meta.sources WHERE operational_status = $1 ORDER BY source_id",
                    status,
                )
            else:
                rows = await conn.fetch("SELECT * FROM atlas_meta.sources ORDER BY source_id")
            rows_list = [dict(r) for r in rows]
    except Exception as exc:
        logger.debug(f"Fallback para contratos YAML em /sources: {exc}")

    if not rows_list:
        origin = "contracts_yaml"
        rows_list = _fallback_sources_from_contracts()
        if status:
            rows_list = [s for s in rows_list if s.get("operational_status") == status]

    return {
        "count": len(rows_list),
        "origin": origin,
        "sources": rows_list,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/sources/{source_id}",
    tags=["sources"],
    summary="Detalhe de uma fonte de dados",
    response_class=ORJSONResponse,
)
async def get_source(source_id: str) -> dict[str, Any]:
    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM atlas_meta.sources WHERE source_id = $1",
                source_id,
            )
            if row:
                datasets = await conn.fetch(
                    "SELECT dataset_id, name, domain, schema_version, operational_status "
                    "FROM atlas_meta.datasets WHERE source_id = $1 ORDER BY dataset_id",
                    source_id,
                )
                return {
                    "source": dict(row),
                    "datasets": [dict(d) for d in datasets],
                    "correlation_id": get_correlation_id(),
                }
    except Exception as exc:
        logger.debug(f"Fallback para contratos YAML em /sources/{source_id}: {exc}")

    for src in _fallback_sources_from_contracts():
        if src["source_id"] == source_id:
            contracts = [
                d
                for d in load_dataset_contracts(resolve_contracts_dir(settings.contracts_dir))
                if d.get("source_id") == source_id
            ]
            return {
                "source": src,
                "datasets": contracts,
                "correlation_id": get_correlation_id(),
            }

    raise HTTPException(status_code=404, detail=f"Fonte '{source_id}' não encontrada")


@router.get(
    "/datasets",
    tags=["datasets"],
    summary="Listar catálogo de datasets",
    response_class=ORJSONResponse,
)
async def list_datasets(
    domain: str | None = Query(None, description="Filtrar por domínio"),
    source_id: str | None = Query(None, description="Filtrar por fonte"),
) -> dict[str, Any]:
    rows_list: list[dict[str, Any]] = []
    origin = "atlas_meta"
    try:
        clauses = ["1=1"]
        params: list[Any] = []
        if domain:
            params.append(domain)
            clauses.append(f"domain = ${len(params)}")
        if source_id:
            params.append(source_id)
            clauses.append(f"source_id = ${len(params)}")
        sql = f"SELECT * FROM atlas_meta.datasets WHERE {' AND '.join(clauses)} ORDER BY dataset_id"
        async with get_connection() as conn:
            rows = await conn.fetch(sql, *params)
            rows_list = [dict(r) for r in rows]
    except Exception as exc:
        logger.debug(f"Fallback para contratos YAML em /datasets: {exc}")

    if not rows_list:
        origin = "contracts_yaml"
        contracts = load_dataset_contracts(resolve_contracts_dir(settings.contracts_dir))
        if domain:
            contracts = [d for d in contracts if d.get("domain") == domain]
        if source_id:
            contracts = [d for d in contracts if d.get("source_id") == source_id]
        rows_list = contracts

    return {
        "count": len(rows_list),
        "origin": origin,
        "datasets": rows_list,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/datasets/{dataset_id}",
    tags=["datasets"],
    summary="Detalhe de um dataset",
    response_class=ORJSONResponse,
)
async def get_dataset(dataset_id: str) -> dict[str, Any]:
    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM atlas_meta.datasets WHERE dataset_id = $1",
                dataset_id,
            )
            if row:
                return {
                    "dataset": dict(row),
                    "correlation_id": get_correlation_id(),
                }
    except Exception as exc:
        logger.debug(f"Fallback para contratos YAML em /datasets/{dataset_id}: {exc}")

    for ds in load_dataset_contracts(resolve_contracts_dir(settings.contracts_dir)):
        if ds.get("id") == dataset_id:
            return {
                "dataset": ds,
                "correlation_id": get_correlation_id(),
            }

    raise HTTPException(status_code=404, detail=f"Dataset '{dataset_id}' não encontrado")


@router.get(
    "/datasets/{dataset_id}/versions",
    tags=["datasets"],
    summary="Histórico de versões de um dataset",
    response_class=ORJSONResponse,
)
async def get_dataset_versions(dataset_id: str) -> dict[str, Any]:
    versions: list[dict[str, Any]] = []
    try:
        async with get_connection() as conn:
            rows = await conn.fetch(
                """
                SELECT version_id::text, dataset_id, source_version, reference_period,
                       published_at, extracted_at, schema_version, checksum_sha256, notes
                FROM atlas_meta.dataset_versions
                WHERE dataset_id = $1
                ORDER BY extracted_at DESC
                """,
                dataset_id,
            )
            versions = [dict(r) for r in rows]
    except Exception as exc:
        logger.debug(f"Sem versões registradas em banco para {dataset_id}: {exc}")

    return {
        "dataset_id": dataset_id,
        "count": len(versions),
        "versions": versions,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/datasets/{dataset_id}/metadata",
    tags=["datasets"],
    summary="Metadados, contrato e último relatório de qualidade do dataset",
    response_class=ORJSONResponse,
)
async def get_dataset_metadata(dataset_id: str) -> dict[str, Any]:
    contract = next(
        (
            d
            for d in load_dataset_contracts(resolve_contracts_dir(settings.contracts_dir))
            if d.get("id") == dataset_id
        ),
        None,
    )
    latest_quality = None
    db_dataset = None

    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM atlas_meta.datasets WHERE dataset_id = $1",
                dataset_id,
            )
            if row:
                db_dataset = dict(row)
            q_row = await conn.fetchrow(
                """
                SELECT report_id::text, run_id::text, layer, passed, total_records,
                       valid_records, rejected_records, duplicate_rate, completeness_rate,
                       referential_consistency, geometric_validity_rate, quarantine_uri,
                       checks, created_at
                FROM atlas_meta.quality_reports
                WHERE dataset_id = $1
                ORDER BY created_at DESC
                LIMIT 1
                """,
                dataset_id,
            )
            if q_row:
                latest_quality = dict(q_row)
    except Exception as exc:
        logger.debug(f"Erro ao consultar metadados/qualidade de {dataset_id}: {exc}")

    if contract is None and db_dataset is None:
        raise HTTPException(status_code=404, detail=f"Metadados de '{dataset_id}' não encontrados")

    return {
        "dataset_id": dataset_id,
        "database_record": db_dataset,
        "contract": contract,
        "latest_quality_report": latest_quality,
        "correlation_id": get_correlation_id(),
    }
