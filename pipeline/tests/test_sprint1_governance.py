"""
pipeline/tests/test_sprint1_governance.py
Testes de governança, segurança e contratos da Sprint 1 (ADR-006).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from connectors.base_connector import BaseConnector
from connectors.mapbiomas_connector import MapBiomasConnector
from connectors.sinesp_connector import SINESPConnector
from loaders.postgis_loader import validate_sql_identifier

def _resolve_contracts_dir() -> Path:
    resolved = Path(__file__).resolve()
    for candidate in (resolved.parents[1] / "contracts", resolved.parents[2] / "contracts"):
        if candidate.exists():
            return candidate
    return resolved.parents[2] / "contracts"


CONTRACTS_DIR = _resolve_contracts_dir()


class _DummyConnector(BaseConnector):
    def get_download_url(self, **kwargs) -> str:
        return "https://example.org/file.csv"

    def get_local_filename(self, url: str, **kwargs) -> str:
        return "file.csv"

    def validate_raw_file(self, local_path: Path) -> bool:
        return True


def test_synthetic_connectors_blocked_by_default(tmp_path: Path) -> None:
    sinesp = SINESPConnector(bronze_base_path=str(tmp_path), allow_synthetic=False)
    with pytest.raises(RuntimeError, match="ADR-006"):
        sinesp.ingest()

    mapbiomas = MapBiomasConnector(bronze_base_path=str(tmp_path), allow_synthetic=False)
    with pytest.raises(RuntimeError, match="ADR-006"):
        mapbiomas.ingest()


def test_base_connector_verifies_ssl_by_default(tmp_path: Path) -> None:
    connector = _DummyConnector(source_id="test_source", bronze_base_path=str(tmp_path))
    assert connector.verify_ssl is True

    opt_out = _DummyConnector(
        source_id="test_source_legacy",
        bronze_base_path=str(tmp_path),
        verify_ssl=False,
    )
    assert opt_out.verify_ssl is False


def test_validate_sql_identifier_accepts_valid_and_rejects_injection() -> None:
    assert validate_sql_identifier("atlas") == "atlas"
    assert validate_sql_identifier("setores_censitarios") == "setores_censitarios"

    for bad in ("atlas; DROP TABLE x;--", "table name", "123invalid", "", "a.b"):
        with pytest.raises(ValueError):
            validate_sql_identifier(bad)


def test_contracts_directory_yaml_and_schemas_valid() -> None:
    schemas_dir = CONTRACTS_DIR / "schemas"
    for schema_file in schemas_dir.glob("*.json"):
        parsed = json.loads(schema_file.read_text(encoding="utf-8"))
        assert "$schema" in parsed

    dataset_files = sorted((CONTRACTS_DIR / "datasets").glob("*.yaml"))
    assert len(dataset_files) >= 4
    for ds_file in dataset_files:
        doc = yaml.safe_load(ds_file.read_text(encoding="utf-8"))
        assert "dataset" in doc
        for key in ("id", "source_id", "version", "domain", "license", "geography", "temporal", "schema"):
            assert key in doc["dataset"], f"{ds_file.name} sem campo obrigatório '{key}'"

    ind_doc = yaml.safe_load((CONTRACTS_DIR / "indicators" / "mvp_indicators.yaml").read_text(encoding="utf-8"))
    assert len(ind_doc["indicators"]) >= 8

    tools_doc = yaml.safe_load((CONTRACTS_DIR / "ai-tools" / "catalog.yaml").read_text(encoding="utf-8"))
    assert len(tools_doc["tools"]) == 14
    assert all(t["read_only"] is True for t in tools_doc["tools"])
