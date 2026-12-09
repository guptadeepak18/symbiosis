#!/usr/bin/env bash
# Consistent online backup of the SQLite database (safe while the app is running). Keeps 14 days.
set -euo pipefail
DB=/var/lib/symbiosis/symbiosis.db
OUT=/var/lib/symbiosis/backups
mkdir -p "$OUT"
sqlite3 "$DB" ".backup '$OUT/symbiosis-$(date +%F).db'"
find "$OUT" -name 'symbiosis-*.db' -mtime +14 -delete
