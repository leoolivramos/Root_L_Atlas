"""
pipeline/governance/run_tracker.py
==================================
Rastreamento do ciclo de vida de ingestão, versões temporais, ativos de dados e
relatórios de qualidade em `atlas_meta.*` (EP-04 / EP-05 / EP-14 / MVP-003 / MVP-005).

Estados oficiais de execução:
    PENDING -> RUNNING -> VALIDATING -> TRANSFORMING -> COMPLETED
    (com transições permitidas para FAILED e CANCELLED)

Diferencia explicitamente:
- `new_extraction`: primeira coleta registrada do dataset
- `new_source_version`: checksum diferente da última coleta bem-sucedida
- `reprocess`: mesmo checksum reprocessado intencionalmente
- `incremental`: coleta de nova fatia/partição
- `recovery`: retomada de execução anterior com falha
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

from lakehouse.storage import DataAssetRecord
from validation.quality_gate import QualityReport


class RunState(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    VALIDATING = "VALIDATING"
    TRANSFORMING = "TRANSFORMING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class RunType(str, Enum):
    NEW_EXTRACTION = "new_extraction"
    NEW_SOURCE_VERSION = "new_source_version"
    REPROCESS = "reprocess"
    INCREMENTAL = "incremental"
    RECOVERY = "recovery"


VALID_TRANSITIONS: dict[RunState, set[RunState]] = {
    RunState.PENDING: {RunState.RUNNING, RunState.CANCELLED, RunState.FAILED},
    RunState.RUNNING: {RunState.VALIDATING, RunState.TRANSFORMING, RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED},
    RunState.VALIDATING: {RunState.TRANSFORMING, RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED},
    RunState.TRANSFORMING: {RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED},
    RunState.COMPLETED: set(),
    RunState.FAILED: set(),
    RunState.CANCELLED: set(),
}


def classify_run_type(
    previous_checksum: str | None,
    current_checksum: str | None,
    *,
    is_incremental: bool = False,
    is_recovery: bool = False,
) -> RunType:
    """Classifica o tipo de execução sem confundir coleta repetida com nova versão da fonte."""
    if is_recovery:
        return RunType.RECOVERY
    if is_incremental:
        return RunType.INCREMENTAL
    if previous_checksum is None:
        return RunType.NEW_EXTRACTION
    if current_checksum and current_checksum != previous_checksum:
        return RunType.NEW_SOURCE_VERSION
    return RunType.REPROCESS


@dataclass
class RunRecord:
    run_id: str
    dataset_id: str
    run_type: RunType = RunType.NEW_EXTRACTION
    status: RunState = RunState.PENDING
    version_id: str | None = None
    correlation_id: str | None = None
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: str | None = None
    records_received: int | None = None
    records_valid: int | None = None
    records_rejected: int | None = None
    sha256: str | None = None
    source_version: str | None = None
    code_version: str | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["run_type"] = self.run_type.value
        d["status"] = self.status.value
        return d


class IngestionRunTracker:
    """
    Controla estado de execuções e persiste proveniência em `atlas_meta.*`.
    Opera também em modo em memória (`database_url=None`) para testes unitários.
    """

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url
        self._engine = None
        self.runs: dict[str, RunRecord] = {}
        self.versions: list[dict[str, Any]] = []
        self.assets: list[DataAssetRecord] = []
        self.quality_reports: list[QualityReport] = []

        if database_url:
            from sqlalchemy import create_engine

            sync_url = database_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://")
            self._engine = create_engine(sync_url, pool_pre_ping=True)

    def get_last_completed_checksum(self, dataset_id: str) -> str | None:
        """Retorna o SHA-256 da última execução concluída para detecção de alterações na fonte."""
        if self._engine is not None:
            from sqlalchemy import text

            with self._engine.connect() as conn:
                return conn.execute(
                    text(
                        """
                        SELECT sha256 FROM atlas_meta.ingestion_runs
                        WHERE dataset_id = :dataset_id
                          AND status = 'COMPLETED'
                          AND sha256 IS NOT NULL
                        ORDER BY finished_at DESC NULLS LAST, started_at DESC
                        LIMIT 1
                        """
                    ),
                    {"dataset_id": dataset_id},
                ).scalar()

        for run in reversed(list(self.runs.values())):
            if run.dataset_id == dataset_id and run.status == RunState.COMPLETED and run.sha256:
                return run.sha256
        return None

    def start_run(
        self,
        dataset_id: str,
        *,
        run_type: RunType = RunType.NEW_EXTRACTION,
        correlation_id: str | None = None,
        source_version: str | None = None,
        code_version: str | None = None,
        parameters: dict[str, Any] | None = None,
    ) -> RunRecord:
        run = RunRecord(
            run_id=str(uuid.uuid4()),
            dataset_id=dataset_id,
            run_type=run_type,
            status=RunState.PENDING,
            correlation_id=correlation_id or str(uuid.uuid4()),
            source_version=source_version,
            code_version=code_version,
            parameters=parameters or {},
        )
        self.runs[run.run_id] = run
        self._persist_run_insert(run)
        self.transition(run.run_id, RunState.RUNNING)
        return run

    def transition(
        self,
        run_id: str,
        new_state: RunState,
        *,
        sha256: str | None = None,
        run_type: RunType | None = None,
        records_received: int | None = None,
        records_valid: int | None = None,
        records_rejected: int | None = None,
        version_id: str | None = None,
        error_message: str | None = None,
    ) -> RunRecord:
        run = self.runs[run_id]
        if new_state not in VALID_TRANSITIONS[run.status]:
            raise ValueError(
                f"Transição de estado inválida para run {run_id}: "
                f"{run.status.value} -> {new_state.value}"
            )
        run.status = new_state
        if sha256 is not None:
            run.sha256 = sha256
        if run_type is not None:
            run.run_type = run_type
        if records_received is not None:
            run.records_received = records_received
        if records_valid is not None:
            run.records_valid = records_valid
        if records_rejected is not None:
            run.records_rejected = records_rejected
        if version_id is not None:
            run.version_id = version_id
        if error_message is not None:
            run.error_message = error_message
        if new_state in (RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED):
            run.finished_at = datetime.now(timezone.utc).isoformat()

        self._persist_run_update(run)
        return run

    def register_dataset_version(
        self,
        *,
        dataset_id: str,
        source_version: str,
        reference_period: str,
        published_at: datetime | None = None,
        schema_version: str = "1.0",
        checksum_sha256: str | None = None,
        notes: str | None = None,
    ) -> str:
        """
        Registra versão do dataset distinguindo período de referência, publicação e extração.
        Idempotente pela chave natural (dataset_id, source_version, reference_period).
        """
        version_id = str(uuid.uuid4())
        extracted_at = datetime.now(timezone.utc)

        if self._engine is not None:
            from sqlalchemy import text

            with self._engine.begin() as conn:
                returned = conn.execute(
                    text(
                        """
                        INSERT INTO atlas_meta.dataset_versions (
                            version_id, dataset_id, source_version, reference_period,
                            published_at, extracted_at, schema_version, checksum_sha256, notes
                        ) VALUES (
                            CAST(:version_id AS uuid), :dataset_id, :source_version, :reference_period,
                            :published_at, :extracted_at, :schema_version, :checksum_sha256, :notes
                        )
                        ON CONFLICT (dataset_id, source_version, reference_period) DO UPDATE SET
                            extracted_at = EXCLUDED.extracted_at,
                            checksum_sha256 = COALESCE(EXCLUDED.checksum_sha256, atlas_meta.dataset_versions.checksum_sha256),
                            notes = COALESCE(EXCLUDED.notes, atlas_meta.dataset_versions.notes)
                        RETURNING version_id::text
                        """
                    ),
                    {
                        "version_id": version_id,
                        "dataset_id": dataset_id,
                        "source_version": source_version,
                        "reference_period": reference_period,
                        "published_at": published_at,
                        "extracted_at": extracted_at,
                        "schema_version": schema_version,
                        "checksum_sha256": checksum_sha256,
                        "notes": notes,
                    },
                ).scalar()
                if returned:
                    version_id = str(returned)

        record = {
            "version_id": version_id,
            "dataset_id": dataset_id,
            "source_version": source_version,
            "reference_period": reference_period,
            "published_at": published_at.isoformat() if published_at else None,
            "extracted_at": extracted_at.isoformat(),
            "schema_version": schema_version,
            "checksum_sha256": checksum_sha256,
            "notes": notes,
        }
        self.versions.append(record)
        return version_id

    def record_asset(self, asset: DataAssetRecord) -> None:
        self.assets.append(asset)
        if self._engine is None:
            return
        from sqlalchemy import text

        with self._engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO atlas_meta.data_assets (
                        asset_id, run_id, dataset_id, layer, object_uri, file_format,
                        sha256, size_bytes, row_count, schema_version, crs, metadata
                    ) VALUES (
                        CAST(:asset_id AS uuid), CAST(:run_id AS uuid), :dataset_id, :layer,
                        :object_uri, :file_format, :sha256, :size_bytes, :row_count,
                        :schema_version, :crs, CAST(:metadata AS jsonb)
                    )
                    """
                ),
                {
                    "asset_id": asset.asset_id,
                    "run_id": asset.run_id,
                    "dataset_id": asset.dataset_id,
                    "layer": asset.layer,
                    "object_uri": asset.object_uri,
                    "file_format": asset.file_format,
                    "sha256": asset.sha256,
                    "size_bytes": asset.size_bytes,
                    "row_count": asset.row_count,
                    "schema_version": asset.schema_version,
                    "crs": asset.crs,
                    "metadata": json.dumps(asset.metadata, ensure_ascii=False, default=str),
                },
            )

    def record_quality_report(self, report: QualityReport) -> None:
        self.quality_reports.append(report)
        if self._engine is None:
            return
        from sqlalchemy import text

        with self._engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO atlas_meta.quality_reports (
                        report_id, run_id, dataset_id, layer, passed, total_records,
                        valid_records, rejected_records, duplicate_rate, completeness_rate,
                        referential_consistency, geometric_validity_rate, quarantine_uri, checks
                    ) VALUES (
                        CAST(:report_id AS uuid), CAST(:run_id AS uuid), :dataset_id, :layer,
                        :passed, :total_records, :valid_records, :rejected_records,
                        :duplicate_rate, :completeness_rate, :referential_consistency,
                        :geometric_validity_rate, :quarantine_uri, CAST(:checks AS jsonb)
                    )
                    """
                ),
                {
                    "report_id": report.report_id,
                    "run_id": report.run_id,
                    "dataset_id": report.dataset_id,
                    "layer": report.layer,
                    "passed": report.passed,
                    "total_records": report.total_records,
                    "valid_records": report.valid_records,
                    "rejected_records": report.rejected_records,
                    "duplicate_rate": report.duplicate_rate,
                    "completeness_rate": report.completeness_rate,
                    "referential_consistency": report.referential_consistency,
                    "geometric_validity_rate": report.geometric_validity_rate,
                    "quarantine_uri": report.quarantine_uri,
                    "checks": json.dumps(report.checks, ensure_ascii=False, default=str),
                },
            )

    def _persist_run_insert(self, run: RunRecord) -> None:
        if self._engine is None:
            return
        from sqlalchemy import text

        with self._engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO atlas_meta.ingestion_runs (
                        run_id, dataset_id, run_type, status, correlation_id,
                        source_version, code_version, parameters
                    ) VALUES (
                        CAST(:run_id AS uuid), :dataset_id, :run_type, :status, :correlation_id,
                        :source_version, :code_version, CAST(:parameters AS jsonb)
                    )
                    """
                ),
                {
                    "run_id": run.run_id,
                    "dataset_id": run.dataset_id,
                    "run_type": run.run_type.value,
                    "status": run.status.value,
                    "correlation_id": run.correlation_id,
                    "source_version": run.source_version,
                    "code_version": run.code_version,
                    "parameters": json.dumps(run.parameters, ensure_ascii=False, default=str),
                },
            )

    def _persist_run_update(self, run: RunRecord) -> None:
        if self._engine is None:
            return
        from sqlalchemy import text

        with self._engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE atlas_meta.ingestion_runs SET
                        run_type = :run_type,
                        status = :status,
                        version_id = CAST(:version_id AS uuid),
                        finished_at = :finished_at,
                        records_received = :records_received,
                        records_valid = :records_valid,
                        records_rejected = :records_rejected,
                        sha256 = :sha256,
                        error_message = :error_message
                    WHERE run_id = CAST(:run_id AS uuid)
                    """
                ),
                {
                    "run_id": run.run_id,
                    "run_type": run.run_type.value,
                    "status": run.status.value,
                    "version_id": run.version_id,
                    "finished_at": run.finished_at,
                    "records_received": run.records_received,
                    "records_valid": run.records_valid,
                    "records_rejected": run.records_rejected,
                    "sha256": run.sha256,
                    "error_message": run.error_message,
                },
            )
