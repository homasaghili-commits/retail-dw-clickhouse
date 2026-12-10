#!/usr/bin/env python3
import argparse
import csv
import gzip
import io
import json
import os
import time
from pathlib import Path
import psycopg2

PG_HOST = os.getenv("POSTGRES_HOST", "rch_postgres")
PG_PORT = 5432
PG_USER = os.getenv("POSTGRES_USER", "retail_user")
PG_PASS = os.getenv("POSTGRES_PASSWORD", "change_me_securely")
ADMIN_DB = os.getenv("POSTGRES_DB", "retail_oltp")

def ensure_database(db_name: str):
    conn = psycopg2.connect(host=PG_HOST, port=PG_PORT, user=PG_USER, password=PG_PASS, dbname=ADMIN_DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
        if not cur.fetchone():
            cur.execute(f'CREATE DATABASE "{db_name}"')
            print(f"[INFO] Created database {db_name}")
    conn.close()

def get_conn(db_name: str):
    return psycopg2.connect(host=PG_HOST, port=PG_PORT, user=PG_USER, password=PG_PASS, dbname=db_name)

def init_schema(conn):
    ddl = Path("/app/sql/oltp/01_init_schema.sql").read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(ddl)
    conn.commit()

def copy_csv_to_temp(cur, temp_table: str, cols: list[str], rows_iter):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    count = 0
    for r in rows_iter:
        writer.writerow(r)
        count += 1
    buf.seek(0)
    if count > 0:
        cur.copy_expert(f"COPY {temp_table} ({','.join(cols)}) FROM STDIN WITH (FORMAT csv)", buf)
    return count

def load_references(conn, data_dir: Path):
    t0 = time.time()
    with conn.cursor() as cur:
        # Customers
        cur.execute("CREATE TEMP TABLE tmp_c (LIKE oltp.customers) ON COMMIT DROP;")
        with (data_dir / "customers.csv").open("r", encoding="utf-8") as f:
            r = csv.reader(f); next(r)
            copy_csv_to_temp(cur, "tmp_c", ["customer_id", "segment", "region"], r)
        cur.execute("INSERT INTO oltp.customers SELECT * FROM tmp_c ON CONFLICT (customer_id) DO NOTHING;")

        # Products
        cur.execute("CREATE TEMP TABLE tmp_p (LIKE oltp.products) ON COMMIT DROP;")
        with (data_dir / "products.csv").open("r", encoding="utf-8") as f:
            r = csv.reader(f); next(r)
            copy_csv_to_temp(cur, "tmp_p", ["product_id", "category", "product_name"], r)
        cur.execute("INSERT INTO oltp.products SELECT * FROM tmp_p ON CONFLICT (product_id) DO NOTHING;")

        # Stores
        cur.execute("CREATE TEMP TABLE tmp_s (LIKE oltp.stores) ON COMMIT DROP;")
        with (data_dir / "stores.csv").open("r", encoding="utf-8") as f:
            r = csv.reader(f); next(r)
            copy_csv_to_temp(cur, "tmp_s", ["store_id", "channel", "region"], r)
        cur.execute("INSERT INTO oltp.stores SELECT * FROM tmp_s ON CONFLICT (store_id) DO NOTHING;")

        # Customer Changes
        cur.execute("CREATE TEMP TABLE tmp_cc (LIKE oltp.customer_changes) ON COMMIT DROP;")
        with (data_dir / "customer_changes.csv").open("r", encoding="utf-8") as f:
            r = csv.reader(f); next(r)
            copy_csv_to_temp(cur, "tmp_cc", ["customer_id", "segment", "effective_ts"], r)
        cur.execute("INSERT INTO oltp.customer_changes SELECT * FROM tmp_cc ON CONFLICT (customer_id, effective_ts) DO NOTHING;")

    conn.commit()
    print(f"[INFO] Reference tables loaded in {time.time() - t0:.2f}s")

def load_batch(conn, data_dir: Path, dataset_mode: str, batch_id: str):
    t0 = time.time()
    pos_file = data_dir / f"pos_batch_{batch_id}.csv.gz"
    online_file = data_dir / f"online_batch_{batch_id}.jsonl.gz"
    ret_file = data_dir / f"returns_batch_{batch_id}.csv.gz"

    with conn.cursor() as cur:
        cur.execute("""
            CREATE TEMP TABLE tmp_sales (
                line_id VARCHAR(30), order_id VARCHAR(30), order_ts TIMESTAMPTZ,
                customer_id VARCHAR(20), product_id VARCHAR(20), store_id VARCHAR(20),
                quantity INTEGER, unit_price_minor BIGINT, unit_discount_minor BIGINT,
                unit_cost_minor BIGINT, batch_id VARCHAR(10)
            ) ON COMMIT DROP;
        """)

        def iter_sales():
            with gzip.open(pos_file, "rt", encoding="utf-8") as f:
                r = csv.reader(f); next(r)
                for row in r:
                    yield row + [batch_id]
            with gzip.open(online_file, "rt", encoding="utf-8") as f:
                for line in f:
                    d = json.loads(line)
                    yield [
                        d["line_id"], d["order_id"], d["order_ts"], d["customer_id"],
                        d["product_id"], d["store_id"], d["quantity"],
                        d["unit_price_minor"], d["unit_discount_minor"], d["unit_cost_minor"], batch_id
                    ]

        sales_cols = [
            "line_id", "order_id", "order_ts", "customer_id", "product_id", "store_id",
            "quantity", "unit_price_minor", "unit_discount_minor", "unit_cost_minor", "batch_id"
        ]
        in_sales = copy_csv_to_temp(cur, "tmp_sales", sales_cols, iter_sales())

        # Insert Orders (idempotent)
        cur.execute("""
            INSERT INTO oltp.orders (order_id, order_ts, customer_id, store_id, batch_id)
            SELECT DISTINCT ON (order_id) order_id, order_ts, customer_id, store_id, batch_id
            FROM tmp_sales
            ON CONFLICT (order_id) DO NOTHING;
        """)

        # Insert Order Lines (idempotent)
        cur.execute("""
            INSERT INTO oltp.order_lines (
                line_id, order_id, product_id, quantity,
                unit_price_minor, unit_discount_minor, unit_cost_minor, batch_id
            )
            SELECT line_id, order_id, product_id, quantity,
                   unit_price_minor, unit_discount_minor, unit_cost_minor, batch_id
            FROM tmp_sales
            ON CONFLICT (line_id) DO NOTHING;
        """)
        valid_sales = cur.rowcount
        dup_sales = in_sales - valid_sales

        # Returns
        cur.execute("""
            CREATE TEMP TABLE tmp_returns (
                return_id VARCHAR(30), line_id VARCHAR(30),
                return_ts TIMESTAMPTZ, quantity INTEGER, batch_id VARCHAR(10)
            ) ON COMMIT DROP;
        """)

        def iter_returns():
            with gzip.open(ret_file, "rt", encoding="utf-8") as f:
                r = csv.reader(f); next(r)
                for row in r:
                    yield row + [batch_id]

        in_ret = copy_csv_to_temp(cur, "tmp_returns", ["return_id", "line_id", "return_ts", "quantity", "batch_id"], iter_returns())
        cur.execute("""
            INSERT INTO oltp.returns (return_id, line_id, return_ts, quantity, batch_id)
            SELECT return_id, line_id, return_ts, quantity, batch_id
            FROM tmp_returns
            ON CONFLICT (return_id) DO NOTHING;
        """)
        valid_ret = cur.rowcount
        dup_ret = in_ret - valid_ret

        dur = round(time.time() - t0, 3)
        cur.execute("""
            INSERT INTO ops.pipeline_runs (
                dataset_mode, batch_id, stage, input_rows, valid_rows,
                duplicate_rows, rejected_rows, duration_sec, status
            ) VALUES (%s, %s, 'INGEST_OLTP', %s, %s, %s, 0, %s, 'SUCCESS');
        """, (dataset_mode, batch_id, in_sales + in_ret, valid_sales + valid_ret, dup_sales + dup_ret, dur))

    conn.commit()
    print(f"[INFO] Batch {batch_id} ({dataset_mode}): sales={in_sales} (inserted={valid_sales}, dup={dup_sales}), returns={in_ret} (inserted={valid_ret}, dup={dup_ret}) in {dur}s")

def verify_manifest(conn, data_dir: Path):
    manifest = json.loads((data_dir / "MANIFEST.json").read_text(encoding="utf-8"))["stats"]
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM oltp.order_lines;")
        c_lines = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM oltp.orders;")
        c_orders = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM oltp.returns;")
        c_returns = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM oltp.customers;")
        c_cust = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM oltp.products;")
        c_prod = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM oltp.customer_changes;")
        c_cc = cur.fetchone()[0]

    checks = [
        ("order_lines", c_lines, manifest["primary_rows"]),
        ("orders", c_orders, manifest["orders"]),
        ("returns", c_returns, manifest["returns"]),
        ("customers", c_cust, manifest["customers"]),
        ("products", c_prod, manifest["products"]),
        ("customer_changes", c_cc, manifest["customer_changes"]),
    ]
    print("\n=== MANIFEST COUNT VERIFICATION ===")
    all_ok = True
    for name, actual, expected in checks:
        status = "PASS" if actual == expected else "FAIL"
        if status == "FAIL":
            all_ok = False
        print(f"  {name:18s}: actual={actual:>10,d} | manifest={expected:>10,d} | {status}")
    if not all_ok:
        raise SystemExit(1)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", choices=["dev", "standard"], default="dev")
    p.add_argument("--batch", choices=["01", "02", "03", "all"], default="all")
    args = p.parse_args()

    db_name = f"retail_oltp_{args.dataset}"
    data_dir = Path("/app/data") / args.dataset
    ensure_database(db_name)
    conn = get_conn(db_name)
    try:
        init_schema(conn)
        load_references(conn, data_dir)
        batches = ["01", "02", "03"] if args.batch == "all" else [args.batch]
        for b in batches:
            load_batch(conn, data_dir, args.dataset, b)
        if args.batch == "all":
            verify_manifest(conn, data_dir)
    finally:
        conn.close()

if __name__ == "__main__":
    main()
