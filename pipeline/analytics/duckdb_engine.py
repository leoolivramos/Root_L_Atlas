"""
pipeline/analytics/duckdb_engine.py
===================================
Motor Analítico DuckDB do RootL Atlas (Efetivação do ADR-001 / EP-09 / EP-10).

Responsabilidades:
- Carregar definições formais de indicadores a partir de `contracts/indicators/*.yaml`
- Sincronizar catálogo em `atlas.indicators`
- Executar agregações analíticas via DuckDB diretamente sobre os arquivos Parquet/GeoParquet Gold
  (sem sobrecarregar o PostgreSQL com scans massivos)
- Calcular rankings estaduais e percentis preservando estritamente `NULL != 0`
- Persistir resultados versionados em `atlas.indicator_values`
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

import config as pipeline_config
from governance.catalog_sync import resolve_contracts_dir


@dataclass
class IndicatorValueRecord:
    """Registro pronto para upsert em `atlas.indicator_values`."""

    indicator_id: str
    territory_id: str
    ibge_code: str
    reference_period: str
    value: float | None
    unit: str
    methodology_version: str = "1.0"
    rank_in_state: int | None = None
    percentile_in_state: float | None = None
    version_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    value_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_indicator_definitions(contracts_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Carrega todas as definições formais de indicadores de `contracts/indicators/*.yaml`."""
    cdir = resolve_contracts_dir(contracts_dir) / "indicators"
    if not cdir.exists():
        raise FileNotFoundError(f"Diretório de contratos de indicadores não encontrado: {cdir}")
    indicators: list[dict[str, Any]] = []
    for yf in sorted(cdir.glob("*.yaml")):
        doc = yaml.safe_load(yf.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("indicators"), list):
            for item in doc["indicators"]:
                if isinstance(item, dict):
                    indicators.append(item)
    return indicators


def _assign_ranks_and_percentiles(rows: list[IndicatorValueRecord]) -> list[IndicatorValueRecord]:
    """Calcula rank_in_state (1 = maior valor) e percentile_in_state ignorando NULLs."""
    non_null = [r for r in rows if r.value is not None]
    non_null.sort(key=lambda r: float(r.value or 0.0), reverse=True)
    n = len(non_null)
    for idx, rec in enumerate(non_null, start=1):
        rec.rank_in_state = idx
        rec.percentile_in_state = round(((n - idx) / max(n - 1, 1)) * 100.0, 2) if n > 1 else 100.0
    return rows


def compute_mvp_indicators_from_records(
    municipalities: list[dict[str, Any]],
    *,
    schools_by_mun: dict[str, int] | None = None,
    health_by_mun: dict[str, dict[str, int]] | None = None,
    roads_by_mun: dict[str, float] | None = None,
    demo_period: str = "2022",
    edu_period: str = "2024",
    health_period: str = "2024-01",
    road_period: str = "latest",
) -> list[IndicatorValueRecord]:
    """
    Calcula os 8 indicadores oficiais do MVP em Python puro (espelho determinístico do SQL DuckDB).
    Preserva estritamente `None` (NULL) quando o dado de origem está ausente — nunca converte para 0.
    """
    all_records: list[IndicatorValueRecord] = []

    pop_rows: list[IndicatorValueRecord] = []
    dens_rows: list[IndicatorValueRecord] = []
    sch_rows: list[IndicatorValueRecord] = []
    sch10k_rows: list[IndicatorValueRecord] = []
    hfac_rows: list[IndicatorValueRecord] = []
    hfac10k_rows: list[IndicatorValueRecord] = []
    susb10k_rows: list[IndicatorValueRecord] = []
    rdens_rows: list[IndicatorValueRecord] = []

    for m in municipalities:
        cd = str(m["cd_municipio"])
        tid = f"municipality:{cd}"
        pop = m.get("populacao_2022")
        area = m.get("area_km2")

        pop_val = float(pop) if pop is not None else None
        area_val = float(area) if area is not None and float(area) > 0 else None

        pop_rows.append(
            IndicatorValueRecord(
                indicator_id="population_total",
                territory_id=tid,
                ibge_code=cd,
                reference_period=demo_period,
                value=pop_val,
                unit="inhabitants",
            )
        )
        dens_val = round(pop_val / area_val, 2) if (pop_val is not None and area_val is not None) else None
        dens_rows.append(
            IndicatorValueRecord(
                indicator_id="population_density",
                territory_id=tid,
                ibge_code=cd,
                reference_period=demo_period,
                value=dens_val,
                unit="inhabitants_per_km2",
            )
        )

        if schools_by_mun is not None:
            sc = schools_by_mun.get(cd)
            sc_val = float(sc) if sc is not None else None
            sch_rows.append(
                IndicatorValueRecord(
                    indicator_id="schools_total",
                    territory_id=tid,
                    ibge_code=cd,
                    reference_period=edu_period,
                    value=sc_val,
                    unit="schools",
                )
            )
            sc10k = (
                round((sc_val / pop_val) * 10_000.0, 2)
                if (sc_val is not None and pop_val is not None and pop_val > 0)
                else None
            )
            sch10k_rows.append(
                IndicatorValueRecord(
                    indicator_id="schools_per_10k_inhabitants",
                    territory_id=tid,
                    ibge_code=cd,
                    reference_period=edu_period,
                    value=sc10k,
                    unit="schools_per_10k_inhabitants",
                    metadata={"population_reference_period": demo_period},
                )
            )

        if health_by_mun is not None:
            hinfo = health_by_mun.get(cd)
            h_total = float(hinfo["facilities"]) if (hinfo and hinfo.get("facilities") is not None) else None
            sus_beds = float(hinfo["sus_beds"]) if (hinfo and hinfo.get("sus_beds") is not None) else None
            hfac_rows.append(
                IndicatorValueRecord(
                    indicator_id="health_facilities_total",
                    territory_id=tid,
                    ibge_code=cd,
                    reference_period=health_period,
                    value=h_total,
                    unit="facilities",
                )
            )
            hfac10k = (
                round((h_total / pop_val) * 10_000.0, 2)
                if (h_total is not None and pop_val is not None and pop_val > 0)
                else None
            )
            hfac10k_rows.append(
                IndicatorValueRecord(
                    indicator_id="health_facilities_per_10k_inhabitants",
                    territory_id=tid,
                    ibge_code=cd,
                    reference_period=health_period,
                    value=hfac10k,
                    unit="facilities_per_10k_inhabitants",
                    metadata={"population_reference_period": demo_period},
                )
            )
            susb10k = (
                round((sus_beds / pop_val) * 10_000.0, 2)
                if (sus_beds is not None and pop_val is not None and pop_val > 0)
                else None
            )
            susb10k_rows.append(
                IndicatorValueRecord(
                    indicator_id="sus_beds_per_10k_inhabitants",
                    territory_id=tid,
                    ibge_code=cd,
                    reference_period=health_period,
                    value=susb10k,
                    unit="beds_per_10k_inhabitants",
                    metadata={"population_reference_period": demo_period},
                )
            )

        if roads_by_mun is not None:
            r_km = roads_by_mun.get(cd)
            rdens = round(float(r_km) / area_val, 4) if (r_km is not None and area_val is not None) else None
            rdens_rows.append(
                IndicatorValueRecord(
                    indicator_id="road_density_km_per_km2",
                    territory_id=tid,
                    ibge_code=cd,
                    reference_period=road_period,
                    value=rdens,
                    unit="km_per_km2",
                )
            )

    for group in (pop_rows, dens_rows, sch_rows, sch10k_rows, hfac_rows, hfac10k_rows, susb10k_rows, rdens_rows):
        if group:
            all_records.extend(_assign_ranks_and_percentiles(group))

    return all_records


class DuckDBAnalyticsEngine:
    """Motor analítico DuckDB executando SQL diretamente sobre arquivos Parquet Gold (ADR-001)."""

    def __init__(self, gold_base_path: str | Path | None = None) -> None:
        self.gold_base = Path(gold_base_path or (pipeline_config.LAKEHOUSE_PATH / "gold"))

    def compute_mvp_indicators(
        self,
        *,
        municipios_parquet: Path,
        escolas_parquet: Path | None = None,
        saude_parquet: Path | None = None,
        road_metrics_parquet: Path | None = None,
        demo_period: str = "2022",
        edu_period: str = "2024",
        health_period: str = "2024-01",
        road_period: str = "latest",
    ) -> list[IndicatorValueRecord]:
        """Executa queries analíticas no DuckDB sobre os Parquets Gold e retorna IndicatorValueRecords."""
        import duckdb

        con = duckdb.connect(database=":memory:")
        try:
            mun_rows = con.execute(
                """
                SELECT CAST(cd_municipio AS VARCHAR) AS cd_municipio,
                       CAST(populacao_2022 AS DOUBLE) AS populacao_2022,
                       CAST(area_km2 AS DOUBLE) AS area_km2
                FROM read_parquet(?)
                """,
                [str(municipios_parquet)],
            ).fetchall()
            municipalities = [
                {"cd_municipio": r[0], "populacao_2022": r[1], "area_km2": r[2]}
                for r in mun_rows
            ]

            schools_by_mun: dict[str, int] | None = None
            if escolas_parquet and escolas_parquet.exists():
                sch_rows = con.execute(
                    """
                    SELECT CAST(co_municipio AS VARCHAR) AS co_municipio,
                           COUNT(DISTINCT co_entidade) AS qt_escolas
                    FROM read_parquet(?)
                    WHERE tp_situacao_funcionamento = 1
                    GROUP BY 1
                    """,
                    [str(escolas_parquet)],
                ).fetchall()
                schools_by_mun = {r[0]: int(r[1]) for r in sch_rows}

            health_by_mun: dict[str, dict[str, int]] | None = None
            if saude_parquet and saude_parquet.exists():
                h_rows = con.execute(
                    """
                    SELECT CAST(co_municipio AS VARCHAR) AS co_municipio,
                           COUNT(DISTINCT co_cnes) AS facilities,
                           COALESCE(SUM(qt_leitos_sus), 0) AS sus_beds
                    FROM read_parquet(?)
                    GROUP BY 1
                    """,
                    [str(saude_parquet)],
                ).fetchall()
                health_by_mun = {
                    r[0]: {"facilities": int(r[1]), "sus_beds": int(r[2])} for r in h_rows
                }

            roads_by_mun: dict[str, float] | None = None
            if road_metrics_parquet and road_metrics_parquet.exists():
                r_rows = con.execute(
                    """
                    SELECT CAST(co_municipio AS VARCHAR) AS co_municipio,
                           CAST(extensao_total_km AS DOUBLE) AS extensao_total_km
                    FROM read_parquet(?)
                    """,
                    [str(road_metrics_parquet)],
                ).fetchall()
                roads_by_mun = {r[0]: float(r[1]) for r in r_rows if r[1] is not None}

            records = compute_mvp_indicators_from_records(
                municipalities,
                schools_by_mun=schools_by_mun,
                health_by_mun=health_by_mun,
                roads_by_mun=roads_by_mun,
                demo_period=demo_period,
                edu_period=edu_period,
                health_period=health_period,
                road_period=road_period,
            )
            logger.success(
                f"[DuckDB Analytics] {len(records):,} valores de indicadores computados "
                f"para {len(municipalities):,} municípios."
            )
            return records
        finally:
            con.close()


def sync_indicators_to_db(
    contracts_dir: str | Path | None = None,
    database_url: str | None = None,
) -> int:
    """Sincroniza `contracts/indicators/*.yaml` na tabela `atlas.indicators`."""
    from sqlalchemy import create_engine, text

    indicators = load_indicator_definitions(contracts_dir)
    url = (database_url or pipeline_config.DATABASE_URL).replace(
        "postgresql+asyncpg://", "postgresql+psycopg2://"
    )
    engine = create_engine(url, pool_pre_ping=True)

    sql = text(
        """
        INSERT INTO atlas.indicators (
            indicator_id, name, description, domain, unit, formula,
            aggregation_method, dimensions, sources, datasets,
            methodology_version, null_semantics, limitations, updated_at
        ) VALUES (
            :id, :name, :description, :domain, :unit, :formula,
            :aggregation_method, :dimensions, :sources, :datasets,
            :methodology_version, :null_semantics, CAST(:limitations AS jsonb), NOW()
        )
        ON CONFLICT (indicator_id) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            domain = EXCLUDED.domain,
            unit = EXCLUDED.unit,
            formula = EXCLUDED.formula,
            aggregation_method = EXCLUDED.aggregation_method,
            dimensions = EXCLUDED.dimensions,
            sources = EXCLUDED.sources,
            datasets = EXCLUDED.datasets,
            methodology_version = EXCLUDED.methodology_version,
            null_semantics = EXCLUDED.null_semantics,
            limitations = EXCLUDED.limitations,
            updated_at = NOW()
        """
    )

    with engine.begin() as conn:
        for ind in indicators:
            conn.execute(
                sql,
                {
                    "id": ind["id"],
                    "name": ind["name"],
                    "description": ind.get("description", ""),
                    "domain": ind["domain"],
                    "unit": ind["unit"],
                    "formula": ind["formula"],
                    "aggregation_method": ind.get("aggregation_method", "ratio"),
                    "dimensions": ind.get("dimensions", []),
                    "sources": ind.get("sources", []),
                    "datasets": ind.get("datasets", []),
                    "methodology_version": str(ind.get("methodology_version", "1.0")),
                    "null_semantics": ind.get("null_semantics", "NULL indica ausência de dado."),
                    "limitations": json.dumps(ind.get("limitations", []), ensure_ascii=False),
                },
            )

    logger.success(f"[Analytics] {len(indicators)} indicadores sincronizados em atlas.indicators.")
    return len(indicators)


def persist_indicator_values(
    records: list[IndicatorValueRecord],
    database_url: str | None = None,
) -> int:
    """Faz upsert idempotente dos valores computados em `atlas.indicator_values`."""
    from sqlalchemy import create_engine, text

    url = (database_url or pipeline_config.DATABASE_URL).replace(
        "postgresql+asyncpg://", "postgresql+psycopg2://"
    )
    engine = create_engine(url, pool_pre_ping=True)

    sql = text(
        """
        INSERT INTO atlas.indicator_values (
            value_id, indicator_id, territory_id, ibge_code, version_id,
            reference_period, value, unit, methodology_version,
            rank_in_state, percentile_in_state, metadata, computed_at
        ) VALUES (
            CAST(:value_id AS uuid), :indicator_id, :territory_id, :ibge_code,
            CAST(:version_id AS uuid), :reference_period, :value, :unit,
            :methodology_version, :rank_in_state, :percentile_in_state,
            CAST(:metadata AS jsonb), NOW()
        )
        ON CONFLICT (indicator_id, territory_id, reference_period, methodology_version)
        DO UPDATE SET
            value = EXCLUDED.value,
            unit = EXCLUDED.unit,
            rank_in_state = EXCLUDED.rank_in_state,
            percentile_in_state = EXCLUDED.percentile_in_state,
            metadata = EXCLUDED.metadata,
            computed_at = NOW()
        """
    )

    with engine.begin() as conn:
        for r in records:
            conn.execute(
                sql,
                {
                    "value_id": r.value_id,
                    "indicator_id": r.indicator_id,
                    "territory_id": r.territory_id,
                    "ibge_code": r.ibge_code,
                    "version_id": r.version_id,
                    "reference_period": r.reference_period,
                    "value": r.value,
                    "unit": r.unit,
                    "methodology_version": r.methodology_version,
                    "rank_in_state": r.rank_in_state,
                    "percentile_in_state": r.percentile_in_state,
                    "metadata": json.dumps(r.metadata, ensure_ascii=False, default=str),
                },
            )

    logger.success(f"[Analytics] {len(records):,} valores persistidos em atlas.indicator_values.")
    return len(records)
