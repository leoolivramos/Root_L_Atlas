-include .env
export

POSTGRES_HOST ?= postgres
POSTGRES_PORT ?= 5432
POSTGRES_DB ?= rootl_atlas
POSTGRES_USER ?= atlas
POSTGRES_PASSWORD ?= atlas_secret_change_in_prod
MINIO_ENDPOINT ?= minio:9000
MINIO_ACCESS_KEY ?= atlasadmin
MINIO_SECRET_KEY ?= atlasadmin
MINIO_ROOT_USER ?= $(MINIO_ACCESS_KEY)
MINIO_ROOT_PASSWORD ?= $(MINIO_SECRET_KEY)
MINIO_BUCKET_BRONZE ?= atlas-bronze
MINIO_BUCKET_SILVER ?= atlas-silver
MINIO_BUCKET_GOLD ?= atlas-gold
LAKEHOUSE_PATH ?= ./data
API_PORT ?= 8000

.PHONY: help up up-monitoring down build logs pipeline-run pipeline-dry-run test-pipeline test-api \
        db-init db-upgrade db-migrate-history db-shell minio-setup backup reset clean

## ──────────────────────────────────────────────────────────
## RootL Atlas — Makefile de desenvolvimento
## ──────────────────────────────────────────────────────────

help:  ## Exibe este menu
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-22s\033[0m %s\n", $$1, $$2}'

# ─── Infraestrutura ──────────────────────────────────────────────────────────

up: ## Sobe todos os serviços (PostGIS, MinIO, API, Frontend, Prefect)
	docker compose up -d --build
	@echo ""
	@echo "  ----- RootL Atlas iniciado:"
	@echo "  Frontend: http://localhost:5173"
	@echo "  API:      http://localhost:$(API_PORT)/docs"
	@echo "  MinIO:    http://localhost:9001 ($(MINIO_ROOT_USER) / $(MINIO_ROOT_PASSWORD))"
	@echo "  Prefect:  http://localhost:4200"

up-monitoring: ## Sobe stack completa incluindo Prometheus (9090) e Grafana (3001)
	docker compose --profile monitoring up -d --build
	@echo "  Prometheus: http://localhost:9090"
	@echo "  Grafana:    http://localhost:3001"

backup: ## Executa backup do PostgreSQL + manifestos com checksum SHA-256
	bash infra/scripts/backup.sh

down: ## Para todos os serviços
	docker compose down

build: ## Reconstrói as imagens sem cache
	docker compose build --no-cache

logs: ## Exibe logs de todos os serviços (Ctrl+C para sair)
	docker compose logs -f

logs-api: ## Logs apenas da API
	docker compose logs -f api

logs-pipeline: ## Logs apenas do pipeline
	docker compose logs -f pipeline

# ─── Banco de Dados ──────────────────────────────────────────────────────────

db-init: ## Executa scripts de inicialização do banco (init.sql + indexes.sql)
	docker compose exec $(POSTGRES_HOST) psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) -f /docker-entrypoint-initdb.d/01_init.sql
	docker compose exec $(POSTGRES_HOST) psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) -f /docker-entrypoint-initdb.d/02_indexes.sql

db-upgrade: ## Aplica migrações Alembic pendentes (atlas + atlas_meta)
	docker compose run --rm api alembic upgrade head

db-migrate-history: ## Exibe histórico de migrações Alembic
	docker compose run --rm api alembic history --verbose

db-shell: ## Abre um shell psql no banco
	docker compose exec $(POSTGRES_HOST) psql -U $(POSTGRES_USER) -d $(POSTGRES_DB)

db-stats: ## Exibe contagem de registros nas tabelas principais
	docker compose exec $(POSTGRES_HOST) psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) -c "\
		SELECT \
		  'setores_censitarios' AS tabela, COUNT(*) FROM atlas.setores_censitarios \
		UNION ALL \
		  SELECT 'escolas', COUNT(*) FROM atlas.escolas \
		UNION ALL \
		  SELECT 'municipios_mt', COUNT(*) FROM atlas.municipios_mt \
		UNION ALL \
		  SELECT 'acessibilidade_educacional', COUNT(*) FROM atlas.acessibilidade_educacional; \
	"

# ─── MinIO / Lakehouse ────────────────────────────────────────────────────────

minio-setup: ## Cria buckets no MinIO e configura política pública
	docker compose exec minio mc alias set local http://$(MINIO_ENDPOINT) $(MINIO_ROOT_USER) $(MINIO_ROOT_PASSWORD)
	docker compose exec minio mc mb --ignore-existing local/$(MINIO_BUCKET_BRONZE)
	docker compose exec minio mc mb --ignore-existing local/$(MINIO_BUCKET_SILVER)
	docker compose exec minio mc mb --ignore-existing local/$(MINIO_BUCKET_GOLD)
	@echo "  Buckets criados: $(MINIO_BUCKET_BRONZE), $(MINIO_BUCKET_SILVER), $(MINIO_BUCKET_GOLD)"

# ─── Pipeline ────────────────────────────────────────────────────────────────

pipeline-dry-run: ## Valida catálogo e schemas sem baixar dados
	docker compose run --rm pipeline python flows/main_pipeline.py run --dry-run

pipeline-run: ## Executa o pipeline completo (download + transformações + carga)
	docker compose run --rm pipeline python flows/main_pipeline.py run

pipeline-run-no-ingest: ## Executa sem download (usa Bronze existente)
	docker compose run --rm pipeline python flows/main_pipeline.py run --skip-ingest

catalog-sync: ## Sincroniza contratos YAML em contracts/datasets para atlas_meta
	docker compose run --rm pipeline python flows/main_pipeline.py sync-catalog

indicators-compute: ## Calcula indicadores Gold via DuckDB e persiste em atlas.indicator_values
	docker compose run --rm pipeline python flows/main_pipeline.py compute-indicators

# ─── Testes ──────────────────────────────────────────────────────────────────

test-pipeline: ## Executa testes do pipeline
	docker compose run --rm pipeline python -m pytest tests/ -v --tb=short

test-api: ## Executa testes da API
	docker compose run --rm api python -m pytest tests/ -v --tb=short

test-all: test-pipeline test-api ## Executa todos os testes

# ─── Qualidade de Código ──────────────────────────────────────────────────────

lint-pipeline: ## Linting do pipeline (ruff)
	docker compose run --rm pipeline python -m ruff check . --fix

lint-frontend: ## Linting do frontend
	docker compose run --rm frontend npm run lint

# ─── Limpeza ─────────────────────────────────────────────────────────────────

clean-data: ## Remove dados locais do Lakehouse (CUIDADO!)
	@echo "⚠️  Isso irá remover TODOS os dados processados em $(LAKEHOUSE_PATH)/"
	@read -p "Confirmar? (sim/nao): " CONFIRM && \
	  [ "$$CONFIRM" = "sim" ] && rm -rf $(LAKEHOUSE_PATH)/bronze $(LAKEHOUSE_PATH)/silver $(LAKEHOUSE_PATH)/gold || echo "Cancelado."

reset: down ## Para tudo e remove volumes (banco + MinIO)
	docker compose down -v
	@echo "  Todos os volumes removidos. Dados persistentes apagados."

clean: down ## Para os containers (preserva volumes)
	@echo "  Containers parados. Dados preservados."
