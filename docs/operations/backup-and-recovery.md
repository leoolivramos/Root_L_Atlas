# Guia de Operação: Backup, Restauração e Observabilidade (v2.0)

## 1. Backup e Restauração (`RNF-015`)

### Criar backup completo com verificação SHA-256
```bash
make backup
```
O script `infra/scripts/backup.sh` gera em `./backups/<TIMESTAMP>/`:
- `postgres_rootl_atlas_<TIMESTAMP>.dump`: dump binário comprimido (`pg_dump -Fc`) contendo `atlas` e `atlas_meta`.
- `bronze_manifests_<TIMESTAMP>.tar.gz`: manifestos de linhagem do Lakehouse Bronze.
- `contracts_<TIMESTAMP>.tar.gz`: snapshot dos contratos vigentes.
- `SHA256SUMS.txt`: hashes criptográficos para auditoria de integridade.

### Restaurar backup
```bash
bash infra/scripts/restore.sh ./backups/<TIMESTAMP>
```
O script valida `sha256sum -c SHA256SUMS.txt` **antes** de restaurar o banco com `pg_restore` e confere a revisão ativa do Alembic.

> **Princípio Lakehouse:** Mantendo o bucket `atlas-bronze` imutável e versionado no MinIO/S3, todas as camadas `Silver`, `Gold` e `atlas.indicator_values` podem ser reconstruídas integralmente via `main_pipeline.py run-dataset` e `make indicators-compute`.

---

## 2. Observabilidade (`EP-15`)

Suba a stack com Prometheus e Grafana:
```bash
make up-monitoring
```
- **Métricas da API:** `http://localhost:8000/api/v1/system/metrics` (Prometheus text 0.0.4)
- **Prometheus:** `http://localhost:9090`
- **Grafana:** `http://localhost:3001` (dashboard pré-provisionado `RootL Atlas v2.0 — Observabilidade & IA`)
- **Correlação ponta a ponta:** todas as respostas HTTP retornam `X-Correlation-ID` refletido nos logs estruturados (`LOG_FORMAT=json`).

---

## 3. Segurança e RBAC (`EP-16`)

- **Rate limiting ativo por padrão:** `RATE_LIMIT_PER_MINUTE=240` geral e `AI_RATE_LIMIT_PER_MINUTE=30` em `/api/v1/ai/*` (tiles MVT isentos para fluidez cartográfica).
- **RBAC opcional por ambiente:** em produção, defina `API_AUTH_ENABLED=true` e configure `API_ADMIN_KEY`, `API_OPERATOR_KEY` e `API_ANALYST_KEY` fora do código (`.env` / gerenciador de segredos).
- **Chave OpenAI:** `OPENAI_API_KEY` reside exclusivamente no backend e nunca é exposta ao frontend.
