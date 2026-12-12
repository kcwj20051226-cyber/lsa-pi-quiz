#!/usr/bin/env bash
# Safe online SQLite backup script triggered by quiz-backup.service
set -euo pipefail

DB_PATH="/opt/lsa-pi-quiz/data/quiz.db"
BACKUP_DIR="/var/backups/lsa-quiz"
KEEP_COUNT=14

mkdir -p "${BACKUP_DIR}"

if [[ -f "${DB_PATH}" ]]; then
  TS="$(date +%Y%m%d_%H%M%S)"
  OUT_FILE="${BACKUP_DIR}/quiz_${TS}.db"
  sqlite3 "${DB_PATH}" ".backup '${OUT_FILE}'"
  echo "Backup created: ${OUT_FILE}"

  # Keep only the latest KEEP_COUNT backups
  ls -1t "${BACKUP_DIR}"/quiz_*.db 2>/dev/null | tail -n +$((KEEP_COUNT + 1)) | xargs -r rm -f
else
  echo "No database found at ${DB_PATH}; skipping backup."
fi
