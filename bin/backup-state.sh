#!/usr/bin/env bash
set -euo pipefail

# WAL-safe SQLite snapshot + integrity check + rotation for VanGogh Box.
# Does not touch or print /etc/vangogh-box/env secrets.

DB_PATH="${VANGOGH_DB_PATH:-/var/lib/vangogh-box/state.db}"
BACKUP_DIR="${VANGOGH_BACKUP_DIR:-/var/backups/vangogh-box}"
KEEP_COUNT="${VANGOGH_BACKUP_KEEP:-7}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_PATH="${BACKUP_DIR}/state-${STAMP}.db"

if [[ ! -f "${DB_PATH}" ]]; then
  echo "ERROR: SQLite database not found at ${DB_PATH}" >&2
  exit 1
fi

mkdir -p "${BACKUP_DIR}"
umask 077

python3 - "${DB_PATH}" "${OUT_PATH}" <<'PY'
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
    dst.commit()
    result = dst.execute("PRAGMA integrity_check;").fetchone()
    if not result or result[0] != "ok":
        raise RuntimeError(f"integrity_check failed: {result}")
finally:
    dst.close()
    src.close()
PY

chmod 600 "${OUT_PATH}"

# Keep only the newest KEEP_COUNT snapshots (Bash 3.2+ portable).
ls -1t "${BACKUP_DIR}"/state-*.db 2>/dev/null | tail -n +"$((KEEP_COUNT + 1))" | while IFS= read -r old_backup; do
  [[ -n "${old_backup}" ]] && rm -f -- "${old_backup}"
done

echo "OK: backed up ${DB_PATH} -> ${OUT_PATH} (keeping latest ${KEEP_COUNT})"
