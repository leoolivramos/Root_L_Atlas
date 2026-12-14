#!/usr/bin/env bash
# ============================================================
# RootL Atlas — Restauração Verificada de Backup (RNF-015)
# Uso: bash infra/scripts/restore.sh ./backups/<TIMESTAMP>
# ============================================================
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Uso: $0 <diretorio_do_backup>" >&2
  exit 1
fi

BACKUP_DIR="$1"
POSTGRES_USER="${POSTGRES_USER:-atlas}"
POSTGRES_DB="${POSTGRES_DB:-rootl_atlas}"

if [ ! -d "${BACKUP_DIR}" ]; then
  echo "Diretório de backup não encontrado: ${BACKUP_DIR}" >&2
  exit 1
fi

echo "[RootL Atlas Restore] Validando integridade SHA-256..."
(
  cd "${BACKUP_DIR}"
  sha256sum -c SHA256SUMS.txt
)

DUMP_FILE="$(find "${BACKUP_DIR}" -maxdepth 1 -name 'postgres_*.dump' | head -n 1)"
if [ -z "${DUMP_FILE}" ]; then
  echo "Arquivo .dump do PostgreSQL não encontrado em ${BACKUP_DIR}" >&2
  exit 1
fi

echo "[RootL Atlas Restore] Restaurando ${DUMP_FILE} em ${POSTGRES_DB}..."
docker compose exec -T postgres pg_restore \
  -U "${POSTGRES_USER}" \
  -d "${POSTGRES_DB}" \
  --clean \
  --if-exists \
  --no-owner \
  --no-acl < "${DUMP_FILE}"

echo "[RootL Atlas Restore] Revalidando migrações Alembic..."
docker compose run --rm api alembic current

echo "[RootL Atlas Restore] Restauração concluída com sucesso."
