#!/usr/bin/env bash
set -euo pipefail

DATASET="${1:-standard}"

run_step() {
  local title="$1"
  shift
  echo "=========================================="
  echo "[STEP] ${title}"
  echo "=========================================="
  "$@"
  local rc=$?
  if [ $rc -ne 0 ]; then
    echo "[ERROR] Step '${title}' failed with exit status ${rc}" >&2
    exit $rc
  fi
  echo "[OK] Step '${title}' completed (exit status 0)"
}

run_step "1. Verify dataset SHA-256 integrity (${DATASET})" \
  python3 "data/verify_integrity.py" "data/${DATASET}"

run_step "2. Start core Docker stack (PostgreSQL OLTP + ClickHouse OLAP + API)" \
  docker compose up -d

run_step "3. Load Raw -> Staging -> PostgreSQL OLTP (${DATASET})" \
  docker exec rch_etl python /app/etl/ingest.py --dataset "${DATASET}" --batch all

run_step "4. Run isolated Quality Fixture test (${DATASET})" \
  docker exec rch_etl python /app/etl/quality_fixture_test.py --dataset "${DATASET}"

run_step "5. Transform OLTP -> ClickHouse Star Schema & SCD2 (${DATASET})" \
  docker exec rch_etl python /app/etl/transform_olap.py --dataset "${DATASET}" --batch all

run_step "6. Run exact 0-diff Financial Reconciliation (${DATASET})" \
  docker exec rch_etl python /app/etl/reconcile.py --dataset "${DATASET}"

run_step "7. Run 4 Analytical Queries & Generate 3 Charts (${DATASET})" \
  bash -c "docker exec rch_etl python /app/etl/run_analytics.py --dataset '${DATASET}' && docker exec rch_etl python /app/reports/charts.py --dataset '${DATASET}'"

run_step "8. Run Pytest Unit Tests" \
  docker exec rch_etl pytest -v /app/tests/test_pipeline.py

echo "=========================================="
echo "[SUCCESS] Full Retail DW ClickHouse pipeline passed for '${DATASET}'!"
echo "=========================================="
