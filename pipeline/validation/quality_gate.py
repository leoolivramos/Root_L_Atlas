"""
pipeline/validation/quality_gate.py
===================================
Motor de validação de qualidade em camadas + quarentena (EP-06 / ADR-006).

Capacidades:
- Validação de schema Pandera em runtime (`lazy=True`) com coleta de linhas ofensivas
- Checagens de integridade: duplicidade por chave primária, completude, consistência
  referencial (códigos IBGE) e validade geométrica (Shapely/GeoPandas)
- Separação determinística de registros válidos vs. rejeitados
- Persistência dos rejeitados + motivos estruturados na camada `quarantine` do Lakehouse
- Emissão de `QualityReport` compatível com `atlas_meta.quality_reports`
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

from lakehouse.storage import LakehouseStorage

QualityLayer = Literal["bronze", "silver", "gold"]


class QualityGateError(RuntimeError):
    """Levantada quando um dataset reprova o QualityGate em modo estrito ou abaixo do limiar."""

    def __init__(self, message: str, report: "QualityReport") -> None:
        super().__init__(message)
        self.report = report


@dataclass
class QualityCheckResult:
    category: str
    name: str
    passed: bool
    failed_count: int = 0
    detail: str = ""


@dataclass
class QualityReport:
    """Relatório estruturado compatível com a tabela `atlas_meta.quality_reports`."""

    report_id: str
    run_id: str
    dataset_id: str
    layer: QualityLayer
    passed: bool
    total_records: int
    valid_records: int
    rejected_records: int
    duplicate_rate: float | None = None
    completeness_rate: float | None = None
    referential_consistency: float | None = None
    geometric_validity_rate: float | None = None
    quarantine_uri: str | None = None
    checks: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def valid_rate(self) -> float:
        if self.total_records == 0:
            return 1.0
        return round(self.valid_records / self.total_records, 4)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class QualityGate:
    """Avalia qualidade de datasets em runtime, isola inválidos em quarentena e emite relatório."""

    def __init__(
        self,
        storage: LakehouseStorage | None = None,
        min_valid_rate: float = 0.95,
    ) -> None:
        self.storage = storage or LakehouseStorage.from_env()
        self.min_valid_rate = min_valid_rate

    def evaluate_dataframe(
        self,
        df: Any,
        *,
        dataset_id: str,
        run_id: str,
        layer: QualityLayer = "silver",
        pandera_schema: Any = None,
        pk_columns: list[str] | None = None,
        required_columns: list[str] | None = None,
        municipality_column: str | None = None,
        valid_municipality_codes: set[str] | None = None,
        strict: bool = False,
    ) -> tuple[Any, QualityReport]:
        """
        Valida um DataFrame ou GeoDataFrame em runtime.

        Returns:
            (df_valid, QualityReport)
        """
        import pandas as pd

        total_records = len(df)
        report_id = str(uuid.uuid4())
        checks: list[QualityCheckResult] = []
        rejected_indices: set[Any] = set()
        rejection_reasons: list[dict[str, Any]] = []

        if total_records == 0:
            report = QualityReport(
                report_id=report_id,
                run_id=run_id,
                dataset_id=dataset_id,
                layer=layer,
                passed=True,
                total_records=0,
                valid_records=0,
                rejected_records=0,
                checks=[asdict(QualityCheckResult("structural", "non_empty", True, 0, "DataFrame vazio"))],
            )
            return df, report

        # 1. Estrutural: colunas obrigatórias presentes
        if required_columns:
            missing_cols = [c for c in required_columns if c not in df.columns]
            checks.append(
                QualityCheckResult(
                    category="structural",
                    name="required_columns_present",
                    passed=len(missing_cols) == 0,
                    failed_count=len(missing_cols),
                    detail=f"Ausentes: {missing_cols}" if missing_cols else "Todas presentes",
                )
            )
            if missing_cols:
                report = QualityReport(
                    report_id=report_id,
                    run_id=run_id,
                    dataset_id=dataset_id,
                    layer=layer,
                    passed=False,
                    total_records=total_records,
                    valid_records=0,
                    rejected_records=total_records,
                    checks=[asdict(c) for c in checks],
                )
                raise QualityGateError(
                    f"[{dataset_id}] Colunas obrigatórias ausentes: {missing_cols}",
                    report,
                )

        # 2. Schema Pandera em runtime (lazy=True)
        if pandera_schema is not None:
            try:
                import pandera as pa

                schema_cols = [c for c in pandera_schema.columns if c in df.columns]
                df_for_schema = pd.DataFrame({c: df[c] for c in schema_cols}, index=df.index)
                try:
                    pandera_schema.validate(df_for_schema, lazy=True)
                    checks.append(
                        QualityCheckResult("schema", "pandera_schema", True, 0, "Schema válido")
                    )
                except pa.errors.SchemaErrors as exc:
                    cases = exc.failure_cases
                    bad_idx = [idx for idx in cases["index"].dropna().unique().tolist() if idx in df.index]
                    rejected_indices.update(bad_idx)
                    for row in cases.head(500).to_dict(orient="records"):
                        rejection_reasons.append(
                            {
                                "check": str(row.get("check", "pandera")),
                                "column": str(row.get("column", "")),
                                "index": str(row.get("index", "")),
                                "failure_case": str(row.get("failure_case", ""))[:200],
                            }
                        )
                    checks.append(
                        QualityCheckResult(
                            category="schema",
                            name="pandera_schema",
                            passed=False,
                            failed_count=len(bad_idx),
                            detail=f"{len(cases)} violações em {len(bad_idx)} registros",
                        )
                    )
            except ImportError:
                logger.warning("Pandera não disponível no ambiente atual — pulando validação de schema.")

        # 3. Integridade: duplicidade por PK
        duplicate_rate: float | None = None
        if pk_columns and all(c in df.columns for c in pk_columns):
            dup_mask = df.duplicated(subset=pk_columns, keep="first")
            dup_count = int(dup_mask.sum())
            duplicate_rate = round(dup_count / total_records, 4)
            if dup_count > 0:
                dup_idx = df.index[dup_mask].tolist()
                rejected_indices.update(dup_idx)
                rejection_reasons.append(
                    {
                        "check": "unique_primary_key",
                        "column": ",".join(pk_columns),
                        "failed_count": dup_count,
                    }
                )
            checks.append(
                QualityCheckResult(
                    category="integrity",
                    name="unique_primary_key",
                    passed=dup_count == 0,
                    failed_count=dup_count,
                    detail=f"Chave {pk_columns}: {dup_count} duplicados",
                )
            )

        # 4. Completude: taxa média de preenchimento das colunas requeridas (ou todas não-geom)
        target_cols = required_columns or [c for c in df.columns if c not in ("geom", "geometry", "centroide")]
        present_target_cols = [c for c in target_cols if c in df.columns]
        completeness_rate: float | None = None
        if present_target_cols:
            non_null_ratio = float(df[present_target_cols].notna().mean().mean())
            completeness_rate = round(non_null_ratio, 4)
            checks.append(
                QualityCheckResult(
                    category="completeness",
                    name="non_null_completeness",
                    passed=completeness_rate >= 0.8,
                    failed_count=int(df[present_target_cols].isna().any(axis=1).sum()),
                    detail=f"Completude média: {completeness_rate:.2%}",
                )
            )

        # 5. Consistência referencial (código IBGE de município)
        referential_consistency: float | None = None
        if municipality_column and municipality_column in df.columns and valid_municipality_codes:
            series_str = df[municipality_column].astype(str).str.strip()
            ref_ok = series_str.isin(valid_municipality_codes)
            bad_ref = int((~ref_ok).sum())
            referential_consistency = round(float(ref_ok.mean()), 4)
            if bad_ref > 0:
                rejected_indices.update(df.index[~ref_ok].tolist())
                rejection_reasons.append(
                    {
                        "check": "referential_ibge_municipality",
                        "column": municipality_column,
                        "failed_count": bad_ref,
                    }
                )
            checks.append(
                QualityCheckResult(
                    category="referential",
                    name="ibge_municipality_code",
                    passed=bad_ref == 0,
                    failed_count=bad_ref,
                    detail=f"{bad_ref} registros com código municipal fora da referência IBGE",
                )
            )

        # 6. Validade geográfica (quando for GeoDataFrame)
        geometric_validity_rate: float | None = None
        geom_col = None
        if hasattr(df, "geometry") and df.geometry is not None:
            geom_col = df.geometry.name
        elif "geom" in df.columns:
            geom_col = "geom"
        if geom_col is not None:
            geom_series = df[geom_col]
            geom_ok = geom_series.notna() & (~geom_series.is_empty) & geom_series.is_valid
            bad_geom = int((~geom_ok).sum())
            geometric_validity_rate = round(float(geom_ok.mean()), 4)
            if bad_geom > 0:
                rejected_indices.update(df.index[~geom_ok].tolist())
                rejection_reasons.append(
                    {
                        "check": "geometry_validity",
                        "column": geom_col,
                        "failed_count": bad_geom,
                    }
                )
            checks.append(
                QualityCheckResult(
                    category="geographic",
                    name="geometry_valid_and_non_empty",
                    passed=bad_geom == 0,
                    failed_count=bad_geom,
                    detail=f"{bad_geom} geometrias nulas, vazias ou topologicamente inválidas",
                )
            )

        # Separação válidos vs quarentena
        if rejected_indices:
            rejected_mask = df.index.isin(rejected_indices)
            df_rejected = df[rejected_mask].copy()
            df_valid = df[~rejected_mask].copy()
        else:
            df_rejected = df.iloc[0:0].copy()
            df_valid = df

        valid_records = len(df_valid)
        rejected_records = len(df_rejected)
        quarantine_uri: str | None = None

        if rejected_records > 0:
            quarantine_uri = self._write_quarantine_dataframe(
                df_rejected=df_rejected,
                reasons=rejection_reasons,
                dataset_id=dataset_id,
                run_id=run_id,
            )

        valid_rate = valid_records / total_records if total_records > 0 else 1.0
        passed = (rejected_records == 0) if strict else (valid_rate >= self.min_valid_rate)

        report = QualityReport(
            report_id=report_id,
            run_id=run_id,
            dataset_id=dataset_id,
            layer=layer,
            passed=passed,
            total_records=total_records,
            valid_records=valid_records,
            rejected_records=rejected_records,
            duplicate_rate=duplicate_rate,
            completeness_rate=completeness_rate,
            referential_consistency=referential_consistency,
            geometric_validity_rate=geometric_validity_rate,
            quarantine_uri=quarantine_uri,
            checks=[asdict(c) for c in checks],
        )

        logger.info(
            f"[QualityGate:{dataset_id}:{layer}] valid={valid_records:,}/{total_records:,} "
            f"({valid_rate:.2%}) | rejected={rejected_records:,} | passed={passed}"
        )

        if not passed:
            raise QualityGateError(
                f"[{dataset_id}:{layer}] Reprovado no QualityGate "
                f"(valid_rate={valid_rate:.2%} < {self.min_valid_rate:.2%}, strict={strict}). "
                f"Quarentena: {quarantine_uri}",
                report,
            )

        return df_valid, report

    def evaluate_records(
        self,
        records: Iterable[dict[str, Any]],
        *,
        dataset_id: str,
        run_id: str,
        layer: QualityLayer = "silver",
        pk_field: str | None = None,
        required_fields: list[str] | None = None,
        valid_municipality_codes: set[str] | None = None,
        municipality_field: str | None = None,
        strict: bool = False,
    ) -> tuple[list[dict[str, Any]], QualityReport]:
        """
        Avaliador puro-Python (sem dependência de pandas/geopandas) para registros dict.
        Útil para ingestão leve de APIs REST e testes unitários determinísticos.
        """
        items = list(records)
        total = len(items)
        seen_pks: set[Any] = set()
        valid: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        reasons: list[dict[str, Any]] = []
        dup_count = 0
        ref_bad = 0
        req_bad = 0

        for idx, rec in enumerate(items):
            rec_errors: list[str] = []

            if required_fields:
                for field_name in required_fields:
                    val = rec.get(field_name)
                    if val is None or (isinstance(val, str) and not val.strip()):
                        rec_errors.append(f"missing:{field_name}")
                        req_bad += 1

            if pk_field is not None:
                pk_val = rec.get(pk_field)
                if pk_val in seen_pks:
                    rec_errors.append(f"duplicate:{pk_field}")
                    dup_count += 1
                elif pk_val is not None:
                    seen_pks.add(pk_val)

            if municipality_field and valid_municipality_codes is not None:
                mun_val = str(rec.get(municipality_field, "")).strip()
                if mun_val not in valid_municipality_codes:
                    rec_errors.append(f"invalid_municipality:{mun_val}")
                    ref_bad += 1

            if rec_errors:
                rejected.append(rec)
                reasons.append({"row_index": idx, "errors": rec_errors})
            else:
                valid.append(rec)

        quarantine_uri = None
        if rejected:
            quarantine_uri = self._write_quarantine_json(
                rejected_records=rejected,
                reasons=reasons,
                dataset_id=dataset_id,
                run_id=run_id,
            )

        valid_rate = (len(valid) / total) if total > 0 else 1.0
        passed = (len(rejected) == 0) if strict else (valid_rate >= self.min_valid_rate)

        checks = [
            asdict(QualityCheckResult("structural", "required_fields", req_bad == 0, req_bad)),
            asdict(QualityCheckResult("integrity", "unique_pk", dup_count == 0, dup_count)),
        ]
        if municipality_field and valid_municipality_codes is not None:
            checks.append(
                asdict(QualityCheckResult("referential", "ibge_municipality_code", ref_bad == 0, ref_bad))
            )

        report = QualityReport(
            report_id=str(uuid.uuid4()),
            run_id=run_id,
            dataset_id=dataset_id,
            layer=layer,
            passed=passed,
            total_records=total,
            valid_records=len(valid),
            rejected_records=len(rejected),
            duplicate_rate=round(dup_count / total, 4) if total > 0 else 0.0,
            completeness_rate=round(1.0 - (req_bad / max(total * max(len(required_fields or []), 1), 1)), 4)
            if total > 0
            else 1.0,
            referential_consistency=round(1.0 - (ref_bad / total), 4)
            if (total > 0 and municipality_field and valid_municipality_codes is not None)
            else None,
            quarantine_uri=quarantine_uri,
            checks=checks,
        )

        if not passed:
            raise QualityGateError(
                f"[{dataset_id}:{layer}] Reprovado no QualityGate "
                f"(valid_rate={valid_rate:.2%} < {self.min_valid_rate:.2%}).",
                report,
            )

        return valid, report

    def _write_quarantine_dataframe(
        self,
        *,
        df_rejected: Any,
        reasons: list[dict[str, Any]],
        dataset_id: str,
        run_id: str,
    ) -> str:
        """Persiste registros rejeitados (Parquet/JSON) + motivos na camada de quarentena."""
        key_data = self.storage.build_object_key(
            "quarantine",
            dataset=dataset_id,
            run_id=run_id,
            filename="rejected_records.parquet",
        )
        local_data = self.storage.resolve_local_path(key_data)
        local_data.parent.mkdir(parents=True, exist_ok=True)
        try:
            df_rejected.to_parquet(local_data, index=False)
        except Exception:
            key_data = self.storage.build_object_key(
                "quarantine",
                dataset=dataset_id,
                run_id=run_id,
                filename="rejected_records.json",
            )
            local_data = self.storage.resolve_local_path(key_data)
            local_data.write_text(
                df_rejected.astype(str).to_json(orient="records", force_ascii=False),
                encoding="utf-8",
            )

        asset = self.storage.publish_file(
            local_data,
            layer="quarantine",
            object_key=key_data,
            dataset_id=dataset_id,
            run_id=run_id,
            row_count=len(df_rejected),
            metadata={"reasons_sample_count": len(reasons)},
        )

        key_reasons = self.storage.build_object_key(
            "quarantine",
            dataset=dataset_id,
            run_id=run_id,
            filename="quarantine_reasons.json",
        )
        local_reasons = self.storage.resolve_local_path(key_reasons)
        local_reasons.write_text(
            json.dumps(reasons, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        self.storage.publish_file(
            local_reasons,
            layer="quarantine",
            object_key=key_reasons,
            dataset_id=dataset_id,
            run_id=run_id,
        )
        return asset.object_uri

    def _write_quarantine_json(
        self,
        *,
        rejected_records: list[dict[str, Any]],
        reasons: list[dict[str, Any]],
        dataset_id: str,
        run_id: str,
    ) -> str:
        key = self.storage.build_object_key(
            "quarantine",
            dataset=dataset_id,
            run_id=run_id,
            filename="rejected_records.json",
        )
        local_path = self.storage.resolve_local_path(key)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "dataset_id": dataset_id,
            "run_id": run_id,
            "rejected_count": len(rejected_records),
            "reasons": reasons,
            "records": rejected_records,
        }
        local_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        asset = self.storage.publish_file(
            local_path,
            layer="quarantine",
            object_key=key,
            dataset_id=dataset_id,
            run_id=run_id,
            row_count=len(rejected_records),
        )
        return asset.object_uri
