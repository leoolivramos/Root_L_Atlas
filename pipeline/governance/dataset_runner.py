"""
pipeline/governance/dataset_runner.py
=====================================
Orquestrador orientado a datasets (EP-04 / EP-05 / EP-06):
conecta DataConnector -> LakehouseStorage (Bronze/Silver/Gold) -> QualityGate (Pandera + Quarentena)
-> IngestionRunTracker (`atlas_meta.*`) -> PostGIS Loader.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

import config as pipeline_config
from governance.run_tracker import IngestionRunTracker, RunState, classify_run_type
from lakehouse.storage import LakehouseStorage, compute_file_sha256
from validation.quality_gate import QualityGate


def validate_and_publish_parquet(
    parquet_path: Path,
    *,
    dataset_id: str,
    source: str,
    domain: str,
    entity: str,
    layer: str,
    run_id: str,
    storage: LakehouseStorage,
    tracker: IngestionRunTracker,
    quality_gate: QualityGate,
    pandera_schema: Any = None,
    pk_columns: list[str] | None = None,
    required_columns: list[str] | None = None,
    state: str | None = None,
    year: int | str | None = None,
    strict: bool = False,
) -> tuple[Path, int, int]:
    """
    Lê um Parquet/GeoParquet, executa o QualityGate (Pandera + integridade + geometria + quarentena),
    grava apenas registros válidos de volta, publica no bucket MinIO correspondente (`atlas-silver`
    ou `atlas-gold`) e registra ativo + relatório de qualidade no `tracker`.

    Returns:
        (parquet_path, valid_count, rejected_count)
    """
    import geopandas as gpd
    import pandas as pd

    try:
        df = gpd.read_parquet(parquet_path)
        crs = str(df.crs) if getattr(df, "crs", None) else "EPSG:4326"
    except Exception:
        df = pd.read_parquet(parquet_path)
        crs = None

    df_valid, q_report = quality_gate.evaluate_dataframe(
        df,
        dataset_id=dataset_id,
        run_id=run_id,
        layer=layer,  # type: ignore[arg-type]
        pandera_schema=pandera_schema,
        pk_columns=pk_columns,
        required_columns=required_columns,
        strict=strict,
    )
    tracker.record_quality_report(q_report)

    # Se houve registros enviados à quarentena, reescreve o arquivo apenas com válidos
    if q_report.rejected_records > 0:
        if hasattr(df_valid, "to_parquet"):
            df_valid.to_parquet(parquet_path, index=False)

    obj_key = storage.build_object_key(
        layer,  # type: ignore[arg-type]
        source=source,
        dataset=dataset_id,
        domain=domain,
        entity=entity,
        state=state or pipeline_config.TERRITORY_STATE_IBGE_CODE,
        year=year,
        filename=parquet_path.name,
    )
    asset = storage.publish_file(
        parquet_path,
        layer=layer,  # type: ignore[arg-type]
        object_key=obj_key,
        dataset_id=dataset_id,
        run_id=run_id,
        row_count=q_report.valid_records,
        crs=crs,
        metadata={
            "quality_report_id": q_report.report_id,
            "rejected_records": q_report.rejected_records,
            "quarantine_uri": q_report.quarantine_uri,
        },
    )
    tracker.record_asset(asset)
    return parquet_path, q_report.valid_records, q_report.rejected_records


def run_governed_dataset_pipeline(
    *,
    dataset_id: str,
    source: str,
    domain: str,
    entity: str,
    reference_period: str,
    source_version: str,
    ingest_fn: Callable[[], Path],
    silver_fn: Callable[[Path], Path],
    gold_fn: Callable[[Path], Path],
    load_fn: Callable[[Path], int],
    silver_schema: Any = None,
    gold_schema: Any = None,
    pk_columns: list[str] | None = None,
    storage: LakehouseStorage | None = None,
    tracker: IngestionRunTracker | None = None,
    quality_gate: QualityGate | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    """
    Executa um dataset ponta a ponta com rastreamento completo em `atlas_meta.*`,
    detecção de alteração por checksum SHA-256, publicação nas 3 camadas do MinIO
    e validação de qualidade com quarentena.
    """
    st = storage or LakehouseStorage.from_env()
    tr = tracker or IngestionRunTracker(database_url=pipeline_config.DATABASE_URL)
    qg = quality_gate or QualityGate(storage=st)
    target_state = state or pipeline_config.TERRITORY_STATE_IBGE_CODE

    prev_checksum = tr.get_last_completed_checksum(dataset_id)
    run = tr.start_run(
        dataset_id=dataset_id,
        source_version=source_version,
        code_version="2.0.0-alpha.2",
        parameters={"state": target_state, "reference_period": reference_period},
    )

    try:
        # 1. Bronze
        bronze_path = ingest_fn()
        bronze_sha = compute_file_sha256(bronze_path)
        run_type = classify_run_type(prev_checksum, bronze_sha)
        version_id = tr.register_dataset_version(
            dataset_id=dataset_id,
            source_version=source_version,
            reference_period=reference_period,
            checksum_sha256=bronze_sha,
        )
        bronze_key = st.build_object_key(
            "bronze",
            source=source,
            dataset=dataset_id,
            version=source_version,
            filename=bronze_path.name,
        )
        bronze_asset = st.publish_file(
            bronze_path,
            layer="bronze",
            object_key=bronze_key,
            dataset_id=dataset_id,
            run_id=run.run_id,
        )
        tr.record_asset(bronze_asset)

        # 2. Silver + QualityGate
        tr.transition(
            run.run_id,
            RunState.VALIDATING,
            sha256=bronze_sha,
            run_type=run_type,
            version_id=version_id,
        )
        silver_path = silver_fn(bronze_path)
        silver_path, s_valid, s_rejected = validate_and_publish_parquet(
            silver_path,
            dataset_id=dataset_id,
            source=source,
            domain=domain,
            entity=entity,
            layer="silver",
            run_id=run.run_id,
            storage=st,
            tracker=tr,
            quality_gate=qg,
            pandera_schema=silver_schema,
            pk_columns=pk_columns,
            state=target_state,
            year=reference_period,
        )

        # 3. Gold + QualityGate
        tr.transition(run.run_id, RunState.TRANSFORMING)
        gold_path = gold_fn(silver_path)
        gold_path, g_valid, g_rejected = validate_and_publish_parquet(
            gold_path,
            dataset_id=dataset_id,
            source=source,
            domain=domain,
            entity=entity,
            layer="gold",
            run_id=run.run_id,
            storage=st,
            tracker=tr,
            quality_gate=qg,
            pandera_schema=gold_schema,
            pk_columns=pk_columns,
            state=target_state,
            year=reference_period,
        )

        # 4. Carga PostGIS
        loaded_count = load_fn(gold_path)

        tr.transition(
            run.run_id,
            RunState.COMPLETED,
            records_received=s_valid + s_rejected,
            records_valid=g_valid,
            records_rejected=s_rejected + g_rejected,
        )

        logger.success(
            f"[DatasetRunner:{dataset_id}] Concluído | run_id={run.run_id} "
            f"| type={run_type.value} | loaded={loaded_count:,}"
        )
        return {
            "run_id": run.run_id,
            "dataset_id": dataset_id,
            "run_type": run_type.value,
            "status": RunState.COMPLETED.value,
            "sha256": bronze_sha,
            "version_id": version_id,
            "silver_valid": s_valid,
            "gold_valid": g_valid,
            "rejected": s_rejected + g_rejected,
            "loaded": loaded_count,
        }
    except Exception as exc:
        tr.transition(run.run_id, RunState.FAILED, error_message=str(exc))
        logger.error(f"[DatasetRunner:{dataset_id}] Falhou (run_id={run.run_id}): {exc}")
        raise
