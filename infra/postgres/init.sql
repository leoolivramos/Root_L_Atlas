-- ============================================================
-- RootL Atlas — Inicialização do Banco de Dados
-- PostgreSQL 16 + PostGIS 3.4
-- ============================================================

-- Extensões fundamentais
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS postgis_topology;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm; -- busca textual fuzzy

-- Schema principal
CREATE SCHEMA IF NOT EXISTS atlas;
SET search_path TO atlas, public;

-- ============================================================
-- TABELA: municipios_mt
-- Municípios do estado de Mato Grosso
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.municipios_mt (
    id                  SERIAL PRIMARY KEY,
    cd_municipio        VARCHAR(7)  NOT NULL UNIQUE,  -- Código IBGE 7 dígitos
    nm_municipio        TEXT        NOT NULL,
    nm_municipio_ascii  TEXT        NOT NULL,          -- Sem acentos, para busca
    cd_uf               VARCHAR(2)  NOT NULL DEFAULT '51',
    nm_uf               TEXT        NOT NULL DEFAULT 'Mato Grosso',
    sg_uf               VARCHAR(2)  NOT NULL DEFAULT 'MT',
    area_km2            NUMERIC(12, 4),
    populacao_2022      INTEGER,
    -- Indicadores Econômicos Cruzados (SEPLAG-MT / IBGE PIB dos Municípios)
    ano_pib                             SMALLINT,
    pib_total_mil_reais                 NUMERIC(16, 2),
    pib_per_capita                      NUMERIC(14, 2),
    va_agropecuaria_mil_reais           NUMERIC(16, 2),
    va_industria_mil_reais              NUMERIC(16, 2),
    va_servicos_mil_reais               NUMERIC(16, 2),
    va_administracao_publica_mil_reais  NUMERIC(16, 2),
    impostos_liquidos_mil_reais         NUMERIC(16, 2),
    regiao_metropolitana                TEXT,
    atividade_principal                 TEXT,
    centroide           GEOMETRY(POINT, 4326),
    geom                GEOMETRY(MULTIPOLYGON, 4326) NOT NULL,
    -- Linhagem
    fonte_id            TEXT        NOT NULL DEFAULT 'ibge_censo_2022_setores',
    data_extracao       TIMESTAMPTZ,
    hash_arquivo        TEXT,
    url_origem          TEXT,
    versao_processamento TEXT,
    criado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Migração idempotente para bancos já inicializados
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS ano_pib SMALLINT;
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS pib_total_mil_reais NUMERIC(16, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS pib_per_capita NUMERIC(14, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS va_agropecuaria_mil_reais NUMERIC(16, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS va_industria_mil_reais NUMERIC(16, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS va_servicos_mil_reais NUMERIC(16, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS va_administracao_publica_mil_reais NUMERIC(16, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS impostos_liquidos_mil_reais NUMERIC(16, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS regiao_metropolitana TEXT;
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS atividade_principal TEXT;

-- ============================================================
-- TABELA: setores_censitarios
-- Setores censitários do IBGE — unidade espacial fundamental
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.setores_censitarios (
    id                  SERIAL PRIMARY KEY,
    cd_setor            VARCHAR(15) NOT NULL UNIQUE,  -- Geocódigo completo (15 dígitos)
    cd_municipio        VARCHAR(7)  NOT NULL,
    nm_municipio        TEXT        NOT NULL,
    cd_uf               VARCHAR(2)  NOT NULL DEFAULT '51',
    sg_uf               VARCHAR(2)  NOT NULL DEFAULT 'MT',
    cd_distrito         VARCHAR(9),
    nm_distrito         TEXT,
    cd_subdistrito      VARCHAR(11),
    nm_subdistrito      TEXT,
    nm_bairro           TEXT,
    -- Tipologia do setor
    tipo_setor          SMALLINT,                      -- 1=Urbano, 2=Rural, etc.
    nm_tipo_setor       TEXT,
    situacao_setor      SMALLINT,
    -- Dados demográficos do Censo 2022
    pop_total           INTEGER     DEFAULT 0,
    pop_homens          INTEGER     DEFAULT 0,
    pop_mulheres        INTEGER     DEFAULT 0,
    domicilios_total    INTEGER     DEFAULT 0,
    domicilios_ocupados INTEGER     DEFAULT 0,
    renda_media_domicilio NUMERIC(10,2),
    -- Geometria (SIRGAS 2000 / WGS84 = EPSG:4674 ≈ EPSG:4326)
    centroide           GEOMETRY(POINT, 4326),
    geom                GEOMETRY(MULTIPOLYGON, 4326) NOT NULL,
    area_km2            NUMERIC(12, 6),
    -- Linhagem de dados
    fonte_id            TEXT        NOT NULL DEFAULT 'ibge_censo_2022_setores',
    data_extracao       TIMESTAMPTZ,
    hash_arquivo        TEXT,
    url_origem          TEXT,
    versao_processamento TEXT,
    criado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- FK
    CONSTRAINT fk_setor_municipio
        FOREIGN KEY (cd_municipio)
        REFERENCES atlas.municipios_mt (cd_municipio)
        ON UPDATE CASCADE DEFERRABLE INITIALLY DEFERRED
);

-- ============================================================
-- TABELA: escolas
-- Infraestrutura educacional — Censo Escolar INEP
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.escolas (
    id                      SERIAL PRIMARY KEY,
    co_entidade             BIGINT      NOT NULL UNIQUE,  -- Código INEP
    no_entidade             TEXT        NOT NULL,
    -- Classificação
    tp_dependencia          SMALLINT    NOT NULL,          -- 1=Federal, 2=Estadual, 3=Municipal, 4=Privada
    nm_dependencia          TEXT        NOT NULL,
    tp_situacao_funcionamento SMALLINT  NOT NULL,          -- 1=Em atividade, 2=Paralisada, etc.
    nm_situacao             TEXT,
    -- Localização administrativa
    co_municipio            VARCHAR(7)  NOT NULL,
    no_municipio            TEXT        NOT NULL,
    no_bairro               TEXT,
    co_cep                  VARCHAR(8),
    -- Etapas de ensino ofertadas (flags booleanas)
    in_inf_creche           BOOLEAN     DEFAULT FALSE,
    in_inf_pre_escola       BOOLEAN     DEFAULT FALSE,
    in_fund_anos_iniciais   BOOLEAN     DEFAULT FALSE,
    in_fund_anos_finais     BOOLEAN     DEFAULT FALSE,
    in_medio_regular        BOOLEAN     DEFAULT FALSE,
    in_medio_integrado      BOOLEAN     DEFAULT FALSE,
    in_eja                  BOOLEAN     DEFAULT FALSE,
    in_especial_exclusiva   BOOLEAN     DEFAULT FALSE,
    -- Infraestrutura
    in_laboratorio_informatica BOOLEAN  DEFAULT FALSE,
    in_laboratorio_ciencias    BOOLEAN  DEFAULT FALSE,
    in_biblioteca           BOOLEAN     DEFAULT FALSE,
    in_quadra_esportes      BOOLEAN     DEFAULT FALSE,
    in_acessibilidade       BOOLEAN     DEFAULT FALSE,
    qt_salas_utilizadas     SMALLINT,
    qt_equip_computador     INTEGER,
    qt_mat_bas              INTEGER,                       -- Matrículas educação básica
    -- Geometria
    geom                    GEOMETRY(POINT, 4326),
    -- Referência ao setor censitário
    cd_setor_ref            VARCHAR(15),
    -- Linhagem
    ano_censo               SMALLINT    NOT NULL,
    fonte_id                TEXT        NOT NULL DEFAULT 'inep_censo_escolar_2025',
    data_extracao           TIMESTAMPTZ,
    hash_arquivo            TEXT,
    url_origem              TEXT,
    versao_processamento    TEXT,
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================
-- TABELA: estabelecimentos_saude
-- Cadastro Nacional de Estabelecimentos de Saúde — CNES
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.estabelecimentos_saude (
    id                      SERIAL PRIMARY KEY,
    co_cnes                 VARCHAR(7)  NOT NULL UNIQUE,
    no_fantasia             TEXT,
    no_razao_social         TEXT,
    -- Classificação
    tp_unidade              SMALLINT,
    nm_tp_unidade           TEXT,
    tp_gestao               CHAR(1),                      -- 'M'=Municipal, 'E'=Estadual, 'D'=Dupla
    tp_natureza_juridica    SMALLINT,
    nm_natureza_juridica    TEXT,
    -- Capacidade
    qt_leitos_sus           INTEGER     DEFAULT 0,
    qt_leitos_nao_sus       INTEGER     DEFAULT 0,
    qt_leitos_total         INTEGER     DEFAULT 0,
    -- Serviços ofertados (JSONB para flexibilidade)
    servicos_ofertados      JSONB,
    -- Localização
    co_municipio            VARCHAR(7),
    no_municipio            TEXT,
    no_logradouro           TEXT,
    no_bairro               TEXT,
    co_cep                  VARCHAR(8),
    -- Geometria
    geom                    GEOMETRY(POINT, 4326),
    cd_setor_ref            VARCHAR(15),
    -- Linhagem
    competencia             DATE,                          -- Mês/ano de referência do CNES
    fonte_id                TEXT        NOT NULL DEFAULT 'datasus_cnes_estab',
    data_extracao           TIMESTAMPTZ,
    hash_arquivo            TEXT,
    url_origem              TEXT,
    versao_processamento    TEXT,
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================
-- TABELA: ocorrencias_seguranca
-- Ocorrências SINESP — resolução EXCLUSIVAMENTE municipal
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.ocorrencias_seguranca (
    id                      SERIAL PRIMARY KEY,
    ano                     SMALLINT    NOT NULL,
    mes                     SMALLINT    NOT NULL,
    -- ATENÇÃO: resolução original = município. NUNCA extrapolar para bairros.
    co_municipio            VARCHAR(7)  NOT NULL,
    nm_municipio            TEXT        NOT NULL,
    tipo_crime              TEXT        NOT NULL,
    -- Contagens
    qtd_ocorrencias         INTEGER     DEFAULT 0,
    qtd_vitimas             INTEGER     DEFAULT 0,
    qtd_vitimas_femininas   INTEGER,
    qtd_vitimas_masculinas  INTEGER,
    -- NOTA METODOLÓGICA: geometria = polígono do município (resolução máxima honesta)
    geom                    GEOMETRY(MULTIPOLYGON, 4326), -- herdado de municipios_mt
    resolucao_original      TEXT        NOT NULL DEFAULT 'municipio',
    nota_metodologica       TEXT        NOT NULL DEFAULT
        'Dados agregados em nível municipal conforme fornecido pelo SINESP. ' ||
        'Não representa ocorrências em locais específicos dentro do município.',
    -- Linhagem
    fonte_id                TEXT        NOT NULL DEFAULT 'sinesp_vde_mun',
    data_extracao           TIMESTAMPTZ,
    hash_arquivo            TEXT,
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (ano, mes, co_municipio, tipo_crime)
);

-- ============================================================
-- TABELA: acessibilidade_educacional
-- Métricas de acessibilidade pré-calculadas
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.acessibilidade_educacional (
    id                          SERIAL PRIMARY KEY,
    cd_setor                    VARCHAR(15) NOT NULL UNIQUE,
    -- Escola mais próxima (distância euclidiana — MVP)
    co_entidade_mais_proxima    BIGINT,
    distancia_eucl_km           NUMERIC(8, 3),
    -- Escola mais próxima por tipo
    co_entidade_publica_prox    BIGINT,
    dist_publica_eucl_km        NUMERIC(8, 3),
    co_entidade_fund_prox       BIGINT,
    dist_fund_eucl_km           NUMERIC(8, 3),
    -- Contagem de escolas por raio
    qt_escolas_5km              SMALLINT    DEFAULT 0,
    qt_escolas_10km             SMALLINT    DEFAULT 0,
    qt_escolas_publicas_5km     SMALLINT    DEFAULT 0,
    -- Pop sem acesso (proxy: >10km da escola fundamental pública)
    pop_sem_acesso_proxy        INTEGER,
    -- Método utilizado
    metodo_calculo              TEXT        NOT NULL DEFAULT 'distancia_euclidiana',
    nota_metodologica           TEXT        DEFAULT
        'Distância euclidiana (linha reta). Estimativa conservadora. ' ||
        'Fase 2 substituirá por tempo de viagem via rede viária (OSRM/Valhalla).',
    -- Linhagem
    data_calculo                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    versao_pipeline             TEXT
);

-- ============================================================
-- TABELA: malha_viaria_osm
-- Rede viária derivada do OpenStreetMap
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.malha_viaria_osm (
    id                  BIGSERIAL   PRIMARY KEY,
    osm_id              BIGINT      NOT NULL UNIQUE,
    highway             TEXT,                             -- Classificação OSM da via
    name                TEXT,
    oneway              BOOLEAN     DEFAULT FALSE,
    lanes               SMALLINT,
    maxspeed            SMALLINT,                         -- km/h
    surface             TEXT,
    -- Geometria da via
    geom                GEOMETRY(LINESTRING, 4326) NOT NULL,
    length_m            NUMERIC(12, 2),
    -- Linhagem
    fonte_id            TEXT        NOT NULL DEFAULT 'osm_mt_pbf',
    data_extracao       TIMESTAMPTZ,
    hash_arquivo        TEXT,
    criado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================
-- TABELA: cobertura_solo_mapbiomas
-- Cobertura e uso da terra — MapBiomas (resolução municipal)
-- Nota: raster COG processado e agregado por município para MVP
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.cobertura_solo_mapbiomas (
    id                  SERIAL PRIMARY KEY,
    co_municipio        VARCHAR(7)  NOT NULL,
    ano                 SMALLINT    NOT NULL,
    classe_mapbiomas    INTEGER     NOT NULL,              -- Código da classe MapBiomas
    nm_classe           TEXT        NOT NULL,
    area_ha             NUMERIC(14, 4),
    -- Linhagem
    colecao             SMALLINT    NOT NULL DEFAULT 11,
    fonte_id            TEXT        NOT NULL DEFAULT 'mapbiomas_col11_lu',
    data_extracao       TIMESTAMPTZ,
    criado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (co_municipio, ano, classe_mapbiomas)
);

-- ============================================================
-- Triggers: atualiza campo atualizado_em automaticamente
-- ============================================================
CREATE OR REPLACE FUNCTION atlas.set_atualizado_em()
RETURNS TRIGGER AS $$
BEGIN
    NEW.atualizado_em = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE TRIGGER trg_municipios_mt_atualizado
    BEFORE UPDATE ON atlas.municipios_mt
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

CREATE OR REPLACE TRIGGER trg_setores_atualizado
    BEFORE UPDATE ON atlas.setores_censitarios
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

CREATE OR REPLACE TRIGGER trg_escolas_atualizado
    BEFORE UPDATE ON atlas.escolas
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

CREATE OR REPLACE TRIGGER trg_saude_atualizado
    BEFORE UPDATE ON atlas.estabelecimentos_saude
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

-- ============================================================
-- View: resumo_municipio
-- Consolida métricas por município para o dashboard
-- ============================================================
CREATE OR REPLACE VIEW atlas.vw_resumo_municipio AS
SELECT
    m.cd_municipio,
    m.nm_municipio,
    m.area_km2,
    m.populacao_2022,
    COUNT(DISTINCT s.cd_setor) AS qt_setores,
    COUNT(DISTINCT e.co_entidade) AS qt_escolas_total,
    COUNT(DISTINCT e.co_entidade) FILTER (WHERE e.tp_dependencia IN (1,2,3)) AS qt_escolas_publicas,
    COUNT(DISTINCT es.co_cnes) AS qt_estabelecimentos_saude,
    COUNT(DISTINCT es.co_cnes) FILTER (WHERE es.qt_leitos_total > 0) AS qt_hospitais,
    m.geom
FROM atlas.municipios_mt m
LEFT JOIN atlas.setores_censitarios s ON s.cd_municipio = m.cd_municipio
LEFT JOIN atlas.escolas e ON e.co_municipio = m.cd_municipio
LEFT JOIN atlas.estabelecimentos_saude es ON es.co_municipio = m.cd_municipio
GROUP BY m.cd_municipio, m.nm_municipio, m.area_km2, m.populacao_2022, m.geom;

-- ============================================================
-- TABELA: focos_queimadas
-- Focos de calor e queimadas — INPE BDQueimadas
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.focos_queimadas (
    id                      VARCHAR(64) PRIMARY KEY,  -- UUID da detecção INPE
    geom                    GEOMETRY(POINT, 4326) NOT NULL,
    data_hora_gmt           TIMESTAMPTZ NOT NULL,
    data_local              DATE NOT NULL,
    ano                     SMALLINT NOT NULL,
    mes                     SMALLINT NOT NULL,
    dia                     SMALLINT NOT NULL,
    satelite                VARCHAR(32) NOT NULL,
    is_referencia           BOOLEAN NOT NULL DEFAULT FALSE,
    municipio               TEXT NOT NULL,
    co_municipio            VARCHAR(7),
    estado                  TEXT NOT NULL DEFAULT 'MATO GROSSO',
    co_uf                   SMALLINT NOT NULL DEFAULT 51,
    bioma                   VARCHAR(32) NOT NULL,
    numero_dias_sem_chuva   SMALLINT,
    precipitacao            NUMERIC(6, 2),
    risco_fogo              NUMERIC(4, 2),
    frp                     NUMERIC(8, 2),  -- Fire Radiative Power (MW)
    -- Linhagem
    fonte_id                TEXT NOT NULL DEFAULT 'inpe_bdqueimadas_mensal',
    data_extracao           TIMESTAMPTZ,
    hash_arquivo            TEXT,
    url_origem              TEXT,
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_queimadas_municipio
        FOREIGN KEY (co_municipio)
        REFERENCES atlas.municipios_mt (cd_municipio)
        ON UPDATE CASCADE DEFERRABLE INITIALLY DEFERRED
);

-- ============================================================
-- TABELA: queimadas_municipais_resumo
-- Resumo mensal consolidado por município para choropleth e analytics
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.queimadas_municipais_resumo (
    co_municipio            VARCHAR(7) NOT NULL,
    nm_municipio            TEXT NOT NULL,
    ano                     SMALLINT NOT NULL,
    mes                     SMALLINT NOT NULL,
    total_focos             INTEGER NOT NULL DEFAULT 0,
    focos_referencia        INTEGER NOT NULL DEFAULT 0,
    focos_amazonia          INTEGER NOT NULL DEFAULT 0,
    focos_cerrado           INTEGER NOT NULL DEFAULT 0,
    focos_pantanal          INTEGER NOT NULL DEFAULT 0,
    frp_medio               NUMERIC(8, 2),
    frp_maximo              NUMERIC(8, 2),
    risco_fogo_medio        NUMERIC(4, 2),
    dias_sem_chuva_medio    NUMERIC(5, 1),
    atualizado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (co_municipio, ano, mes),
    CONSTRAINT fk_resumo_municipio
        FOREIGN KEY (co_municipio)
        REFERENCES atlas.municipios_mt (cd_municipio)
        ON UPDATE CASCADE DEFERRABLE INITIALLY DEFERRED
);

COMMENT ON TABLE atlas.focos_queimadas IS
    'Detecções de focos de calor e queimadas do INPE (Programa Queimadas). '
    'Coordenadas geocodificadas em WGS84 (EPSG:4326). Inclui FRP (Fire Radiative Power) e Risco de Fogo.';

COMMENT ON TABLE atlas.queimadas_municipais_resumo IS
    'Agregações mensais de queimadas por município, bioma e intensidade térmica (FRP).';

-- ============================================================
-- TABELA: assentamentos_rurais
-- Assentamentos Rurais de Mato Grosso — INTERMAT-MT / INCRA
-- Portal de Dados Abertos MT (https://dadosabertos.mt.gov.br)
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.assentamentos_rurais (
    id                      SERIAL PRIMARY KEY,
    cd_sipra                VARCHAR(32) NOT NULL UNIQUE,   -- Código SIPRA/INCRA (ex: MT-0788000)
    nm_assentamento         TEXT        NOT NULL,
    co_municipio            VARCHAR(7),
    nm_municipio            TEXT,
    modalidade              TEXT,                          -- Tradicional, Vila Rural, etc.
    capacidade_familias     INTEGER     DEFAULT 0,
    area_oficial_ha         NUMERIC(14, 2),
    area_km2                NUMERIC(12, 4),
    ato_legal               TEXT,
    data_ato                VARCHAR(16),
    linha_credito           TEXT,
    centroide               GEOMETRY(POINT, 4326),
    geom                    GEOMETRY(MULTIPOLYGON, 4326) NOT NULL,
    -- Linhagem
    fonte_id                TEXT        NOT NULL DEFAULT 'intermat_mt_assentamentos',
    data_extracao           TIMESTAMPTZ DEFAULT NOW(),
    hash_arquivo            TEXT,
    url_origem              TEXT        DEFAULT 'https://dadosabertos.mt.gov.br/dataset/assentamentos-julho-2024',
    versao_processamento    TEXT        DEFAULT 'gold_v1',
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE TRIGGER trg_assentamentos_atualizado
    BEFORE UPDATE ON atlas.assentamentos_rurais
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

COMMENT ON TABLE atlas.assentamentos_rurais IS
    'Polígonos oficiais de Assentamentos Rurais do Estado de Mato Grosso publicados pelo INTERMAT-MT no Portal de Dados Abertos de MT.';

-- ============================================================
-- TABELA: areas_uso_restrito
-- Áreas de Uso Restrito e Referência Ambiental — SEMA-MT
-- Portal de Dados Abertos MT (https://dadosabertos.mt.gov.br)
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.areas_uso_restrito (
    id                      SERIAL PRIMARY KEY,
    codigo_aru              INTEGER     NOT NULL UNIQUE,   -- Código oficial ARU SEMA-MT
    nm_area                 TEXT        NOT NULL,
    categoria               TEXT        NOT NULL,          -- Unidade de Conservação, Terra Indígena, etc.
    jurisdicao              TEXT,                          -- Federal, Estadual, Municipal
    origem                  TEXT,                          -- SEMA-MT, FUNAI, ICMBio, etc.
    ato_legal               TEXT,
    co_municipio            VARCHAR(7),
    nm_municipio            TEXT,
    area_oficial_ha         NUMERIC(14, 2),
    area_calculada_ha       NUMERIC(14, 2),
    area_km2                NUMERIC(12, 4),
    centroide               GEOMETRY(POINT, 4326),
    geom                    GEOMETRY(MULTIPOLYGON, 4326) NOT NULL,
    -- Linhagem
    fonte_id                TEXT        NOT NULL DEFAULT 'sema_mt_areas_uso_restrito',
    data_extracao           TIMESTAMPTZ DEFAULT NOW(),
    hash_arquivo            TEXT,
    url_origem              TEXT        DEFAULT 'https://dadosabertos.mt.gov.br/dataset/base-de-dados-geograficos-de-referencia-utilizados-na-sema-mt',
    versao_processamento    TEXT        DEFAULT 'gold_v1',
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE TRIGGER trg_areas_uso_restrito_atualizado
    BEFORE UPDATE ON atlas.areas_uso_restrito
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

COMMENT ON TABLE atlas.areas_uso_restrito IS
    'Polígonos de Áreas de Uso Restrito (Unidades de Conservação e Terras Indígenas) da base geográfica de referência da SEMA-MT.';

-- ============================================================
-- ENRIQUECIMENTO: Estatísticas IBGE (Rendimento & Agropecuária)
-- ============================================================
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS rendimento_medio_responsavel NUMERIC(12, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS rendimento_mediano_responsavel NUMERIC(12, 2);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS producao_soja_ton NUMERIC(14, 1);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS producao_milho_ton NUMERIC(14, 1);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS producao_algodao_ton NUMERIC(14, 1);
ALTER TABLE atlas.municipios_mt ADD COLUMN IF NOT EXISTS efetivo_bovinos_cabecas INT;

ALTER TABLE atlas.setores_censitarios ADD COLUMN IF NOT EXISTS rendimento_medio_responsavel NUMERIC(12, 2);
ALTER TABLE atlas.setores_censitarios ADD COLUMN IF NOT EXISTS rendimento_mediano_responsavel NUMERIC(12, 2);

-- ============================================================
-- TABELA: favelas_comunidades_urbanas
-- Favelas e Comunidades Urbanas — Censo 2022 (IBGE)
-- https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.favelas_comunidades_urbanas (
    id                      SERIAL PRIMARY KEY,
    cd_fcu                  VARCHAR(20) NOT NULL UNIQUE,      -- Código oficial da FCU (IBGE)
    nm_fcu                  TEXT        NOT NULL,
    co_municipio            VARCHAR(7)  NOT NULL REFERENCES atlas.municipios_mt(cd_municipio),
    nm_municipio            TEXT        NOT NULL,
    sigla_uf                VARCHAR(2)  DEFAULT 'MT',
    area_ha                 NUMERIC(14, 2),
    area_km2                NUMERIC(12, 4),
    total_domicilios        INTEGER     DEFAULT 0,
    total_pessoas           INTEGER     DEFAULT 0,
    centroide               GEOMETRY(POINT, 4326),
    geom                    GEOMETRY(MULTIPOLYGON, 4326) NOT NULL,
    -- Linhagem
    fonte_id                TEXT        NOT NULL DEFAULT 'ibge_favelas_comunidades_urbanas',
    data_extracao           TIMESTAMPTZ DEFAULT NOW(),
    hash_arquivo            TEXT,
    url_origem              TEXT        DEFAULT 'https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Favelas_e_comunidades_urbanas_Resultados_do_universo/',
    versao_processamento    TEXT        DEFAULT 'gold_v1',
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE TRIGGER trg_favelas_atualizado
    BEFORE UPDATE ON atlas.favelas_comunidades_urbanas
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

COMMENT ON TABLE atlas.favelas_comunidades_urbanas IS
    'Polígonos oficiais de Favelas e Comunidades Urbanas (Censo 2022) do IBGE com indicadores de vulnerabilidade habitacional e urbana.';

-- ============================================================
-- TABELA: territorios_quilombolas
-- Territórios Quilombolas Oficialmente Delimitados — Censo 2022 (IBGE)
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.territorios_quilombolas (
    id                      SERIAL PRIMARY KEY,
    cd_tq                   VARCHAR(50) NOT NULL UNIQUE,      -- Código do Território Quilombola
    nm_comunidade           TEXT        NOT NULL,
    co_municipio            VARCHAR(7)  REFERENCES atlas.municipios_mt(cd_municipio),
    nm_municipio            TEXT,
    status_delimitacao      TEXT,                             -- Titulado, Decreto, Portaria, RTID
    sigla_uf                VARCHAR(2)  DEFAULT 'MT',
    area_ha                 NUMERIC(14, 2),
    area_km2                NUMERIC(12, 4),
    total_moradores         INTEGER     DEFAULT 0,
    pop_quilombola          INTEGER     DEFAULT 0,
    centroide               GEOMETRY(POINT, 4326),
    geom                    GEOMETRY(MULTIPOLYGON, 4326) NOT NULL,
    -- Linhagem
    fonte_id                TEXT        NOT NULL DEFAULT 'ibge_territorios_quilombolas',
    data_extracao           TIMESTAMPTZ DEFAULT NOW(),
    hash_arquivo            TEXT,
    url_origem              TEXT        DEFAULT 'https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Quilombolas_Primeiros_resultados_do_universo/',
    versao_processamento    TEXT        DEFAULT 'gold_v1',
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE TRIGGER trg_quilombolas_atualizado
    BEFORE UPDATE ON atlas.territorios_quilombolas
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

COMMENT ON TABLE atlas.territorios_quilombolas IS
    'Polígonos de Territórios Quilombolas Oficialmente Delimitados mapeados pelo Censo 2022 do IBGE em Mato Grosso.';

-- ============================================================
-- TABELA: localidades_ibge
-- Localidades do Brasil (Sedes Municipais, Vilas e Aldeias 2022) — IBGE
-- ============================================================
CREATE TABLE IF NOT EXISTS atlas.localidades_ibge (
    id                      SERIAL PRIMARY KEY,
    cd_localidade           VARCHAR(50) NOT NULL UNIQUE,
    nm_localidade           TEXT        NOT NULL,
    categoria               TEXT        NOT NULL,              -- Cidade, Vila, Povoado, Lugarejo, Aldeia
    subcategoria            TEXT,                              -- Sede Municipal, Sede Distrital, etc.
    co_municipio            VARCHAR(7)  NOT NULL REFERENCES atlas.municipios_mt(cd_municipio),
    nm_municipio            TEXT        NOT NULL,
    lat                     NUMERIC(9, 6) NOT NULL,
    lon                     NUMERIC(9, 6) NOT NULL,
    altitude_m              NUMERIC(8, 2),
    geom                    GEOMETRY(POINT, 4326) NOT NULL,
    -- Linhagem
    fonte_id                TEXT        NOT NULL DEFAULT 'ibge_localidades',
    data_extracao           TIMESTAMPTZ DEFAULT NOW(),
    hash_arquivo            TEXT,
    url_origem              TEXT        DEFAULT 'https://geoftp.ibge.gov.br/organizacao_do_territorio/estrutura_territorial/localidades/Localidades_do_Brasil/2022/',
    versao_processamento    TEXT        DEFAULT 'gold_v1',
    criado_em               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    atualizado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE TRIGGER trg_localidades_atualizado
    BEFORE UPDATE ON atlas.localidades_ibge
    FOR EACH ROW EXECUTE FUNCTION atlas.set_atualizado_em();

COMMENT ON TABLE atlas.localidades_ibge IS
    'Pontos georreferenciados de cidades, sedes municipais, vilas e aldeias do IBGE no Estado de Mato Grosso.';


