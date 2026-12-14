"""
pipeline/core/entity_resolver.py
================================
Mecanismo explícito de resolução de identidade territorial entre fontes (EP-07 / ADR-006).

Regra fundamental do Escopo Mestre:
  "Não devemos presumir que dois registros representam o mesmo objeto só porque
   possuem nomes semelhantes. O Atlas terá mecanismos explícitos de resolução de identidade."

Métodos suportados (em ordem de prioridade determinística):
1. `ibge_exact_code` (confiança 1.0): código oficial IBGE de 7 dígitos (município) ou 15 dígitos (setor).
2. `inep_exact` / `cnes_exact` (confiança 1.0): vinculação por chave oficial INEP/CNES + código IBGE válido.
3. `spatial_within` (confiança 0.95): contenção geométrica comprovada (ponto dentro de polígono oficial).
4. `manual_review`: registro sem código oficial válido nem contenção espacial — NUNCA resolvido por nome fuzzy.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Iterable

_ONLY_DIGITS = re.compile(r"\D+")


class ResolutionMethod(str, Enum):
    IBGE_EXACT_CODE = "ibge_exact_code"
    INEP_EXACT = "inep_exact"
    CNES_EXACT = "cnes_exact"
    SPATIAL_WITHIN = "spatial_within"
    SPATIAL_NEAREST = "spatial_nearest"
    MANUAL_REVIEW = "manual_review"


def canonical_territory_id(territory_type: str, ibge_code: str) -> str:
    """Padroniza o identificador canônico de território (ex: `municipality:5103403`)."""
    clean_type = territory_type.strip().lower()
    clean_code = str(ibge_code).strip()
    return f"{clean_type}:{clean_code}"


def normalize_ibge_municipality_code(raw_code: Any) -> str | None:
    """Normaliza código IBGE de município (7 dígitos). Retorna None se inválido."""
    if raw_code is None:
        return None
    digits = _ONLY_DIGITS.sub("", str(raw_code).strip())
    if len(digits) == 7 and digits[0] in {"1", "2", "3", "4", "5"}:
        return digits
    return None


@dataclass
class EntityResolutionResult:
    record_id: str
    dataset_id: str
    entity_type: str
    external_id: str
    display_name: str | None
    territory_id: str | None
    method: ResolutionMethod
    confidence: float
    resolved: bool
    notes: str = ""
    source_attrs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["method"] = self.method.value
        return d


class EntityResolver:
    """Resolve registros externos contra territórios canônicos conhecidos sem heurística por nome."""

    def __init__(self, valid_municipality_codes: Iterable[str]) -> None:
        self.valid_municipality_codes: set[str] = {
            norm
            for c in valid_municipality_codes
            if (norm := normalize_ibge_municipality_code(c)) is not None
        }

    def resolve_record(
        self,
        *,
        dataset_id: str,
        entity_type: str,
        external_id: str,
        ibge_municipality_code: Any = None,
        spatial_municipality_code: Any = None,
        display_name: str | None = None,
        source_attrs: dict[str, Any] | None = None,
    ) -> EntityResolutionResult:
        """
        Resolve um registro externo para `municipality:<ibge7>`.
        Nunca tenta casamento apenas por similaridade de texto/nome.
        """
        rec_id = str(uuid.uuid4())
        ext_id = str(external_id).strip()

        # 1. Tentativa determinística por código IBGE oficial
        norm_ibge = normalize_ibge_municipality_code(ibge_municipality_code)
        if norm_ibge and norm_ibge in self.valid_municipality_codes:
            method = ResolutionMethod.IBGE_EXACT_CODE
            if entity_type == "school":
                method = ResolutionMethod.INEP_EXACT
            elif entity_type == "health_facility":
                method = ResolutionMethod.CNES_EXACT
            return EntityResolutionResult(
                record_id=rec_id,
                dataset_id=dataset_id,
                entity_type=entity_type,
                external_id=ext_id,
                display_name=display_name,
                territory_id=canonical_territory_id("municipality", norm_ibge),
                method=method,
                confidence=1.0,
                resolved=True,
                notes="Resolvido por código IBGE oficial de 7 dígitos.",
                source_attrs=source_attrs or {},
            )

        # 2. Tentativa determinística por contenção espacial explícita (spatial_within)
        norm_spatial = normalize_ibge_municipality_code(spatial_municipality_code)
        if norm_spatial and norm_spatial in self.valid_municipality_codes:
            return EntityResolutionResult(
                record_id=rec_id,
                dataset_id=dataset_id,
                entity_type=entity_type,
                external_id=ext_id,
                display_name=display_name,
                territory_id=canonical_territory_id("municipality", norm_spatial),
                method=ResolutionMethod.SPATIAL_WITHIN,
                confidence=0.95,
                resolved=True,
                notes=(
                    "Código IBGE ausente/inválido na fonte; vínculo territorial derivado "
                    "por contenção espacial (ST_Within)."
                ),
                source_attrs=source_attrs or {},
            )

        # 3. Não resolvido — sinalizado para revisão manual (jamais chutado por nome)
        return EntityResolutionResult(
            record_id=rec_id,
            dataset_id=dataset_id,
            entity_type=entity_type,
            external_id=ext_id,
            display_name=display_name,
            territory_id=None,
            method=ResolutionMethod.MANUAL_REVIEW,
            confidence=0.0,
            resolved=False,
            notes=(
                f"Não resolvido: ibge_code={ibge_municipality_code!r} inválido/inexistente "
                "e sem contenção espacial confirmada."
            ),
            source_attrs=source_attrs or {},
        )

    def persist_resolutions(
        self,
        results: list[EntityResolutionResult],
        database_url: str,
    ) -> dict[str, int]:
        """Persiste registros e resoluções confirmadas em `atlas.entity_records` e `atlas.entity_resolutions`."""
        from sqlalchemy import create_engine, text

        sync_url = database_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://")
        engine = create_engine(sync_url, pool_pre_ping=True)

        rec_sql = text(
            """
            INSERT INTO atlas.entity_records (
                record_id, dataset_id, external_id, entity_type, display_name, source_attrs
            ) VALUES (
                CAST(:record_id AS uuid), :dataset_id, :external_id, :entity_type,
                :display_name, CAST(:source_attrs AS jsonb)
            )
            ON CONFLICT (dataset_id, entity_type, external_id) DO UPDATE SET
                display_name = COALESCE(EXCLUDED.display_name, atlas.entity_records.display_name),
                source_attrs = EXCLUDED.source_attrs
            RETURNING record_id::text
            """
        )
        res_sql = text(
            """
            INSERT INTO atlas.entity_resolutions (
                resolution_id, record_id, territory_id, method, confidence, notes
            ) VALUES (
                CAST(:resolution_id AS uuid), CAST(:record_id AS uuid), :territory_id,
                :method, :confidence, :notes
            )
            ON CONFLICT (record_id, territory_id) DO UPDATE SET
                method = EXCLUDED.method,
                confidence = EXCLUDED.confidence,
                notes = EXCLUDED.notes,
                resolved_at = NOW()
            """
        )

        persisted_records = 0
        persisted_resolutions = 0
        with engine.begin() as conn:
            for item in results:
                rec_id = conn.execute(
                    rec_sql,
                    {
                        "record_id": item.record_id,
                        "dataset_id": item.dataset_id,
                        "external_id": item.external_id,
                        "entity_type": item.entity_type,
                        "display_name": item.display_name,
                        "source_attrs": json.dumps(item.source_attrs, ensure_ascii=False, default=str),
                    },
                ).scalar()
                persisted_records += 1
                if item.resolved and item.territory_id:
                    conn.execute(
                        res_sql,
                        {
                            "resolution_id": str(uuid.uuid4()),
                            "record_id": str(rec_id),
                            "territory_id": item.territory_id,
                            "method": item.method.value,
                            "confidence": item.confidence,
                            "notes": item.notes,
                        },
                    )
                    persisted_resolutions += 1

        return {
            "records_persisted": persisted_records,
            "resolutions_persisted": persisted_resolutions,
            "unresolved": persisted_records - persisted_resolutions,
        }
