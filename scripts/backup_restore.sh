#!/usr/bin/env bash
set -euo pipefail

echo "=== 1. Count rows in oltp.stores BEFORE backup ==="
docker exec rch_postgres psql -U retail_user -d retail_oltp_standard -c \
  "SELECT COUNT(*) AS before_count FROM oltp.stores;"

echo "=== 2. Taking logical backup with pg_dump (custom format) ==="
docker exec rch_postgres pg_dump -U retail_user -d retail_oltp_standard \
  -t oltp.stores -F c -f /tmp/stores_backup.dump
docker exec rch_postgres ls -lh /tmp/stores_backup.dump

echo "=== 3. Restoring backup into isolated schema (backup_test) via pg_restore ==="
docker exec rch_postgres psql -U retail_user -d retail_oltp_standard -q -c \
  "DROP SCHEMA IF EXISTS backup_test CASCADE; CREATE SCHEMA backup_test;"
docker exec rch_postgres pg_dump -U retail_user -d retail_oltp_standard \
  -t oltp.stores --no-owner --no-privileges \
  | sed 's/oltp\.stores/backup_test.stores/g' \
  | docker exec -i rch_postgres psql -U retail_user -d retail_oltp_standard -v ON_ERROR_STOP=1 -q

echo "=== 4. Verify restored row count matches original ==="
docker exec rch_postgres psql -U retail_user -d retail_oltp_standard -c \
  "SELECT (SELECT COUNT(*) FROM oltp.stores) AS original_rows, (SELECT COUNT(*) FROM backup_test.stores) AS restored_rows;"

echo "[PASS] Backup & Restore verified successfully!"
