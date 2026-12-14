# Auditoria Técnica do Repositório — RootL Atlas (Fase 0 → v2.0)

> **Data:** 2026-12-14 · **Branch baseline:** `main` (62 commits, `4efad20`)  
> **Escopo:** Auditoria de código real (backend, banco, pipeline, conectores, frontend, infraestrutura, testes e ADRs 001–005) frente ao Escopo Mestre v2.0.

---

## 1. Principais Achados da Auditoria

| Severidade | Componente | Achado verificado no código | Ação na Sprint 1 / Roadmap |
|---|---|---|---|
| **Crítica** | `pipeline/connectors/sinesp_connector.py` e `mapbiomas_connector.py` | Geravam dados sintéticos (`np.random.default_rng`, proporções estáticas) gravados com `fonte_id` e URLs oficiais | Bloqueados no fluxo padrão (`ALLOW_SYNTHETIC_SOURCES=false`) e marcados no catálogo até ingestão oficial |
| **Alta** | `pipeline/connectors/base_connector.py` | Verificação SSL desabilitada globalmente (`ssl.CERT_NONE`) | Verificação SSL ativada por padrão; opt-out explícito e logado por conector |
| **Alta** | `pipeline/loaders/postgis_loader.py` | `DELETE FROM` com commit imediato antes dos inserts em lote no modo `replace` (não-atômico) | Refatorado para transação atômica + validação de identificadores SQL |
| **Alta** | `pipeline/flows/main_pipeline.py` & `docker-compose.yml` | Container Prefect 3 (`prefecthq/prefect:3-python3.11`) vs. import `ConcurrentTaskRunner` (Prefect 2) e `--register-only` no-op | Alinhado para `ThreadPoolTaskRunner` (Prefect 3) com fallback seguro |
| **Alta** | `infra/postgres/` | Sem ferramenta de migração versionada (Alembic); tabela principal acoplada à UF (`municipios_mt`); sem tabelas de catálogo/linhagem/qualidade | Alembic configurado + criação do schema `atlas_meta` (Sprint 1) + `atlas.territories` (Sprint 3) |
| **Média** | `pipeline/` (DuckDB & Pandera) | `duckdb` instalado mas com 0 usos; schemas Pandera importados só em `--dry-run` sem `.validate()` em runtime | Pandera em runtime na Sprint 2; DuckDB analytics engine na Sprint 4 |
| **Média** | `pipeline/` (MinIO Lakehouse) | Apenas bucket `atlas-bronze` recebia uploads; `atlas-silver` e `atlas-gold` ficavam vazios | StorageClient unificado nas 3 camadas na Sprint 2 |
| **Média** | `api/` | Sem prefixo `/api/v1`; CORS bloqueando `POST`; `_engine` SQLAlchemy morto em `database.py`; `pyyaml` ausente de `pyproject.toml`; `api/Dockerfile` sem deps de teste | Resolvido na Sprint 1 (`api/app/`, `/api/v1`, `X-Correlation-ID`, deps corrigidas) |
| **Média** | `infra/postgres/indexes.sql` & `api/routers/features.py` | `get_mvt_municipios` (4 subqueries correlacionadas) e `get_municipio` (11 subqueries correlacionadas) | View materializada municipal planejada na Sprint 3 |
| **Baixa** | Repositório | Arquivos/pastas órfãs: `infra/get_mvt_malha_viaria.sql` (duplicado desatualizado) e `pipeline/cep_to_coords_lib/` (vazio) | Removidos na Sprint 1 |
| **Média** | `frontend/` & Testes | SPA mapa único sem `vue-router`, sem gráficos, 0 testes unitários no frontend; apenas 2 arquivos de teste no backend/pipeline | Modularização Atlas Explorer (Sprint 6) + expansão contínua de testes |

---

## 2. Inventário das Camadas Existentes no Baseline

- **Banco (`infra/postgres/init.sql` e `indexes.sql`):** 15 tabelas + 1 view (`vw_resumo_municipio`) no schema `atlas`; 11 funções `ST_AsMVT`.
- **API (`api/routers/`):** 5 routers (`tiles`, `features`, `metadata`, `search`, `accessibility`) totalizando 27 rotas sem versionamento.
- **Pipeline (`pipeline/`):** 17 fontes em `catalog.yaml`, 10 módulos de conectores (8 reais + 2 sintéticos), `bronze_to_silver.py` (1.555 linhas), `silver_to_gold.py` (1.200 linhas), 4 arquivos de schemas Pandera.
- **Frontend (`frontend/src/`):** Vue 3 + Pinia + MapLibre GL 4 (6 componentes, 5 stores), 5.602 linhas, sem roteamento multi-página.
- **ADRs revisados:** ADR-001 a ADR-005 permanecem válidos em seus princípios e são estendidos pelo **ADR-006**.
