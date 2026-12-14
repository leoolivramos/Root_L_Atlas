"""Cria tabelas fundacionais de governança, catálogo e proveniência em atlas_meta (ADR-006).

Revision ID: 0002_atlas_meta_governance
Revises: 0001_baseline_atlas
Create Date: 2026-12-14
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0002_atlas_meta_governance"
down_revision: Union[str, Sequence[str], None] = "0001_baseline_atlas"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE SCHEMA IF NOT EXISTS atlas_meta;

        -- 1. Catálogo de Fontes Institucionais (Atlas Connect)
        CREATE TABLE IF NOT EXISTS atlas_meta.sources (
            source_id            TEXT PRIMARY KEY,
            name                 TEXT NOT NULL,
            institution          TEXT NOT NULL,
            description          TEXT,
            access_url           TEXT NOT NULL,
            documentation_url    TEXT,
            available_formats    TEXT[] NOT NULL DEFAULT '{}',
            update_frequency     TEXT,
            geographic_coverage  TEXT NOT NULL DEFAULT 'BR',
            temporal_coverage    TEXT,
            license              TEXT NOT NULL,
            usage_restrictions   TEXT,
            technical_owner      TEXT,
            connector_name       TEXT,
            operational_status   TEXT NOT NULL DEFAULT 'active'
                CHECK (operational_status IN ('active', 'degraded', 'planned', 'disabled_synthetic', 'deprecated')),
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        -- 2. Catálogo de Datasets (Atlas Connect)
        CREATE TABLE IF NOT EXISTS atlas_meta.datasets (
            dataset_id           TEXT PRIMARY KEY,
            source_id            TEXT NOT NULL REFERENCES atlas_meta.sources (source_id) ON UPDATE CASCADE,
            name                 TEXT NOT NULL,
            domain               TEXT NOT NULL,
            description          TEXT,
            spatial_resolution   TEXT,
            geometry_type        TEXT,
            crs                  TEXT DEFAULT 'EPSG:4326',
            schema_version       TEXT NOT NULL DEFAULT '1.0',
            contract_path        TEXT,
            incremental_strategy TEXT NOT NULL DEFAULT 'checksum',
            operational_status   TEXT NOT NULL DEFAULT 'active'
                CHECK (operational_status IN ('active', 'planned', 'disabled_synthetic', 'deprecated')),
            limitations          JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        -- 3. Versões de Datasets (Modelo Temporal: referência vs publicação vs extração)
        CREATE TABLE IF NOT EXISTS atlas_meta.dataset_versions (
            version_id           UUID PRIMARY KEY,
            dataset_id           TEXT NOT NULL REFERENCES atlas_meta.datasets (dataset_id) ON UPDATE CASCADE,
            source_version       TEXT NOT NULL,
            reference_period     TEXT NOT NULL,
            published_at         TIMESTAMPTZ,
            extracted_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            schema_version       TEXT NOT NULL DEFAULT '1.0',
            checksum_sha256      TEXT,
            notes                TEXT,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (dataset_id, source_version, reference_period)
        );

        -- 4. Execuções de Ingestão (Atlas Ingestion)
        CREATE TABLE IF NOT EXISTS atlas_meta.ingestion_runs (
            run_id               UUID PRIMARY KEY,
            dataset_id           TEXT NOT NULL REFERENCES atlas_meta.datasets (dataset_id) ON UPDATE CASCADE,
            version_id           UUID REFERENCES atlas_meta.dataset_versions (version_id) ON DELETE SET NULL,
            run_type             TEXT NOT NULL DEFAULT 'new_extraction'
                CHECK (run_type IN ('new_extraction', 'new_source_version', 'reprocess', 'incremental', 'recovery')),
            status               TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'RUNNING', 'VALIDATING', 'TRANSFORMING', 'COMPLETED', 'FAILED', 'CANCELLED')),
            correlation_id       TEXT,
            started_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            finished_at          TIMESTAMPTZ,
            records_received     BIGINT,
            records_valid        BIGINT,
            records_rejected     BIGINT,
            sha256               TEXT,
            source_version       TEXT,
            code_version         TEXT,
            parameters           JSONB NOT NULL DEFAULT '{}'::jsonb,
            error_message        TEXT
        );

        -- 5. Ativos de Dados no Lakehouse (Bronze / Silver / Gold / Quarantine)
        CREATE TABLE IF NOT EXISTS atlas_meta.data_assets (
            asset_id             UUID PRIMARY KEY,
            run_id               UUID NOT NULL REFERENCES atlas_meta.ingestion_runs (run_id) ON DELETE CASCADE,
            dataset_id           TEXT NOT NULL REFERENCES atlas_meta.datasets (dataset_id) ON UPDATE CASCADE,
            layer                TEXT NOT NULL CHECK (layer IN ('bronze', 'silver', 'gold', 'quarantine')),
            object_uri           TEXT NOT NULL,
            file_format          TEXT NOT NULL,
            sha256               TEXT NOT NULL,
            size_bytes           BIGINT NOT NULL DEFAULT 0,
            row_count            BIGINT,
            schema_version       TEXT NOT NULL DEFAULT '1.0',
            crs                  TEXT,
            metadata             JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        -- 6. Relatórios de Qualidade por Execução (Atlas Transform / Governance)
        CREATE TABLE IF NOT EXISTS atlas_meta.quality_reports (
            report_id                UUID PRIMARY KEY,
            run_id                   UUID NOT NULL REFERENCES atlas_meta.ingestion_runs (run_id) ON DELETE CASCADE,
            dataset_id               TEXT NOT NULL REFERENCES atlas_meta.datasets (dataset_id) ON UPDATE CASCADE,
            layer                    TEXT NOT NULL CHECK (layer IN ('bronze', 'silver', 'gold')),
            passed                   BOOLEAN NOT NULL,
            total_records            BIGINT NOT NULL DEFAULT 0,
            valid_records            BIGINT NOT NULL DEFAULT 0,
            rejected_records         BIGINT NOT NULL DEFAULT 0,
            duplicate_rate           NUMERIC(6, 4),
            completeness_rate        NUMERIC(6, 4),
            referential_consistency  NUMERIC(6, 4),
            geometric_validity_rate  NUMERIC(6, 4),
            quarantine_uri           TEXT,
            checks                   JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at               TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS idx_datasets_source_id ON atlas_meta.datasets (source_id);
        CREATE INDEX IF NOT EXISTS idx_datasets_domain ON atlas_meta.datasets (domain);
        CREATE INDEX IF NOT EXISTS idx_ingestion_runs_dataset_started
            ON atlas_meta.ingestion_runs (dataset_id, started_at DESC);
        CREATE INDEX IF NOT EXISTS idx_ingestion_runs_status ON atlas_meta.ingestion_runs (status);
        CREATE INDEX IF NOT EXISTS idx_data_assets_run_layer ON atlas_meta.data_assets (run_id, layer);
        CREATE INDEX IF NOT EXISTS idx_data_assets_dataset_layer ON atlas_meta.data_assets (dataset_id, layer);
        CREATE INDEX IF NOT EXISTS idx_quality_reports_dataset_created
            ON atlas_meta.quality_reports (dataset_id, created_at DESC);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS atlas_meta.quality_reports;
        DROP TABLE IF EXISTS atlas_meta.data_assets;
        DROP TABLE IF EXISTS atlas_meta.ingestion_runs;
        DROP TABLE IF EXISTS atlas_meta.dataset_versions;
        DROP TABLE IF EXISTS atlas_meta.datasets;
        DROP TABLE IF EXISTS atlas_meta.sources;
        """
    )
