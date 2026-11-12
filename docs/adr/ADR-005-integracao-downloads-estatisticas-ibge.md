# ADR-005: Integração de Dados do Portal de Downloads e FTP de Estatísticas do IBGE

## Contexto

O portal de downloads e os servidores FTP de estatísticas e geociências do IBGE (`https://www.ibge.gov.br/estatisticas/downloads-estatisticas.html`, `ftp.ibge.gov.br` e `geoftp.ibge.gov.br`) disponibilizam um acervo massivo de resultados do Censo Demográfico de 2022, pesquisas agropecuárias estruturais (PAM, PPM) e malhas cartográficas contínuas.

Para expandir a inteligência territorial do **RootL Atlas**, era necessário definir um critério sistemático de **segregação entre novas entidades geoespaciais e enriquecimentos/cruzamentos tabulares** nas camadas existentes (`municipios_mt` e `setores_censitarios`), preservando a progressão canônica do Lakehouse (Bronze → Silver → Gold) e a integridade de dados.

## Decisão e Classificação dos Conjuntos de Dados

### 1. Novas Camadas Geoespaciais Independentes
Adotam-se como novas tabelas no schema `atlas` os conjuntos com **geometria própria nativa**, relevância analítica independente e ciclo de vida cartográfico autônomo:

- **Favelas e Comunidades Urbanas (`atlas.favelas_comunidades_urbanas`)**:
  - *Fonte*: Censo Demográfico 2022 (`ibge_favelas_comunidades_urbanas`).
  - *Arquivo*: `poligonos_FCUs_shp.zip` (FTP IBGE).
  - *Geometria*: MultiPolygon em WGS 84 (`EPSG:4326`).
  - *Abrangência em MT*: 58 comunidades urbanas com vulnerabilidade habitacional e carência de serviços essenciais (Cuiabá, Várzea Grande, Cáceres, Rondonópolis).
  - *Atributos-chave*: `cd_fcu` (PK), `nm_fcu`, `co_municipio`, `nm_municipio`, `area_ha`, `area_km2`, `total_domicilios`, `total_pessoas`.
  - *Visualização*: MVT `/tiles/favelas/{z}/{x}/{y}`, 2D polígono e 3D extrusão volumétrica orientada à densidade habitacional.

- **Territórios Quilombolas Oficialmente Delimitados (`atlas.territorios_quilombolas`)**:
  - *Fonte*: Censo Demográfico 2022 (`ibge_territorios_quilombolas`).
  - *Arquivo*: `BR_TQ_2a_apuracao_20231222.zip` (FTP IBGE).
  - *Geometria*: MultiPolygon em WGS 84 (`EPSG:4326`).
  - *Abrangência em MT*: Comunidades quilombolas oficialmente delimitadas (Mata Cavalo, Lagoinha de Baixo, Campina de Pedra, Laranjal).
  - *Atributos-chave*: `cd_tq` (PK), `nm_comunidade`, `co_municipio`, `nm_municipio`, `status_delimitacao` (Titulado, Decreto, RTID), `area_ha`, `area_km2`.
  - *Visualização*: MVT `/tiles/quilombolas/{z}/{x}/{y}`, 2D polígono e 3D extrusão de área, popups e busca.

- **Localidades e Sedes Municipais (`atlas.localidades_ibge`)**:
  - *Fonte*: Estrutura Territorial do Brasil 2022 (`ibge_localidades`).
  - *Arquivo*: `Localidades_Brasil_shp.zip` (GeoFTP IBGE).
  - *Geometria*: Point em WGS 84 (`EPSG:4326`).
  - *Abrangência em MT*: 1.560 pontos georreferenciados de sedes municipais, distritos, vilas, povoados e aldeias indígenas.
  - *Atributos-chave*: `cd_localidade` (PK), `nm_localidade`, `categoria` (Cidade, Vila, Povoado, Aldeia), `subcategoria`, `co_municipio`, `nm_municipio`, `lat`, `lon`, `altitude_m`.
  - *Visualização*: MVT `/tiles/localidades/{z}/{x}/{y}`, camada pontual com rótulos e busca toponímica.

### 2. Cruzamento e Enriquecimento de Camadas Existentes
Integram-se diretamente a entidades existentes os conjuntos de natureza estatística indexáveis por chaves canônicas de território (`cd_municipio` e `cd_setor`):

- **Rendimento Nominal Mensal do Responsável (`ibge_censo_2022_rendimento`)**:
  - *Fonte*: Agregados por Setores e Municípios do Censo 2022 (FTP IBGE).
  - *Cruzamento*: 1:1 via `cd_municipio` em `atlas.municipios_mt` e `cd_setor` em `atlas.setores_censitarios`.
  - *Atributos*: `rendimento_medio_responsavel`, `rendimento_mediano_responsavel`, `total_responsaveis`, `soma_rendimento_mensal`.
  - *Impacto*: Permite mapear a distribuição e desigualdade de renda real das famílias, conectando-se ao PIB per capita municipal e às métricas de acessibilidade a escolas e unidades de saúde.

- **Produção Agropecuária Municipal — PAM & PPM (`ibge_agropecuaria_mt`)**:
  - *Fonte*: Pesquisa Agrícola Municipal (Tabela SIDRA 5457) e Pesquisa da Pecuária Municipal (Tabela SIDRA 3939).
  - *Cruzamento*: 1:1 via `cd_municipio` em `atlas.municipios_mt`.
  - *Atributos*: `producao_soja_ton`, `producao_milho_ton`, `producao_algodao_ton`, `efetivo_bovinos_cabecas`.
  - *Impacto*: Mato Grosso é o maior produtor de grãos e detentor do maior rebanho bovino do Brasil; a integração reflete fielmente a vocação produtiva dos 141 municípios no painel econômico.

### 3. Datasets Fora do Escopo Inicial
- Séries macroeconômicas nacionais puramente temporais (IPCA, INPC);
- Pesquisas amostrais sem representatividade municipal (PNAD Contínua trimestral).

## Arquitetura de Dados (Lakehouse Progression)

1. **Bronze (`atlas-bronze`)**:
   - Conector `pipeline/connectors/ibge_downloads_connector.py` com download idempotente, validação de integridade SHA-256 e emissão de `IngestionManifest`.
2. **Silver (`atlas-silver`)**:
   - Descompactação de Shapefiles, conversão UTF-8, filtragem estrita de Mato Grosso (`sigla_uf == 'MT'` ou código `51`), reprojeção para `EPSG:4326`, higienização snake_case e gravação em GeoParquet/Parquet.
   - Contratos validados via Pandera (`pipeline/schemas/ibge_downloads_schema.py`).
3. **Gold (`atlas-gold`)**:
   - Cálculo da coluna de bounding box (`bbox_col`), joins espaciais de atribuição municipal para polígonos sobrepostos e geração dos GeoParquets canônicos.
4. **Serving (PostGIS & FastAPI)**:
   - Novas tabelas `atlas.favelas_comunidades_urbanas`, `atlas.territorios_quilombolas` e `atlas.localidades_ibge`.
   - Índices espaciais GiST e de trigrama GIN (`infra/postgres/indexes.sql`).
   - Funções SQL em banco `atlas.get_mvt_favelas`, `atlas.get_mvt_quilombolas` e `atlas.get_mvt_localidades`.
   - Endpoints `/tiles/{layer}/{z}/{x}/{y}`, `/features/favela/{cd_fcu}`, `/features/quilombola/{cd_tq}`, `/features/localidade/{cd_localidade}` e `/search`.
5. **Apresentação (MapLibre GL & FeatureDetail)**:
   - Suporte à visualização bidimensional e extrusão tridimensional por densidade de domicílios e área.
   - Linhagem canônica dos repositórios do IBGE visível no painel lateral.

## Consequências

- **Positivas**:
  - Consolidação de 13 entidades geoespaciais integradas no RootL Atlas.
  - Disponibilização de recortes de alta relevância social e humanitária (Favelas e Comunidades Urbanas, Territórios Quilombolas).
  - Enriquecimento socioeconômico com rendimento real domiciliar e indicadores agropecuários oficiais.
- **Compromissos**:
  - Acompanhamento periódico de novas apurações e retificações cartográficas publicadas pelo IBGE no FTP oficial.
