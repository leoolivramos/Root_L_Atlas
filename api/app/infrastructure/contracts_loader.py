"""
api/app/infrastructure/contracts_loader.py
==========================================
Carrega e resume contratos versionados de datasets, indicadores e ferramentas de IA
a partir do diretório compartilhado `contracts/` (ADR-006).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


def resolve_contracts_dir(configured_path: str | None = None) -> Path:
    """Resolve o diretório `contracts/` em ambiente local ou container."""
    candidates = []
    if configured_path:
        candidates.append(Path(configured_path))
    candidates.extend(
        [
            Path("/app/contracts"),
            Path(__file__).resolve().parents[3] / "contracts",
            Path.cwd() / "contracts",
        ]
    )
    for path in candidates:
        if path.exists() and path.is_dir():
            return path
    return Path(configured_path) if configured_path else Path("contracts")


def load_dataset_contracts(contracts_dir: Path) -> list[dict[str, Any]]:
    datasets_dir = contracts_dir / "datasets"
    if not datasets_dir.exists():
        return []
    result: list[dict[str, Any]] = []
    for yaml_file in sorted(datasets_dir.glob("*.yaml")):
        data = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "dataset" in data:
            entry = dict(data["dataset"])
            entry["_contract_file"] = yaml_file.name
            result.append(entry)
    return result


def load_indicator_contracts(contracts_dir: Path) -> list[dict[str, Any]]:
    indicators_dir = contracts_dir / "indicators"
    if not indicators_dir.exists():
        return []
    result: list[dict[str, Any]] = []
    for yaml_file in sorted(indicators_dir.glob("*.yaml")):
        data = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("indicators"), list):
            for ind in data["indicators"]:
                if isinstance(ind, dict):
                    result.append(ind)
    return result


def load_ai_tool_contracts(contracts_dir: Path) -> list[dict[str, Any]]:
    catalog_file = contracts_dir / "ai-tools" / "catalog.yaml"
    if not catalog_file.exists():
        return []
    data = yaml.safe_load(catalog_file.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("tools"), list):
        return data["tools"]
    return []
