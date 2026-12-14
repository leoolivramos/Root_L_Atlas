#!/usr/bin/env bash
# ============================================================
# RootL Atlas — Backup Automatizado (PostgreSQL + Manifestos)
# RNF-015 / EP-16
# ============================================================
set -euo pipefail

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_ROOT="${BACKUP_DIR:-./backups}/${TIMESTAMP}"
POSTGRES_USER="${POSTGRES_USER:-atlas}"
POSTGRES_DB="${POSTGRES_DB:-rootl_atlas}"
LAKEHOUSE_PATH="${LAKEHOUSE_PATH:-./data}"

mkdir -p "${BACKUP_ROOT}"

echo "[RootL Atlas Backup] Iniciando backup em ${BACKUP_ROOT}..."

# 1. Dump lógico comprimido do PostgreSQL (schemas atlas e atlas_meta)
DUMP_FILE="${BACKUP_ROOT}/postgres_${POSTGRES_DB}_${TIMESTAMP}.dump"
docker compose exec -T postgres pg_dump \
  -U "${POSTGRES_USER}" \
  -d "${POSTGRES_DB}" \
  --format=custom \
  --no-owner \
  --no-acl > "${DUMP_FILE}"

# 2. Cópia dos manifestos de linhagem do Bronze (se existirem localmente)
if [ -d "${LAKEHOUSE_PATH}/bronze/manifests" ]; then
  tar -czf "${BACKUP_ROOT}/bronze_manifests_${TIMESTAMP}.tar.gz" \
    -C "${LAKEHOUSE_PATH}/bronze" manifests
fi

# 3. Cópia dos contratos versionados vigentes no momento do backup
if [ -d "./contracts" ]; then
  tar -czf "${BACKUP_ROOT}/contracts_${TIMESTAMP}.tar.gz" ./contracts
fi

# 4. Geração de checksums SHA-256 de todos os artefatos
(
  cd "${BACKUP_ROOT}"
  sha256sum ./* > SHA256SUMS.txt
)

echo "[RootL Atlas Backup] Backup concluído com sucesso:"
ls -lh "${BACKUP_ROOT}"
