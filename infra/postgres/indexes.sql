-- ============================================================
-- RootL Atlas — Índices Espaciais e de Performance
-- PostgreSQL 16 + PostGIS 3.4
-- ============================================================
-- Este arquivo é executado APÓS init.sql (ordem: 02_indexes.sql)
-- Deve ser idempotente (IF NOT EXISTS onde disponível)
-- ============================================================

SET search_path TO atlas, public;

-- ────────────────────────────────────────────────────────────
-- ÍNDICES ESPACIAIS GiST — Municipios
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_municipios_geom
    ON atlas.municipios_mt USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_municipios_centroide
    ON atlas.municipios_mt USING GIST (centroide);

CREATE INDEX IF NOT EXISTS idx_municipios_cd
    ON atlas.municipios_mt (cd_municipio);

CREATE INDEX IF NOT EXISTS idx_municipios_nm_trgm
    ON atlas.municipios_mt USING GIN (nm_municipio_ascii gin_trgm_ops);

-- ────────────────────────────────────────────────────────────
-- ÍNDICES ESPACIAIS GiST — Setores Censitários
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_setores_geom
    ON atlas.setores_censitarios USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_setores_centroide
    ON atlas.setores_censitarios USING GIST (centroide);

CREATE INDEX IF NOT EXISTS idx_setores_cd_setor
    ON atlas.setores_censitarios (cd_setor);

CREATE INDEX IF NOT EXISTS idx_setores_cd_municipio
    ON atlas.setores_censitarios (cd_municipio);

-- Índice parcial: apenas setores urbanos (consultas mais frequentes)
CREATE INDEX IF NOT EXISTS idx_setores_urbanos_geom
    ON atlas.setores_censitarios USING GIST (geom)
    WHERE tipo_setor = 1;

-- ────────────────────────────────────────────────────────────
-- ÍNDICES ESPACIAIS GiST — Escolas
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_escolas_geom
    ON atlas.escolas USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_escolas_co_entidade
    ON atlas.escolas (co_entidade);

CREATE INDEX IF NOT EXISTS idx_escolas_co_municipio
    ON atlas.escolas (co_municipio);

CREATE INDEX IF NOT EXISTS idx_escolas_dependencia
    ON atlas.escolas (tp_dependencia);

-- Índice parcial: escolas em atividade (casos de uso mais comuns)
CREATE INDEX IF NOT EXISTS idx_escolas_ativas_geom
    ON atlas.escolas USING GIST (geom)
    WHERE tp_situacao_funcionamento = 1;

-- Busca por nome
CREATE INDEX IF NOT EXISTS idx_escolas_nome_trgm
    ON atlas.escolas USING GIN (no_entidade gin_trgm_ops);

-- ────────────────────────────────────────────────────────────
-- ÍNDICES ESPACIAIS GiST — Estabelecimentos de Saúde
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_saude_geom
    ON atlas.estabelecimentos_saude USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_saude_co_cnes
    ON atlas.estabelecimentos_saude (co_cnes);

CREATE INDEX IF NOT EXISTS idx_saude_co_municipio
    ON atlas.estabelecimentos_saude (co_municipio);

CREATE INDEX IF NOT EXISTS idx_saude_tp_unidade
    ON atlas.estabelecimentos_saude (tp_unidade);

-- ────────────────────────────────────────────────────────────
-- ÍNDICES — Malha Viária
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_viaria_geom
    ON atlas.malha_viaria_osm USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_viaria_highway
    ON atlas.malha_viaria_osm (highway);

-- ────────────────────────────────────────────────────────────
-- ÍNDICES — Ocorrências de Segurança
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_sinesp_co_municipio_ano
    ON atlas.ocorrencias_seguranca (co_municipio, ano, mes);

CREATE INDEX IF NOT EXISTS idx_sinesp_tipo_crime
    ON atlas.ocorrencias_seguranca (tipo_crime);

-- ────────────────────────────────────────────────────────────
-- ÍNDICES — Acessibilidade
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_acessib_cd_setor
    ON atlas.acessibilidade_educacional (cd_setor);

CREATE INDEX IF NOT EXISTS idx_acessib_dist
    ON atlas.acessibilidade_educacional (distancia_eucl_km);

-- ────────────────────────────────────────────────────────────
-- ÍNDICES — Cobertura MapBiomas
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_mapbiomas_municipio_ano
    ON atlas.cobertura_solo_mapbiomas (co_municipio, ano);

-- ────────────────────────────────────────────────────────────
-- CLUSTER: reorganiza fisicamente setores pelo índice espacial
-- (executar manualmente após carga inicial — operação pesada)
-- CLUSTER atlas.setores_censitarios USING idx_setores_geom;
-- ────────────────────────────────────────────────────────────

-- ────────────────────────────────────────────────────────────
-- FUNÇÃO MVT: gera tile vetorial para uma camada
-- Usada pela API FastAPI para o endpoint /tiles/{z}/{x}/{y}
-- ────────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION atlas.get_mvt_setores(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile   BYTEA;
BEGIN
    -- Guard: setores só fazem sentido a partir do zoom 8
    IF p_z < 8 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'setores_censitarios', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            s.cd_setor,
            s.cd_municipio,
            s.nm_municipio,
            COALESCE(s.nm_bairro, s.nm_distrito, s.nm_tipo_setor) AS nm_bairro,
            s.nm_distrito,
            s.tipo_setor,
            s.nm_tipo_setor,
            s.pop_total,
            s.domicilios_total,
            s.domicilios_ocupados,
            s.pop_homens,
            s.pop_mulheres,
            s.area_km2::float8 AS area_km2,
            s.renda_media_domicilio::float8 AS renda_media_domicilio,
            COALESCE(a.distancia_eucl_km::float8, -1.0) AS dist_escola_km,
            COALESCE(a.dist_fund_eucl_km::float8, -1.0) AS dist_fund_km,
            a.qt_escolas_5km,
            a.qt_escolas_publicas_5km,
            a.pop_sem_acesso_proxy,
            s.fonte_id,
            TO_CHAR(s.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            s.url_origem,
            s.versao_processamento,
            -- Simplificação adaptativa ao zoom
            ST_AsMVTGeom(
                CASE
                    WHEN p_z < 10 THEN ST_Simplify(ST_Transform(s.geom, 3857), 20)
                    ELSE ST_Transform(s.geom, 3857)
                END,
                ST_TileEnvelope(p_z, p_x, p_y),
                4096,
                64,
                TRUE
            ) AS geom_mvt
        FROM atlas.setores_censitarios s
        LEFT JOIN atlas.acessibilidade_educacional a ON a.cd_setor = s.cd_setor
        WHERE s.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

CREATE OR REPLACE FUNCTION atlas.get_mvt_escolas(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    -- Escolas: renderiza a partir do zoom 8
    IF p_z < 8 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'escolas', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            e.co_entidade,
            e.no_entidade,
            e.tp_dependencia,
            e.nm_dependencia,
            e.no_municipio,
            e.no_bairro,
            e.in_inf_creche,
            e.in_inf_pre_escola,
            e.in_fund_anos_iniciais,
            e.in_fund_anos_finais,
            e.in_medio_regular,
            e.in_medio_integrado,
            e.in_eja,
            e.qt_mat_bas,
            e.ano_censo,
            e.fonte_id,
            TO_CHAR(e.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            e.url_origem,
            e.versao_processamento,
            ST_AsMVTGeom(
                ST_Transform(e.geom, 3857),
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.escolas e
        WHERE e.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
          AND e.tp_situacao_funcionamento = 1  -- apenas em atividade
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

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
            ROUND((m.populacao_2022 / NULLIF(m.area_km2, 0))::numeric, 2)::float8 AS densidade_demografica,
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
            (SELECT COUNT(*) FROM atlas.setores_censitarios s WHERE s.cd_municipio = m.cd_municipio)::int AS qt_setores,
            (SELECT COUNT(*) FROM atlas.escolas e WHERE e.co_municipio = m.cd_municipio)::int AS qt_escolas,
            (SELECT COUNT(*) FROM atlas.estabelecimentos_saude es WHERE es.co_municipio = m.cd_municipio)::int AS qt_estabelecimentos_saude,
            (SELECT COALESCE(SUM(s.domicilios_total), 0) FROM atlas.setores_censitarios s WHERE s.cd_municipio = m.cd_municipio)::int AS domicilios_total,
            m.fonte_id,
            TO_CHAR(m.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            m.url_origem,
            m.versao_processamento,
            ST_AsMVTGeom(
                -- Simplificação mais agressiva em zooms baixos
                CASE
                    WHEN p_z < 7 THEN ST_Simplify(ST_Transform(m.geom, 3857), 100)
                    WHEN p_z < 9 THEN ST_Simplify(ST_Transform(m.geom, 3857), 50)
                    ELSE ST_Transform(m.geom, 3857)
                END,
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.municipios_mt m
        WHERE m.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

CREATE OR REPLACE FUNCTION atlas.get_mvt_saude(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    IF p_z < 8 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'saude', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            es.co_cnes,
            es.no_fantasia,
            es.no_razao_social,
            es.tp_unidade,
            es.nm_tp_unidade,
            es.tp_gestao,
            es.qt_leitos_sus,
            es.qt_leitos_total,
            es.no_municipio,
            es.fonte_id,
            TO_CHAR(es.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            es.url_origem,
            es.versao_processamento,
            ST_AsMVTGeom(
                ST_Transform(es.geom, 3857),
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.estabelecimentos_saude es
        WHERE es.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

CREATE OR REPLACE FUNCTION atlas.get_mvt_malha_viaria(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    IF p_z < 5 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'malha_viaria', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            v.osm_id,
            v.highway,
            v.name,
            v.oneway,
            v.maxspeed,
            v.surface,
            'osm_mt_pbf'::text AS fonte_id,
            'https://download.geofabrik.de/south-america/brazil/centro-oeste-latest.osm.pbf'::text AS url_origem,
            'OpenStreetMap contributors (ODbL 1.0)'::text AS versao_processamento,
            ST_AsMVTGeom(
                ST_Transform(v.geom, 3857),
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.malha_viaria_osm v
        WHERE v.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
          AND (
              -- Zoom 11+: todas as vias
              p_z >= 11
              -- Zoom 8 a 10: rodovias, arteriais e coletoras (secundárias e terciárias)
              OR (p_z >= 8 AND v.highway IN ('motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'motorway_link', 'trunk_link', 'primary_link', 'secondary_link', 'tertiary_link'))
              -- Zoom 5 a 7: rodovias principais federais e estaduais
              OR (p_z >= 5 AND v.highway IN ('motorway', 'trunk', 'primary', 'secondary', 'motorway_link', 'trunk_link', 'primary_link'))
          )
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

-- ────────────────────────────────────────────────────────────
-- ÍNDICES — Focos de Queimadas (INPE)
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_focos_geom
    ON atlas.focos_queimadas USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_focos_co_mun_ano_mes
    ON atlas.focos_queimadas (co_municipio, ano, mes);

CREATE INDEX IF NOT EXISTS idx_focos_ano_mes
    ON atlas.focos_queimadas (ano, mes);

CREATE INDEX IF NOT EXISTS idx_focos_bioma
    ON atlas.focos_queimadas (bioma);

CREATE INDEX IF NOT EXISTS idx_focos_is_ref
    ON atlas.focos_queimadas (is_referencia);

CREATE INDEX IF NOT EXISTS idx_focos_satelite
    ON atlas.focos_queimadas (satelite);

CREATE INDEX IF NOT EXISTS idx_focos_data_hora
    ON atlas.focos_queimadas (data_hora_gmt);

-- ────────────────────────────────────────────────────────────
-- FUNÇÃO MVT: get_mvt_queimadas
-- Gera mosaico vetorial de focos de queimadas para MapLibre
-- ────────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION atlas.get_mvt_queimadas(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    IF p_z < 5 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'queimadas', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            f.id,
            to_char(f.data_hora_gmt, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_hora_gmt,
            f.ano,
            f.mes,
            f.dia,
            f.satelite,
            f.is_referencia,
            f.municipio,
            f.co_municipio,
            f.bioma,
            f.numero_dias_sem_chuva,
            f.precipitacao::float8 AS precipitacao,
            f.risco_fogo::float8 AS risco_fogo,
            f.frp::float8 AS frp,
            f.fonte_id,
            TO_CHAR(f.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            f.url_origem,
            'bdqueimadas_v1'::text AS versao_processamento,
            ST_AsMVTGeom(
                ST_Transform(f.geom, 3857),
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.focos_queimadas f
        WHERE f.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
          -- Em zooms menores que 8, priorizar satélite de referência ou focos de alta intensidade (FRP >= 30)
          AND (p_z >= 8 OR f.is_referencia = TRUE OR f.frp >= 30.0)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

-- ────────────────────────────────────────────────────────────
-- ÍNDICES & MVT — Assentamentos Rurais (INTERMAT-MT)
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_assentamentos_geom
    ON atlas.assentamentos_rurais USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_assentamentos_centroide
    ON atlas.assentamentos_rurais USING GIST (centroide);

CREATE INDEX IF NOT EXISTS idx_assentamentos_co_municipio
    ON atlas.assentamentos_rurais (co_municipio);

CREATE INDEX IF NOT EXISTS idx_assentamentos_nm_trgm
    ON atlas.assentamentos_rurais USING GIN (nm_assentamento gin_trgm_ops);

CREATE OR REPLACE FUNCTION atlas.get_mvt_assentamentos(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    IF p_z < 5 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'assentamentos', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            a.cd_sipra,
            a.nm_assentamento,
            a.co_municipio,
            a.nm_municipio,
            a.modalidade,
            a.capacidade_familias,
            a.area_oficial_ha::float8 AS area_oficial_ha,
            a.area_km2::float8 AS area_km2,
            a.ato_legal,
            a.data_ato,
            a.linha_credito,
            a.fonte_id,
            TO_CHAR(a.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            a.url_origem,
            a.versao_processamento,
            ST_AsMVTGeom(
                CASE
                    WHEN p_z < 8 THEN ST_Simplify(ST_Transform(a.geom, 3857), 40)
                    ELSE ST_Transform(a.geom, 3857)
                END,
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.assentamentos_rurais a
        WHERE a.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

-- ────────────────────────────────────────────────────────────
-- ÍNDICES & MVT — Áreas de Uso Restrito (SEMA-MT)
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_areas_restritas_geom
    ON atlas.areas_uso_restrito USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_areas_restritas_centroide
    ON atlas.areas_uso_restrito USING GIST (centroide);

CREATE INDEX IF NOT EXISTS idx_areas_restritas_co_municipio
    ON atlas.areas_uso_restrito (co_municipio);

CREATE INDEX IF NOT EXISTS idx_areas_restritas_categoria
    ON atlas.areas_uso_restrito (categoria);

CREATE INDEX IF NOT EXISTS idx_areas_restritas_nm_trgm
    ON atlas.areas_uso_restrito USING GIN (nm_area gin_trgm_ops);

CREATE OR REPLACE FUNCTION atlas.get_mvt_areas_uso_restrito(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    IF p_z < 4 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'areas_uso_restrito', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            r.codigo_aru,
            r.nm_area,
            r.categoria,
            r.jurisdicao,
            r.origem,
            r.ato_legal,
            r.co_municipio,
            r.nm_municipio,
            r.area_oficial_ha::float8 AS area_oficial_ha,
            r.area_calculada_ha::float8 AS area_calculada_ha,
            r.area_km2::float8 AS area_km2,
            r.fonte_id,
            TO_CHAR(r.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            r.url_origem,
            r.versao_processamento,
            ST_AsMVTGeom(
                CASE
                    WHEN p_z < 7 THEN ST_Simplify(ST_Transform(r.geom, 3857), 80)
                    WHEN p_z < 9 THEN ST_Simplify(ST_Transform(r.geom, 3857), 30)
                    ELSE ST_Transform(r.geom, 3857)
                END,
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.areas_uso_restrito r
        WHERE r.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

-- ────────────────────────────────────────────────────────────
-- ÍNDICES & MVT — Favelas e Comunidades Urbanas (Censo 2022)
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_favelas_geom
    ON atlas.favelas_comunidades_urbanas USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_favelas_centroide
    ON atlas.favelas_comunidades_urbanas USING GIST (centroide);

CREATE INDEX IF NOT EXISTS idx_favelas_co_municipio
    ON atlas.favelas_comunidades_urbanas (co_municipio);

CREATE INDEX IF NOT EXISTS idx_favelas_nm_trgm
    ON atlas.favelas_comunidades_urbanas USING GIN (nm_fcu gin_trgm_ops);

CREATE OR REPLACE FUNCTION atlas.get_mvt_favelas(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    IF p_z < 7 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'favelas', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            f.cd_fcu,
            f.nm_fcu,
            f.co_municipio,
            f.nm_municipio,
            f.sigla_uf,
            f.area_ha::float8 AS area_ha,
            f.area_km2::float8 AS area_km2,
            f.total_domicilios,
            f.total_pessoas,
            f.fonte_id,
            TO_CHAR(f.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            f.url_origem,
            f.versao_processamento,
            ST_AsMVTGeom(
                CASE
                    WHEN p_z < 10 THEN ST_Simplify(ST_Transform(f.geom, 3857), 20)
                    ELSE ST_Transform(f.geom, 3857)
                END,
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.favelas_comunidades_urbanas f
        WHERE f.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

-- ────────────────────────────────────────────────────────────
-- ÍNDICES & MVT — Territórios Quilombolas (Censo 2022)
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_quilombolas_geom
    ON atlas.territorios_quilombolas USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_quilombolas_centroide
    ON atlas.territorios_quilombolas USING GIST (centroide);

CREATE INDEX IF NOT EXISTS idx_quilombolas_co_municipio
    ON atlas.territorios_quilombolas (co_municipio);

CREATE INDEX IF NOT EXISTS idx_quilombolas_nm_trgm
    ON atlas.territorios_quilombolas USING GIN (nm_comunidade gin_trgm_ops);

CREATE OR REPLACE FUNCTION atlas.get_mvt_quilombolas(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    IF p_z < 5 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'quilombolas', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            t.cd_tq,
            t.nm_comunidade,
            t.co_municipio,
            t.nm_municipio,
            t.status_delimitacao,
            t.sigla_uf,
            t.area_ha::float8 AS area_ha,
            t.area_km2::float8 AS area_km2,
            t.total_moradores,
            t.pop_quilombola,
            t.fonte_id,
            TO_CHAR(t.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            t.url_origem,
            t.versao_processamento,
            ST_AsMVTGeom(
                CASE
                    WHEN p_z < 8 THEN ST_Simplify(ST_Transform(t.geom, 3857), 40)
                    ELSE ST_Transform(t.geom, 3857)
                END,
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.territorios_quilombolas t
        WHERE t.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;

-- ────────────────────────────────────────────────────────────
-- ÍNDICES & MVT — Localidades e Sedes Municipais (IBGE 2022)
-- ────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_localidades_geom
    ON atlas.localidades_ibge USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_localidades_co_municipio
    ON atlas.localidades_ibge (co_municipio);

CREATE INDEX IF NOT EXISTS idx_localidades_categoria
    ON atlas.localidades_ibge (categoria);

CREATE INDEX IF NOT EXISTS idx_localidades_nm_trgm
    ON atlas.localidades_ibge USING GIN (nm_localidade gin_trgm_ops);

CREATE OR REPLACE FUNCTION atlas.get_mvt_localidades(
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
)
RETURNS BYTEA AS $$
DECLARE
    v_tile BYTEA;
BEGIN
    IF p_z < 6 THEN
        RETURN NULL;
    END IF;

    SELECT ST_AsMVT(q.*, 'localidades', 4096, 'geom_mvt')
    INTO v_tile
    FROM (
        SELECT
            l.cd_localidade,
            l.nm_localidade,
            l.categoria,
            l.subcategoria,
            l.co_municipio,
            l.nm_municipio,
            l.lat::float8 AS lat,
            l.lon::float8 AS lon,
            l.altitude_m::float8 AS altitude_m,
            l.fonte_id,
            TO_CHAR(l.data_extracao, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS data_extracao,
            l.url_origem,
            l.versao_processamento,
            ST_AsMVTGeom(
                ST_Transform(l.geom, 3857),
                ST_TileEnvelope(p_z, p_x, p_y),
                4096, 64, TRUE
            ) AS geom_mvt
        FROM atlas.localidades_ibge l
        WHERE l.geom && ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326)
    ) q
    WHERE q.geom_mvt IS NOT NULL;

    RETURN COALESCE(v_tile, ''::BYTEA);
END;
$$ LANGUAGE plpgsql STABLE PARALLEL SAFE;


