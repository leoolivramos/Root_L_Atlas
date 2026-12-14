"""Cria modelo territorial nacional (atlas.territories), resolução de entidades,
acessibilidade de saúde, métricas viárias municipais e view materializada MVT (Sprint 3 / EP-07 / EP-08).

Revision ID: 0003_atlas_core_territories_geo
Revises: 0002_atlas_meta_governance
Create Date: 2026-12-14
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0003_atlas_core_territories_geo"
down_revision: Union[str, Sequence[str], None] = "0002_atlas_meta_governance"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        -- 1. Dimensão Territorial Canônica Nacional (Atlas Core)
        CREATE TABLE IF NOT EXISTS atlas.territories (
            territory_id   TEXT PRIMARY KEY,
            ibge_code      VARCHAR(15) NOT NULL,
            name           TEXT NOT NULL,
            name_ascii     TEXT NOT NULL,
            type           TEXT NOT NULL
                CHECK (type IN ('country', 'state', 'municipality', 'district', 'census_sector', 'locality')),
            parent_id      TEXT REFERENCES atlas.territories (territory_id) ON DELETE SET NULL,
            state_code     VARCHAR(2),
            state_abbr     VARCHAR(2),
            area_km2       NUMERIC(14, 6),
            valid_from     DATE NOT NULL DEFAULT DATE '2022-01-01',
            valid_to       DATE,
            centroid       GEOMETRY(POINT, 4326),
            geom           GEOMETRY(GEOMETRY, 4326),
            metadata       JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (type, ibge_code, valid_from)
        );

        CREATE INDEX IF NOT EXISTS idx_territories_type ON atlas.territories (type);
        CREATE INDEX IF NOT EXISTS idx_territories_ibge_code ON atlas.territories (ibge_code);
        CREATE INDEX IF NOT EXISTS idx_territories_parent_id ON atlas.territories (parent_id);
        CREATE INDEX IF NOT EXISTS idx_territories_state_code ON atlas.territories (state_code);
        CREATE INDEX IF NOT EXISTS idx_territories_geom ON atlas.territories USING GIST (geom);
        CREATE INDEX IF NOT EXISTS idx_territories_centroid ON atlas.territories USING GIST (centroid);
        CREATE INDEX IF NOT EXISTS idx_territories_name_trgm
            ON atlas.territories USING GIN (name_ascii gin_trgm_ops);

        -- 2. Resolução Explícita de Identidade entre Fontes (nunca por nome implícito)
        CREATE TABLE IF NOT EXISTS atlas.entity_records (
            record_id      UUID PRIMARY KEY,
            dataset_id     TEXT NOT NULL,
            external_id    TEXT NOT NULL,
            entity_type    TEXT NOT NULL,
            display_name   TEXT,
            source_attrs   JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (dataset_id, entity_type, external_id)
        );

        CREATE TABLE IF NOT EXISTS atlas.entity_resolutions (
            resolution_id  UUID PRIMARY KEY,
            record_id      UUID NOT NULL REFERENCES atlas.entity_records (record_id) ON DELETE CASCADE,
            territory_id   TEXT NOT NULL REFERENCES atlas.territories (territory_id) ON DELETE CASCADE,
            method         TEXT NOT NULL
                CHECK (method IN (
                    'ibge_exact_code', 'inep_exact', 'cnes_exact',
                    'spatial_within', 'spatial_nearest', 'manual_review'
                )),
            confidence     NUMERIC(4, 3) NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
            notes          TEXT,
            resolved_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (record_id, territory_id)
        );

        CREATE INDEX IF NOT EXISTS idx_entity_records_type_ext
            ON atlas.entity_records (entity_type, external_id);
        CREATE INDEX IF NOT EXISTS idx_entity_resolutions_territory
            ON atlas.entity_resolutions (territory_id);

        -- 3. Acessibilidade Territorial — Saúde (CNES / DATASUS)
        CREATE TABLE IF NOT EXISTS atlas.acessibilidade_saude (
            id                          SERIAL PRIMARY KEY,
            cd_setor                    VARCHAR(15) NOT NULL UNIQUE,
            co_cnes_mais_proximo        VARCHAR(7),
            distancia_eucl_km           NUMERIC(8, 3),
            co_cnes_hospital_prox       VARCHAR(7),
            dist_hospital_eucl_km       NUMERIC(8, 3),
            qt_unidades_5km             SMALLINT DEFAULT 0,
            qt_unidades_10km            SMALLINT DEFAULT 0,
            qt_hospitais_10km           SMALLINT DEFAULT 0,
            leitos_sus_10km             INTEGER DEFAULT 0,
            pop_sem_acesso_proxy        INTEGER,
            metodo_calculo              TEXT NOT NULL DEFAULT 'distancia_euclidiana',
            nota_metodologica           TEXT NOT NULL DEFAULT
                'ESTIMATIVA: Distância euclidiana (linha reta) entre centróide do setor e estabelecimentos CNES. '
                'Não representa tempo real de deslocamento em rede viária.',
            data_calculo                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            versao_pipeline             TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_acessib_saude_setor ON atlas.acessibilidade_saude (cd_setor);
        CREATE INDEX IF NOT EXISTS idx_acessib_saude_dist ON atlas.acessibilidade_saude (distancia_eucl_km);

        -- 4. Métricas Viárias Municipais (OpenStreetMap — ODbL 1.0)
        CREATE TABLE IF NOT EXISTS atlas.metricas_viarias_municipais (
            co_municipio                VARCHAR(7) PRIMARY KEY,
            extensao_total_km           NUMERIC(12, 3) NOT NULL DEFAULT 0,
            extensao_rodovias_km        NUMERIC(12, 3) NOT NULL DEFAULT 0,
            extensao_urbana_km          NUMERIC(12, 3) NOT NULL DEFAULT 0,
            densidade_viaria_km_km2     NUMERIC(10, 4),
            qt_segmentos                INTEGER NOT NULL DEFAULT 0,
            atribuicao_licenca          TEXT NOT NULL DEFAULT '© OpenStreetMap contributors (ODbL 1.0)',
            data_calculo                TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        -- 5. View Materializada Municipal (elimina subqueries correlacionadas no MVT e Perfil)
        DROP MATERIALIZED VIEW IF EXISTS atlas.mv_municipality_summary;
        CREATE MATERIALIZED VIEW atlas.mv_municipality_summary AS
        SELECT
            m.cd_municipio,
            m.nm_municipio,
            m.cd_uf,
            m.sg_uf,
            m.area_km2,
            m.populacao_2022,
            ROUND((m.populacao_2022 / NULLIF(m.area_km2, 0))::numeric, 2)::float8 AS densidade_demografica,
            COALESCE(s_agg.qt_setores, 0)::int AS qt_setores,
            COALESCE(s_agg.domicilios_total, 0)::int AS domicilios_total,
            COALESCE(e_agg.qt_escolas_total, 0)::int AS qt_escolas_total,
            COALESCE(e_agg.qt_escolas_publicas, 0)::int AS qt_escolas_publicas,
            COALESCE(e_agg.qt_matriculas_basicas, 0)::int AS qt_matriculas_basicas,
            COALESCE(h_agg.qt_estabelecimentos_saude, 0)::int AS qt_estabelecimentos_saude,
            COALESCE(h_agg.qt_hospitais, 0)::int AS qt_hospitais,
            COALESCE(h_agg.qt_leitos_total, 0)::int AS qt_leitos_total,
            COALESCE(h_agg.qt_leitos_sus, 0)::int AS qt_leitos_sus,
            COALESCE(v.extensao_total_km, 0)::float8 AS extensao_viaria_km,
            v.densidade_viaria_km_km2::float8 AS densidade_viaria_km_km2
        FROM atlas.municipios_mt m
        LEFT JOIN (
            SELECT cd_municipio,
                   COUNT(*) AS qt_setores,
                   COALESCE(SUM(domicilios_total), 0) AS domicilios_total
            FROM atlas.setores_censitarios
            GROUP BY cd_municipio
        ) s_agg ON s_agg.cd_municipio = m.cd_municipio
        LEFT JOIN (
            SELECT co_municipio,
                   COUNT(*) FILTER (WHERE tp_situacao_funcionamento = 1) AS qt_escolas_total,
                   COUNT(*) FILTER (WHERE tp_situacao_funcionamento = 1 AND tp_dependencia IN (1, 2, 3)) AS qt_escolas_publicas,
                   COALESCE(SUM(qt_mat_bas) FILTER (WHERE tp_situacao_funcionamento = 1), 0) AS qt_matriculas_basicas
            FROM atlas.escolas
            GROUP BY co_municipio
        ) e_agg ON e_agg.co_municipio = m.cd_municipio
        LEFT JOIN (
            SELECT co_municipio,
                   COUNT(*) AS qt_estabelecimentos_saude,
                   COUNT(*) FILTER (WHERE COALESCE(qt_leitos_total, 0) > 0) AS qt_hospitais,
                   COALESCE(SUM(qt_leitos_total), 0) AS qt_leitos_total,
                   COALESCE(SUM(qt_leitos_sus), 0) AS qt_leitos_sus
            FROM atlas.estabelecimentos_saude
            GROUP BY co_municipio
        ) h_agg ON h_agg.co_municipio = m.cd_municipio
        LEFT JOIN atlas.metricas_viarias_municipais v ON v.co_municipio = m.cd_municipio;

        CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_municipality_summary_cd
            ON atlas.mv_municipality_summary (cd_municipio);

        -- 6. Otimização da função MVT de municípios usando a view materializada (ADR-003 / RNF-005)
        CREATE OR REPLACE FUNCTION atlas.get_mvt_municipios(
            p_z INTEGER,
            p_x INTEGER,
            p_y INTEGER
        )
        RETURNS BYTEA AS $$
        DECLARE
            v_tile BYTEA;
        BEGIN
            SELECT ST_AsMVT(q.*, 'municipios', 4096, 'geom_mvt')
            INTO v_tile
            FROM (
                SELECT
                    m.cd_municipio,
                    m.nm_municipio,
                    m.area_km2::float8 AS area_km2,
                    m.populacao_2022,
                    COALESCE(mv.densidade_demografica, ROUND((m.populacao_2022 / NULLIF(m.area_km2, 0))::numeric, 2)::float8) AS densidade_demografica,
                    m.ano_pib,
                    m.pib_total_mil_reais::float8 AS pib_total_mil_reais,
                    m.pib_per_capita::float8 AS pib_per_capita,
                    m.va_agropecuaria_mil_reais::float8 AS va_agropecuaria_mil_reais,
                    m.va_industria_mil_reais::float8 AS va_industria_mil_reais,
                    m.va_servicos_mil_reais::float8 AS va_servicos_mil_reais,
                    m.regiao_metropolitana,
                    m.atividade_principal,
                    m.rendimento_medio_responsavel::float8 AS rendimento_medio_responsavel,
                    m.producao_soja_ton::float8 AS producao_soja_ton,
                    m.producao_milho_ton::float8 AS producao_milho_ton,
                    m.efetivo_bovinos_cabecas,
                    COALESCE(mv.qt_setores, 0) AS qt_setores,
                    COALESCE(mv.qt_escolas_total, 0) AS qt_escolas,
                    COALESCE(mv.qt_estabelecimentos_saude, 0) AS qt_estabelecimentos_saude,
                    COALESCE(mv.domicilios_total, 0) AS domicilios_total,
                    COALESCE(mv.qt_leitos_sus, 0) AS qt_leitos_sus,
                    COALESCE(mv.extensao_viaria_km, 0.0) AS extensao_viaria_km,
                    m.fonte_id,
                    TO_CHAR(m.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
                    m.url_origem,
                    m.versao_processamento,
                    ST_AsMVTGeom(
                        CASE
                            WHEN p_z < 7 THEN ST_Simplify(ST_Transform(m.geom, 3857), 100)
                            WHEN p_z < 9 THEN ST_Simplify(ST_Transform(m.geom, 3857), 50)
                            ELSE ST_Transform(m.geom, 3857)
                        END,
                        ST_TileEnvelope(p_z, p_x, p_y),
                        4096, 64, TRUE
                    ) AS geom_mvt
                FROM atlas.municipios_mt m
                LEFT JOIN atlas.mv_municipality_summary mv ON mv.cd_municipio = m.cd_municipio
                WHERE m.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
            ) q
            WHERE q.geom_mvt IS NOT NULL;

            RETURN COALESCE(v_tile, ''::BYTEA);
        END;
        $$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

        -- 7. Função idempotente para sincronizar tabelas legadas -> atlas.territories
        CREATE OR REPLACE FUNCTION atlas.sync_territories_from_legacy()
        RETURNS INTEGER AS $$
        DECLARE
            v_count INTEGER := 0;
        BEGIN
            -- País (Brasil)
            INSERT INTO atlas.territories (territory_id, ibge_code, name, name_ascii, type, state_code, state_abbr)
            VALUES ('country:BR', 'BR', 'Brasil', 'Brasil', 'country', NULL, NULL)
            ON CONFLICT (territory_id) DO NOTHING;

            -- Estados presentes em municipios_mt
            INSERT INTO atlas.territories (
                territory_id, ibge_code, name, name_ascii, type, parent_id, state_code, state_abbr, area_km2
            )
            SELECT
                'state:' || m.cd_uf,
                m.cd_uf,
                MAX(m.nm_uf),
                unaccent(MAX(m.nm_uf)),
                'state',
                'country:BR',
                m.cd_uf,
                MAX(m.sg_uf),
                SUM(m.area_km2)
            FROM atlas.municipios_mt m
            GROUP BY m.cd_uf
            ON CONFLICT (territory_id) DO UPDATE SET
                name = EXCLUDED.name,
                area_km2 = EXCLUDED.area_km2,
                updated_at = NOW();

            -- Municípios
            INSERT INTO atlas.territories (
                territory_id, ibge_code, name, name_ascii, type, parent_id,
                state_code, state_abbr, area_km2, centroid, geom, metadata
            )
            SELECT
                'municipality:' || m.cd_municipio,
                m.cd_municipio,
                m.nm_municipio,
                COALESCE(m.nm_municipio_ascii, unaccent(m.nm_municipio)),
                'municipality',
                'state:' || m.cd_uf,
                m.cd_uf,
                m.sg_uf,
                m.area_km2,
                m.centroide,
                m.geom,
                jsonb_build_object(
                    'populacao_2022', m.populacao_2022,
                    'regiao_metropolitana', m.regiao_metropolitana
                )
            FROM atlas.municipios_mt m
            ON CONFLICT (territory_id) DO UPDATE SET
                name = EXCLUDED.name,
                area_km2 = EXCLUDED.area_km2,
                centroid = EXCLUDED.centroid,
                geom = EXCLUDED.geom,
                metadata = EXCLUDED.metadata,
                updated_at = NOW();

            -- Setores Censitários
            INSERT INTO atlas.territories (
                territory_id, ibge_code, name, name_ascii, type, parent_id,
                state_code, state_abbr, area_km2, centroid, geom, metadata
            )
            SELECT
                'census_sector:' || s.cd_setor,
                s.cd_setor,
                COALESCE(s.nm_bairro, s.nm_distrito, 'Setor ' || s.cd_setor),
                unaccent(COALESCE(s.nm_bairro, s.nm_distrito, 'Setor ' || s.cd_setor)),
                'census_sector',
                'municipality:' || s.cd_municipio,
                s.cd_uf,
                s.sg_uf,
                s.area_km2,
                s.centroide,
                s.geom,
                jsonb_build_object(
                    'tipo_setor', s.tipo_setor,
                    'pop_total', s.pop_total,
                    'domicilios_total', s.domicilios_total
                )
            FROM atlas.setores_censitarios s
            ON CONFLICT (territory_id) DO UPDATE SET
                area_km2 = EXCLUDED.area_km2,
                centroid = EXCLUDED.centroid,
                geom = EXCLUDED.geom,
                metadata = EXCLUDED.metadata,
                updated_at = NOW();

            SELECT COUNT(*) INTO v_count FROM atlas.territories;
            RETURN v_count;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS atlas.sync_territories_from_legacy();
        DROP MATERIALIZED VIEW IF EXISTS atlas.mv_municipality_summary;
        DROP TABLE IF EXISTS atlas.metricas_viarias_municipais;
        DROP TABLE IF EXISTS atlas.acessibilidade_saude;
        DROP TABLE IF EXISTS atlas.entity_resolutions;
        DROP TABLE IF EXISTS atlas.entity_records;
        DROP TABLE IF EXISTS atlas.territories;
        """
    )
