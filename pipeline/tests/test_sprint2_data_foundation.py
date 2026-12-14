"""
pipeline/tests/test_sprint2_data_foundation.py
==============================================
Testes da Sprint 2 — Data Foundation:
- LakehouseStorage (particionamento Bronze/Silver/Gold/Quarantine + upload S3 mock + SHA-256)
- QualityGate (regras estruturais, duplicidade, consistência referencial, quarentena e modo estrito)
- IngestionRunTracker (máquina de estados, classificação de run_type por checksum, versões e ativos)
- CatalogSync (leitura e normalização dos contratos YAML em `contracts/datasets/`)
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from governance.catalog_sync import build_catalog_records
from governance.run_tracker import (
    IngestionRunTracker,
    RunState,
    RunType,
    classify_run_type,
)
from lakehouse.storage import LakehouseStorage
from validation.quality_gate import QualityGate, QualityGateError


def test_lakehouse_object_keys_and_publish_all_layers(tmp_path: Path) -> None:
    fake_s3 = MagicMock()
    storage = LakehouseStorage(
        base_path=tmp_path,
        bucket_bronze="atlas-bronze",
        bucket_silver="atlas-silver",
        bucket_gold="atlas-gold",
        s3_client=fake_s3,
    )

    k_bronze = storage.build_object_key(
        "bronze", source="ibge", dataset="ibge_censo_2022_territorio", version="2022", filename="setores.zip"
    )
    k_silver = storage.build_object_key(
        "silver", source="ibge", dataset="ibge_censo_2022_territorio", state="51", year=2022, filename="setores.parquet"
    )
    k_gold = storage.build_object_key(
        "gold", domain="education", dataset="inep_censo_escolar", entity="escolas", state="51", year=2024, filename="escolas.parquet"
    )
    k_quar = storage.build_object_key(
        "quarantine", dataset="inep_censo_escolar", run_id="run-123", filename="rejected.parquet"
    )

    assert k_bronze == "bronze/ibge/ibge_censo_2022_territorio/2022/setores.zip"
    assert k_silver == "silver/ibge/ibge_censo_2022_territorio/state=51/year=2022/setores.parquet"
    assert k_gold == "gold/education/escolas/state=51/year=2024/escolas.parquet"
    assert k_quar == "quarantine/inep_censo_escolar/run-123/rejected.parquet"

    sample = tmp_path / "sample.parquet"
    sample.write_bytes(b"PAR1-test-payload")

    asset_silver = storage.publish_file(
        sample,
        layer="silver",
        object_key=k_silver,
        dataset_id="ibge_censo_2022_territorio",
        run_id="run-1",
        row_count=10,
    )
    asset_gold = storage.publish_file(
        sample,
        layer="gold",
        object_key=k_gold,
        dataset_id="inep_censo_escolar",
        run_id="run-1",
        row_count=10,
    )

    assert asset_silver.object_uri == f"s3://atlas-silver/{k_silver}"
    assert asset_gold.object_uri == f"s3://atlas-gold/{k_gold}"
    assert len(asset_silver.sha256) == 64
    assert fake_s3.upload_file.call_count == 2


def test_quality_gate_quarantines_invalid_and_emits_report(tmp_path: Path) -> None:
    storage = LakehouseStorage(base_path=tmp_path, s3_client=None)
    gate = QualityGate(storage=storage, min_valid_rate=0.5)

    records = [
        {"co_entidade": 1, "co_municipio": "5103403", "no_entidade": "Escola A"},
        {"co_entidade": 2, "co_municipio": "5108402", "no_entidade": "Escola B"},
        {"co_entidade": 2, "co_municipio": "5108402", "no_entidade": "Escola B Duplicada"},
        {"co_entidade": 3, "co_municipio": "9999999", "no_entidade": "Municipio Invalido"},
    ]

    valid, report = gate.evaluate_records(
        records,
        dataset_id="inep_censo_escolar",
        run_id="run-q-1",
        layer="silver",
        pk_field="co_entidade",
        required_fields=["co_entidade", "no_entidade"],
        municipality_field="co_municipio",
        valid_municipality_codes={"5103403", "5108402"},
        strict=False,
    )

    assert report.passed is True
    assert report.total_records == 4
    assert report.valid_records == 2
    assert report.rejected_records == 2
    assert len(valid) == 2
    assert report.quarantine_uri is not None
    quarantine_file = Path(report.quarantine_uri.replace("file://", ""))
    assert quarantine_file.exists()
    quarantine_payload = json.loads(quarantine_file.read_text(encoding="utf-8"))
    assert quarantine_payload["rejected_count"] == 2

    with pytest.raises(QualityGateError):
        gate.evaluate_records(
            records,
            dataset_id="inep_censo_escolar",
            run_id="run-q-2",
            pk_field="co_entidade",
            strict=True,
        )


def test_run_tracker_state_machine_and_checksum_classification() -> None:
    assert classify_run_type(None, "abc") == RunType.NEW_EXTRACTION
    assert classify_run_type("abc", "def") == RunType.NEW_SOURCE_VERSION
    assert classify_run_type("abc", "abc") == RunType.REPROCESS
    assert classify_run_type("abc", "def", is_incremental=True) == RunType.INCREMENTAL
    assert classify_run_type("abc", "abc", is_recovery=True) == RunType.RECOVERY

    tracker = IngestionRunTracker(database_url=None)
    run = tracker.start_run("ibge_censo_2022_territorio", source_version="2022")
    assert run.status == RunState.RUNNING

    v_id = tracker.register_dataset_version(
        dataset_id="ibge_censo_2022_territorio",
        source_version="2022",
        reference_period="2022",
        checksum_sha256="hash_v1",
    )
    tracker.transition(run.run_id, RunState.VALIDATING, sha256="hash_v1", version_id=v_id)
    tracker.transition(run.run_id, RunState.TRANSFORMING)
    tracker.transition(run.run_id, RunState.COMPLETED, records_received=100, records_valid=99, records_rejected=1)

    assert tracker.get_last_completed_checksum("ibge_censo_2022_territorio") == "hash_v1"

    with pytest.raises(ValueError, match="Transição de estado inválida"):
        tracker.transition(run.run_id, RunState.RUNNING)


def test_catalog_sync_builds_sources_and_datasets_from_contracts() -> None:
    sources, datasets = build_catalog_records()
    source_ids = {s["source_id"] for s in sources}
    dataset_ids = {d["dataset_id"] for d in datasets}

    assert {"ibge", "inep", "datasus", "openstreetmap"}.issubset(source_ids)
    assert {
        "ibge_censo_2022_territorio",
        "inep_censo_escolar",
        "datasus_cnes",
        "osm_malha_viaria",
    }.issubset(dataset_ids)
