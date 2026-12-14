"""Atlas Analytics — Motor analítico DuckDB e biblioteca de indicadores (EP-09 / EP-10)."""
from analytics.duckdb_engine import (
    DuckDBAnalyticsEngine,
    IndicatorValueRecord,
    compute_mvp_indicators_from_records,
    load_indicator_definitions,
    sync_indicators_to_db,
)

__all__ = [
    "DuckDBAnalyticsEngine",
    "IndicatorValueRecord",
    "compute_mvp_indicators_from_records",
    "load_indicator_definitions",
    "sync_indicators_to_db",
]
