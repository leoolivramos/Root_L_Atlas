"""Cria catálogo formal de indicadores, séries temporais e análises reproduzíveis (Sprint 4 / EP-09 / EP-10).

Revision ID: 0004_atlas_analytics_indicators
Revises: 0003_atlas_core_territories_geo
Create Date: 2026-12-14
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0004_atlas_analytics_indicators"
down_revision: Union[str, Sequence[str], None] = "0003_atlas_core_territories_geo"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        -- 1. Catálogo Formal de Indicadores (Atlas Analytics)
        CREATE TABLE IF NOT EXISTS atlas.indicators (
            indicator_id         TEXT PRIMARY KEY,
            name                 TEXT NOT NULL,
            description          TEXT,
            domain               TEXT NOT NULL,
            unit                 TEXT NOT NULL,
            formula              TEXT NOT NULL,
            aggregation_method   TEXT NOT NULL DEFAULT 'ratio',
            dimensions           TEXT[] NOT NULL DEFAULT '{}',
            sources              TEXT[] NOT NULL DEFAULT '{}',
            datasets             TEXT[] NOT NULL DEFAULT '{}',
            methodology_version  TEXT NOT NULL DEFAULT '1.0',
            null_semantics       TEXT NOT NULL DEFAULT 'NULL indica ausência de dado; nunca equivale a zero.',
            limitations          JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        -- 2. Valores e Séries Históricas de Indicadores (NULL preservado != 0)
        CREATE TABLE IF NOT EXISTS atlas.indicator_values (
            value_id             UUID PRIMARY KEY,
            indicator_id         TEXT NOT NULL REFERENCES atlas.indicators (indicator_id) ON UPDATE CASCADE ON DELETE CASCADE,
            territory_id         TEXT NOT NULL,
            ibge_code            VARCHAR(15) NOT NULL,
            version_id           UUID REFERENCES atlas_meta.dataset_versions (version_id) ON DELETE SET NULL,
            reference_period     TEXT NOT NULL,
            value                DOUBLE PRECISION,
            unit                 TEXT NOT NULL,
            methodology_version  TEXT NOT NULL DEFAULT '1.0',
            rank_in_state        INTEGER,
            percentile_in_state  NUMERIC(5, 2),
            metadata             JSONB NOT NULL DEFAULT '{}'::jsonb,
            computed_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (indicator_id, territory_id, reference_period, methodology_version)
        );

        CREATE INDEX IF NOT EXISTS idx_indicator_values_ind_period
            ON atlas.indicator_values (indicator_id, reference_period);
        CREATE INDEX IF NOT EXISTS idx_indicator_values_territory
            ON atlas.indicator_values (territory_id);
        CREATE INDEX IF NOT EXISTS idx_indicator_values_ibge
            ON atlas.indicator_values (ibge_code);

        -- 3. Registro de Análises Reproduzíveis e Cruzamentos (Proveniência Nível 3)
        CREATE TABLE IF NOT EXISTS atlas.analyses (
            analysis_id          UUID PRIMARY KEY,
            analysis_type        TEXT NOT NULL,
            title                TEXT NOT NULL,
            methodology_version  TEXT NOT NULL DEFAULT '1.0',
            parameters           JSONB NOT NULL DEFAULT '{}'::jsonb,
            summary              JSONB NOT NULL DEFAULT '{}'::jsonb,
            limitations          JSONB NOT NULL DEFAULT '[]'::jsonb,
            correlation_id       TEXT,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS atlas.analysis_inputs (
            analysis_id          UUID NOT NULL REFERENCES atlas.analyses (analysis_id) ON DELETE CASCADE,
            asset_id             UUID NOT NULL REFERENCES atlas_meta.data_assets (asset_id) ON DELETE CASCADE,
            role                 TEXT NOT NULL DEFAULT 'input',
            PRIMARY KEY (analysis_id, asset_id)
        );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS atlas.analysis_inputs;
        DROP TABLE IF EXISTS atlas.analyses;
        DROP TABLE IF EXISTS atlas.indicator_values;
        DROP TABLE IF EXISTS atlas.indicators;
        """
    )
