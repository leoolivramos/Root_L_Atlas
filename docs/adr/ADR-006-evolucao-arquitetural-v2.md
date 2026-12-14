# ADR-006: Evolução Arquitetural do RootL Atlas para Plataforma Modular de Inteligência Territorial (v2.0)

**Status:** Aprovado  
**Data:** 2026-12-14  
**Contexto:** Evolução da arquitetura v1 (mapa geoespacial de Mato Grosso) para a plataforma v2.0 (Open Data + Geospatial Intelligence + Data Engineering + AI).  
**Relacionados:** ADR-001, ADR-002, ADR-003, ADR-004, ADR-005.

---

## 1. Contexto

O RootL Atlas v1 consolidou uma base cartográfica funcional para Mato Grosso baseada em PostgreSQL/PostGIS (`ST_AsMVT`), MinIO, Prefect, FastAPI e Vue 3 + MapLibre GL. A auditoria técnica da Fase 0 (`docs/architecture/auditoria-tecnica-v2.md`) sobre o estado do repositório (62 commits) identificou dívidas técnicas e limitações estruturais que impedem a evolução segura para uma plataforma analítica e assistida por IA:

1. **Integridade de proveniência comprometida em dois conectores:** `sinesp_connector.py` e `mapbiomas_connector.py` geravam dados sintéticos rotulados com `fonte_id` e URLs oficiais.
2. **Acoplamento territorial ao estado de Mato Grosso:** tabela principal `atlas.municipios_mt`, defaults estáticos (`MT`/`51`) e bounding boxes fixos no código dificultam a expansão nacional planejada.
3. **Componentes documentados mas inativos em runtime:** DuckDB não estava em uso nas transformações; schemas Pandera eram importados apenas no `--dry-run`; buckets `atlas-silver` e `atlas-gold` no MinIO não recebiam uploads.
4. **Ausência de gestão de migrações e metadados persistidos:** evoluções de banco feitas manualmente em `init.sql` sem Alembic; catálogo de fontes duplicado em `catalog.yaml` e dicionário Python estático em `api/routers/metadata.py`.
5. **API sem versionamento nem separação de camadas:** endpoints monolíticos diretamente na raiz (`/tiles`, `/features`), consultas com múltiplas subqueries correlacionadas, ausência de `X-Correlation-ID` e observabilidade.
6. **Ausência de camada controlada de ferramentas para IA:** não havia contratos de ferramentas nem separação entre motor analítico determinístico e camada conversacional.

---

## 2. Decisões Arquiteturais

### D1. Arquitetura Nacional desde o Modelo, Foco Operacional em Mato Grosso
- O modelo territorial canônico evoluirá para uma estrutura hierárquica nacional (`atlas.territories`: País → Estado → Município → Distrito → Setor Censitário), indexada por códigos oficiais IBGE e `parent_id`.
- A operação inicial do MVP permanece focada em **Mato Grosso (UF 51)**, com compatibilidade transitória para `atlas.municipios_mt` durante a migração.
- Limites geográficos, bboxes e códigos de UF deixarão de ser hardcoded nos módulos centrais.

### D2. Monólito Modular em Monorepo (Sem Microserviços)
- O repositório permanece em monorepo modular, sem introdução prematura de microserviços ou Kubernetes.
- A API FastAPI adota evolução incremental para camadas (`api/app/domain/`, `application/`, `infrastructure/`, `interfaces/http/`) exposta sob o prefixo `/api/v1/*`, preservando compatibilidade retroativa temporária com rotas legadas (`/tiles/*`, `/features/*`, `/metadata/*`, `/search`, `/accessibility/*`).
- O diretório `contracts/` na raiz passa a ser a fonte única de verdade compartilhada entre `pipeline/` e `api/` para contratos de datasets (`contracts/datasets/`), indicadores (`contracts/indicators/`), schemas (`contracts/schemas/`) e ferramentas de IA (`contracts/ai-tools/`).

### D3. Integridade Científica, Proveniência e Contratos Executáveis
- **Proibição de dados sintéticos disfarçados de oficiais:** conectores sem extração real ficam bloqueados no fluxo padrão (`ALLOW_SYNTHETIC_SOURCES=false` por padrão) e explicitamente marcados no catálogo até serem substituídos por fontes oficiais verificáveis.
- **Validação Pandera obrigatória em runtime** nas transições Bronze → Silver e Silver → Gold, com encaminhamento de registros rejeitados para **quarentena** e emissão de `quality_report` por execução.
- **Lakehouse completo no MinIO:** todas as três camadas (`atlas-bronze`, `atlas-silver`, `atlas-gold`) passam a ser persistidas no object storage com particionamento por território e período.
- **Verificação SSL ativa por padrão** em `BaseConnector` (opt-out apenas explícito e logado para órgãos públicos com cadeias TLS legadas) e **carga PostGIS transacional/atômica**.

### D4. Governança e Migrações Versionadas com Alembic (`atlas_meta`)
- Todas as evoluções de schema PostgreSQL passam a ser versionadas com **Alembic** (`api/migrations/`).
- Criação do schema dedicado `atlas_meta` armazenando:
  - `sources`, `datasets`, `dataset_versions` (distinguindo `reference_period`, `published_at` e `extracted_at`);
  - `ingestion_runs` (distinguindo nova extração, nova versão da fonte, reprocessamento, incremental e recuperação);
  - `data_assets` (linhagem de arquivos e objetos Bronze/Silver/Gold com SHA-256);
  - `quality_reports` (métricas de qualidade por execução).

### D5. Motor Analítico Híbrido (DuckDB + PostGIS)
- Efetiva o **ADR-001**: **DuckDB** assume a computação analítica batch sobre GeoParquet/Parquet (indicadores, rankings, taxas per capita, séries históricas), gravando resultados consolidados no PostgreSQL/PostGIS para atendimento de baixa latência na API (`P95 < 500 ms`) e MVT (`P95 < 300 ms`).
- Consultas agregadas frequentes (como contagens municipais no MVT) serão materializadas para eliminar subqueries correlacionadas.

### D6. Atlas Intelligence via OpenAI Responses API + Tool Registry Determinístico
- Toda comunicação com a OpenAI ocorre exclusivamente no backend (`api/app/infrastructure/openai/`), mantendo `OPENAI_API_KEY` isolada do frontend.
- O modelo **nunca** executa SQL arbitrário nem acessa diretamente o banco: todas as consultas de dados ocorrem via ferramentas declaradas em `contracts/ai-tools/`, com validação estrita de parâmetros, limites de linhas/tempo e logs de auditoria/custo.
- RAG documental é restrito a metadados, dicionários, metodologias e notas técnicas; **valores numéricos sempre provêm do motor analítico**.
- Respostas estruturadas obrigam evidências (`sources`, `reference_period`, `methodology`, `limitations`) e reconhecimento explícito de dados ausentes.

### D7. Alinhamento de Orquestração e Observabilidade
- Alinhamento do pipeline ao **Prefect 3** (substituindo `ConcurrentTaskRunner` por `ThreadPoolTaskRunner`).
- Propagação de `X-Correlation-ID` em todas as requisições HTTP e logs estruturados, preparando a instrumentação Prometheus/Grafana da Fase 6.

---

## 3. Escopo Fechado do MVP v2.0

Fontes prioritárias do MVP (Diagnóstico Territorial Integrado de Mato Grosso):
1. **IBGE** (P0) — Território, malhas, setores censitários e demografia.
2. **INEP** (P0) — Escolas, matrículas e infraestrutura educacional (multi-ano).
3. **DATASUS / CNES** (P1) — Estabelecimentos de saúde e leitos.
4. **OpenStreetMap** (P1) — Rede viária e contexto territorial (com atribuição ODbL).

Tecnologias condicionais (**fora do MVP**, adotadas apenas mediante necessidade mensurável): Apache Iceberg, Apache Kafka, Apache Spark, Trino, Kubernetes, microserviços.

---

## 4. Consequências

### Positivas
- Elimina risco de publicar dados sintéticos como estatísticas públicas oficiais.
- Estabelece base reproduzível, versionada (Alembic + `contracts/`) e observável (`X-Correlation-ID`) antes de construir o motor analítico e a camada de IA.
- Mantém compatibilidade com o frontend atual enquanto a migração para `/api/v1` e o novo Atlas Explorer acontece de forma incremental.

### Trade-offs
- Maior rigor de contratos e migrações adiciona disciplina inicial ao onboarding de novas fontes, compensado pela redução drástica de falhas silenciosas e retrabalho.
- A remoção temporária de `SINESP` e `MapBiomas` do fluxo padrão reduz o número de camadas ativas até que os conectores oficiais sejam implementados na Fase 7 (com ganho imediato em confiabilidade científica).
