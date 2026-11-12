# ADR-004: Integração de Datasets do Portal de Dados Abertos de Mato Grosso

## Contexto

O Portal de Dados Abertos do Estado de Mato Grosso (`https://dadosabertos.mt.gov.br/dataset/`) disponibiliza dezenas de bases públicas de diferentes secretarias e autarquias estaduais (SESP-MT, SEPLAG-MT, INTERMAT-MT, SEMA-MT, SES-MT, DETRAN-MT, IOMAT, etc.).

Para enriquecer a base de dados analítica e geoespacial do **RootL Atlas**, era necessário avaliar sistematicamente os conjuntos de dados disponibilizados, definir critérios objetivos para **segregação entre novas camadas e enriquecimento/cruzamento de camadas existentes**, respeitar a governança do Lakehouse (Bronze → Silver → Gold) e salvaguardar a ética e privacidade de dados sensíveis.

## Critérios de Classificação e Decisão

### 1. Novas Camadas Geoespaciais Independentes
Adotam-se como novas entidades no schema `atlas` os conjuntos que apresentam **geometria própria nativa**, atributos espaciais contínuos e relevância analítica direta para ordenamento territorial e meio ambiente:

- **Assentamentos Rurais (`atlas.assentamentos_rurais`)**:
  - *Fonte*: INTERMAT-MT / INCRA (`intermat_mt_assentamentos`).
  - *Dado de Origem*: Shapefile vetorial com 121 projetos de reforma agrária (Tradicional, Vila Rural, Casulo).
  - *Geometria*: MultiPolygon projetado de SIRGAS 2000 (`EPSG:4674`) para WGS 84 (`EPSG:4326`).
  - *Atributos-chave*: `cd_sipra`, `nome_projeto`, `municipio`, `capacidade_familias`, `area_oficial_ha`, `ato_legal`.
  - *Entrega*: MVT `/tiles/assentamentos/{z}/{x}/{y}`, visualização 2D/3D no MapLibre GL, e busca alfanumérica.

- **Áreas de Uso Restrito (`atlas.areas_uso_restrito`)**:
  - *Fonte*: SEMA-MT (`sema_mt_areas_uso_restrito`).
  - *Dado de Origem*: Base geográfica vetorial de referência ambiental contendo Unidades de Conservação e Terras Indígenas.
  - *Geometria*: MultiPolygon reprojetado de Cônica Conforme de Lambert MT para WGS 84 (`EPSG:4326`).
  - *Atributos-chave*: `codigo_aru`, `nome_area`, `categoria_manejo`, `jurisdicao`, `municipio`, `area_calculada_ha`.
  - *Entrega*: MVT `/tiles/areas_uso_restrito/{z}/{x}/{y}`, extrusão volumétrica e consulta contextual.

### 2. Cruzamento e Enriquecimento de Camadas Existentes
Integram-se diretamente a entidades já existentes os conjuntos que apresentam **natureza estatística tabular** indexável por chave primária de território (`cd_municipio` IBGE):

- **PIB Municipal e VAB Setorial (`atlas.municipios_mt`)**:
  - *Fonte*: SEPLAG-MT (`seplag_mt_pib_municipios`).
  - *Decisão*: Cruzamento 1:1 via código IBGE de 7 dígitos (`cd_municipio`).
  - *Atributos adicionados*: `pib_total_mil_reais`, `pib_per_capita`, `va_agropecuaria_mil_reais`, `va_industria_mil_reais`, `va_servicos_mil_reais`, `va_administracao_publica_mil_reais`, `impostos_liquidos_mil_reais`, `ano_pib`.
  - *Exposição*: MVT do município com propriedades econômicas para coropléticos e cards de PIB no painel `FeatureDetail`.

- **Ocorrências de Violência Contra a Mulher (`atlas.ocorrencias_seguranca`)**:
  - *Fonte*: SESP-MT (`sesp_mt_violencia_mulher` — feminicídios, homicídios e violência doméstica).
  - *Decisão*: Cruzamento e agregação na camada existente de segurança pública (SINESP VDE), harmonizando tipologias.
  - *Resolução Ética Obrigatória*: Os microdados estaduais contêm colunas textuais descritivas de bairros e locais de fato. A resolução espacial do RootL Atlas para crimes contra a mulher é **estritamente agregada a nível municipal** (`co_municipio`, `ano`, `mes`, `tipo_crime`), sendo terminantemente vedada a geocodificação artificial de endereços individuais, prevenindo reidentificação de vítimas e falsa precisão geográfica.

### 3. Datasets Fora do Escopo Inicial (Excluídos)
Foram desconsiderados nesta etapa os conjuntos de dados puramente administrativos ou desprovidos de vínculo territorial direto:
- Diários Oficiais do Estado (`iomat`) — formato PDF não estruturado;
- Termos de fomento, atas de registro de preços e contratos (`ses-mt`, `setasc-mt`);
- Leilões e editais de veículos apreendidos (`detran-mt`).

## Arquitetura de Dados (Lakehouse Progression)

1. **Bronze (`atlas-bronze`)**:
   - Conectores `dadosabertos_mt_connector.py` realizam download idempotente via HTTPS com verificação SHA-256 e geração de `IngestionManifest`.
   - Armazenamento em arquivos brutos imutáveis no MinIO (`.zip`, `.xlsx`, `.csv`).
2. **Silver (`atlas-silver`)**:
   - Limpeza, tratamento de encoding UTF-8, conversão para snake_case e normalização dos nomes de municípios para o código oficial IBGE (`transforms/bronze_to_silver.py`).
   - Reprojeção de sistemas de coordenadas originais (SIRGAS 2000 e Lambert Conformal Conic MT) para `EPSG:4326`.
   - Gravação em formato Parquet/GeoParquet colunar particionado.
3. **Gold (`atlas-gold`)**:
   - Geração de GeoParquet canônico com cálculo explícito da coluna de bounding box (`bbox_col`).
   - Validação estrita de contratos de dados via Pandera (`pipeline/schemas/dadosabertos_mt_schema.py`).
4. **Serving (PostGIS & FastAPI)**:
   - Carga automatizada via `ST_GeomFromWKB` nas tabelas `atlas.assentamentos_rurais` e `atlas.areas_uso_restrito`.
   - Criação de índices espaciais GiST e trigrama GIN (`infra/postgres/indexes.sql`).
   - Funções SQL em banco `ST_AsMVT` para transmissão de mosaicos vetoriais de alto desempenho.
5. **Apresentação (Frontend Vue 3 + MapLibre GL)**:
   - Suporte a visualização bidimensional e extrusão tridimensional com altura proporcional aos atributos (`capacidade_familias`, `area_calculada_ha`).
   - Rastreabilidade ponta a ponta e exibição de linhagem canônica dos órgãos estaduais (INTERMAT, SEMA, SEPLAG, SESP) no painel lateral.

## Consequências

- **Positivas**:
  - Ampliação da capacidade analítica do RootL Atlas com dados fundiários e de conservação ambiental de Mato Grosso.
  - Disponibilização de métricas de PIB per capita municipal para cruzamentos socioeconômicos diretos com os setores censitários do IBGE.
  - Conformidade total com a Lei de Acesso à Informação (LAI) e normas de proteção de dados pessoais (LGPD).
- **Compromissos**:
  - Monitoramento semestral das URLs do portal de dados abertos para acomodar eventuais atualizações de layout do CKAN estadual.
