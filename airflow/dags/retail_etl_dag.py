from datetime import datetime, timedelta
from airflow import DAG
from airflow.operators.bash import BashOperator
from airflow.models.param import Param

# Map logical execution dates to the 3 batches so native `airflow dags backfill` works cleanly:
# 2025-01-01 -> batch 01 | 2025-01-02 -> batch 02 | 2025-01-03 -> batch 03
BATCH_EXPR = (
    "{% if params.batch_override != 'auto' %}{{ params.batch_override }}"
    "{% elif ds == '2025-01-01' %}01"
    "{% elif ds == '2025-01-02' %}02"
    "{% else %}03{% endif %}"
)

default_args = {
    "owner": "data_engineering",
    "depends_on_past": False,
    "retries": 2,
    "retry_delay": timedelta(seconds=15),
}

with DAG(
    dag_id="retail_dw_clickhouse_pipeline",
    default_args=default_args,
    description="4-stage Retail ETL (PostgreSQL OLTP -> ClickHouse OLAP) with Retry & Backfill",
    schedule="@daily",
    start_date=datetime(2025, 1, 1),
    end_date=datetime(2025, 1, 3),
    catchup=False,
    max_active_runs=1,
    params={
        "dataset": Param("standard", enum=["dev", "standard"]),
        "batch_override": Param("auto", enum=["auto", "01", "02", "03"]),
    },
    tags=["retail", "oltp-postgres", "olap-clickhouse"],
) as dag:

    t1_ingest = BashOperator(
        task_id="ingest_raw_to_oltp",
        bash_command=f"python /app/etl/ingest.py --dataset {{{{ params.dataset }}}} --batch {BATCH_EXPR}",
    )

    t2_validate = BashOperator(
        task_id="validate_data_quality",
        bash_command="python /app/etl/quality_fixture_test.py --dataset {{ params.dataset }}",
    )

    t3_transform = BashOperator(
        task_id="transform_oltp_to_clickhouse",
        bash_command=f"python /app/etl/transform_olap.py --dataset {{{{ params.dataset }}}} --batch {BATCH_EXPR}",
    )

    t4_reconcile = BashOperator(
        task_id="reconcile_financials",
        bash_command="python /app/etl/reconcile.py --dataset {{ params.dataset }}",
    )

    t1_ingest >> t2_validate >> t3_transform >> t4_reconcile
