# Retail Data Warehouse Capstone (PostgreSQL OLTP + ClickHouse OLAP)

End-to-end financial retail data warehouse built with **PostgreSQL 16 (OLTP / 3NF)**, **ClickHouse 24.8 (OLAP / Star Schema + SCD Type 2)**, **Apache Airflow 2.9.3**, **FastAPI**, **Docker Compose**, and **Kubernetes (kind)**.

## Architecture
`Raw (.csv.gz / .jsonl.gz, Read-Only)` -> `Staging & Quality Checks` -> `PostgreSQL OLTP (3NF, ACID)` -> `Airflow 4-Stage DAG` -> `ClickHouse OLAP (Star Schema + SCD2)` -> `FastAPI Analytics & Charts`

## Network, Ports & Internal DNS
All database ports are bound strictly to `127.0.0.1` (never exposed publicly on `0.0.0.0`).

| Service | Internal Docker DNS | Host Binding | Purpose |
|---|---|---|---|
| `rch_postgres` | `rch_postgres:5432` | `127.0.0.1:5434` | OLTP (3NF), Staging, Observability, CDC Lab |
| `rch_clickhouse` | `rch_clickhouse:8123` / `9000` | `127.0.0.1:8123` / `9000` | Columnar OLAP (Star Schema + SCD2) |
| `rch_api` | `rch_api:8000` | `127.0.0.1:8001` | FastAPI (`/health`, `/api/v1/sales`, `/docs`) |
| `rch_airflow` | `rch_airflow:8080` | `127.0.0.1:8081` | Optional profile (`--profile airflow`) |

## Quick Start (for Teammates & Evaluators)

### 1. Clone & Prepare Data
    git clone <YOUR_GITHUB_REPO_URL>
    cd retail-dw-clickhouse
    cp .env.example .env

Copy the provided `dev/` and `standard/` datasets into `data/` (or regenerate offline via `python3 data/generate.py retail --rows 1000000 --seed 42 --out data/standard`).

### 2. Run Full Pipeline (One Command)
    ./scripts/run_all.sh dev
    ./scripts/run_all.sh standard

### 3. Optional Labs & Verification
* **CDC Lab (PostgreSQL Logical Decoding):**
  `docker exec -i rch_postgres psql -U retail_user -d retail_oltp_standard < cdc_lab/run_cdc_lab.sql`
* **Airflow 4-Stage DAG & Backfill:**
  `chmod -R a+rX data etl sql && chmod -R 777 airflow/logs`
  `docker compose -f docker-compose.yml -f docker-compose.airflow.yml --profile airflow up -d --build`
  `docker exec rch_airflow airflow dags backfill -s 2025-01-02 -e 2025-01-02 --reset-dagruns -y retail_dw_clickhouse_pipeline`
* **Optimization (`EXPLAIN` Postgres vs ClickHouse):**
  `docker exec rch_etl python /app/scripts/optimize_compare.py`
* **Benchmark (`dev` vs `standard` + `CSV.gz` vs `Parquet`):**
  `docker exec rch_etl python /app/scripts/benchmark.py`
* **Backup & Restore:**
  `./scripts/backup_restore.sh`
* **Defense End-to-End Record Trace:**
  `docker exec rch_etl python /app/scripts/trace_record.py`
* **Kubernetes Validation Job (`kind`):**
  `kubectl apply -f k8s_lab/validation_job.yaml && kubectl logs job/retail-dw-validation-job`
