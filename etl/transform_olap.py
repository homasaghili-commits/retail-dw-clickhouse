#!/usr/bin/env python3
import argparse
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import psycopg2
import clickhouse_connect

PG_HOST = os.getenv("POSTGRES_HOST", "rch_postgres")
PG_PORT = 5432
PG_USER = os.getenv("POSTGRES_USER", "retail_user")
PG_PASS = os.getenv("POSTGRES_PASSWORD", "change_me_securely")

CH_HOST = os.getenv("CLICKHOUSE_HOST", "rch_clickhouse")
CH_PORT = 8123
CH_USER = os.getenv("CLICKHOUSE_USER", "retail_olap")
CH_PASS = os.getenv("CLICKHOUSE_PASSWORD", "change_me_securely")

# Generic epoch boundaries valid for any historical or future dataset
EPOCH_START_TS = datetime(1970, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
OPEN_END_TS = datetime(2099, 12, 31, 23, 59, 59, tzinfo=timezone.utc)

def get_pg(db_name: str):
    return psycopg2.connect(host=PG_HOST, port=PG_PORT, user=PG_USER, password=PG_PASS, dbname=db_name)

def get_ch(db_name: str):
    admin = clickhouse_connect.get_client(host=CH_HOST, port=CH_PORT, username=CH_USER, password=CH_PASS)
    admin.command(f"CREATE DATABASE IF NOT EXISTS {db_name}")
    admin.close()
    return clickhouse_connect.get_client(host=CH_HOST, port=CH_PORT, username=CH_USER, password=CH_PASS, database=db_name)

def init_olap_schema(ch):
    ddl = Path("/app/sql/olap/01_star_schema.sql").read_text(encoding="utf-8")
    for stmt in ddl.split(";"):
        s = stmt.strip()
        if s:
            ch.command(s)

def load_dimensions(pg, ch):
    t0 = time.time()

    # 1. dim_date (100% dynamic based on actual min/max dates in OLTP)
    ch.command("TRUNCATE TABLE dim_date")
    with pg.cursor() as cur:
        cur.execute("""
            SELECT
                LEAST(
                    COALESCE((SELECT MIN(order_ts AT TIME ZONE 'UTC')::date FROM oltp.orders), CURRENT_DATE),
                    COALESCE((SELECT MIN(return_ts AT TIME ZONE 'UTC')::date FROM oltp.returns), CURRENT_DATE)
                ),
                GREATEST(
                    COALESCE((SELECT MAX(order_ts AT TIME ZONE 'UTC')::date FROM oltp.orders), CURRENT_DATE),
                    COALESCE((SELECT MAX(return_ts AT TIME ZONE 'UTC')::date FROM oltp.returns), CURRENT_DATE)
                );
        """)
        min_d, max_d = cur.fetchone()
        cur.execute("""
            SELECT (order_ts AT TIME ZONE 'UTC')::date AS d, MIN(batch_id)
            FROM oltp.orders
            GROUP BY 1;
        """)
        date_batch_map = {r[0]: r[1] for r in cur.fetchall()}

    dates = []
    curr = min_d
    while curr <= max_d:
        b = date_batch_map.get(curr, "N/A")
        dates.append([int(curr.strftime("%Y%m%d")), curr, curr.year, curr.month, curr.day, b])
        curr += timedelta(days=1)
    ch.insert("dim_date", dates, column_names=["date_sk", "full_date", "year", "month", "day", "batch_id"])

    # 2. dim_store
    ch.command("TRUNCATE TABLE dim_store")
    with pg.cursor() as cur:
        cur.execute("SELECT store_id, channel, region FROM oltp.stores ORDER BY store_id;")
        stores = cur.fetchall()
    store_map = {}
    store_rows = []
    for sk, (sid, chn, reg) in enumerate(stores, start=1):
        store_map[sid] = sk
        store_rows.append([sk, sid, chn, reg])
    ch.insert("dim_store", store_rows, column_names=["store_sk", "store_id", "channel", "region"])

    # 3. dim_product
    ch.command("TRUNCATE TABLE dim_product")
    with pg.cursor() as cur:
        cur.execute("SELECT product_id, category, product_name FROM oltp.products ORDER BY product_id;")
        prods = cur.fetchall()
    prod_map = {}
    prod_rows = []
    for sk, (pid, cat, pname) in enumerate(prods, start=1):
        prod_map[pid] = sk
        prod_rows.append([sk, pid, cat, pname])
    ch.insert("dim_product", prod_rows, column_names=["product_sk", "product_id", "category", "product_name"])

    # 4. dim_customer (Generic SCD Type 2 for ANY number of changes & ANY timeline)
    ch.command("TRUNCATE TABLE dim_customer")
    with pg.cursor() as cur:
        cur.execute("SELECT customer_id, segment, region FROM oltp.customers ORDER BY customer_id;")
        custs = cur.fetchall()
        cur.execute("""
            SELECT customer_id, segment, effective_ts
            FROM oltp.customer_changes
            ORDER BY customer_id, effective_ts;
        """)
        changes = {}
        for cid, new_seg, eff_ts in cur.fetchall():
            changes.setdefault(cid, []).append((new_seg, eff_ts.astimezone(timezone.utc)))

    cust_versions = {}
    cust_rows = []
    sk = 0
    for cid, init_seg, reg in custs:
        # Filter out no-op consecutive changes (same segment) while keeping genuine transitions
        effective_changes = []
        last_seg = init_seg
        for new_seg, eff_ts in changes.get(cid, []):
            if new_seg != last_seg:
                effective_changes.append((new_seg, eff_ts))
                last_seg = new_seg

        if not effective_changes:
            sk += 1
            cust_rows.append([sk, cid, init_seg, reg, EPOCH_START_TS, OPEN_END_TS, 1])
            cust_versions[cid] = [(EPOCH_START_TS, OPEN_END_TS, sk)]
        else:
            first_eff = effective_changes[0][1]
            sk += 1
            cust_rows.append([sk, cid, init_seg, reg, EPOCH_START_TS, first_eff, 0])
            vers = [(EPOCH_START_TS, first_eff, sk)]
            for idx, (new_seg, eff_ts) in enumerate(effective_changes):
                next_eff = effective_changes[idx + 1][1] if idx + 1 < len(effective_changes) else OPEN_END_TS
                is_curr = 1 if idx + 1 == len(effective_changes) else 0
                sk += 1
                cust_rows.append([sk, cid, new_seg, reg, eff_ts, next_eff, is_curr])
                vers.append((eff_ts, next_eff, sk))
            cust_versions[cid] = vers

    chunk = 50000
    for i in range(0, len(cust_rows), chunk):
        ch.insert(
            "dim_customer",
            cust_rows[i:i + chunk],
            column_names=["customer_sk", "customer_id", "segment", "region", "valid_from", "valid_to", "is_current"],
        )

    print(
        f"[INFO] Dimensions loaded (dates={len(dates)} [{min_d}..{max_d}], "
        f"stores={len(store_rows)}, products={len(prod_rows)}, "
        f"customer_versions={len(cust_rows)}) in {time.time() - t0:.2f}s"
    )
    return store_map, prod_map, cust_versions

def resolve_customer_sk(cust_versions, cid: str, ts: datetime) -> int:
    for v_from, v_to, sk in cust_versions[cid]:
        if v_from <= ts < v_to:
            return sk
    raise ValueError(f"No SCD2 version for customer={cid} at ts={ts}")

def load_facts_for_batch(pg, ch, dataset_mode: str, batch_id: str, store_map, prod_map, cust_versions):
    t0 = time.time()

    ch.command(f"ALTER TABLE fact_sales DROP PARTITION '{batch_id}'")
    ch.command(f"ALTER TABLE fact_returns DROP PARTITION '{batch_id}'")

    sales_count = 0
    with pg.cursor(name=f"cur_sales_{batch_id}") as cur:
        cur.itersize = 50000
        cur.execute("""
            SELECT l.line_id, l.order_id, o.order_ts, o.customer_id, l.product_id, o.store_id,
                   l.quantity, l.unit_price_minor, l.unit_discount_minor, l.unit_cost_minor
            FROM oltp.order_lines l
            JOIN oltp.orders o ON o.order_id = l.order_id
            WHERE l.batch_id = %s;
        """, (batch_id,))

        cols = [
            "line_id", "order_id", "order_ts", "order_date_sk", "customer_sk", "product_sk", "store_sk",
            "batch_id", "quantity", "unit_price_minor", "unit_discount_minor", "unit_cost_minor",
            "sales_after_discount_minor", "sales_cost_minor"
        ]
        while True:
            rows = cur.fetchmany(50000)
            if not rows:
                break
            out = []
            for line_id, order_id, order_ts, cid, pid, sid, qty, price, disc, cost in rows:
                ots = order_ts.astimezone(timezone.utc)
                date_sk = ots.year * 10000 + ots.month * 100 + ots.day
                c_sk = resolve_customer_sk(cust_versions, cid, ots)
                sad = qty * (price - disc)
                scost = qty * cost
                out.append([
                    line_id, order_id, ots, date_sk, c_sk, prod_map[pid], store_map[sid],
                    batch_id, qty, price, disc, cost, sad, scost
                ])
            ch.insert("fact_sales", out, column_names=cols)
            sales_count += len(out)

    ret_count = 0
    with pg.cursor(name=f"cur_returns_{batch_id}") as cur:
        cur.itersize = 50000
        cur.execute("""
            SELECT r.return_id, r.line_id, o.order_id, r.return_ts, o.order_ts,
                   l.batch_id AS sale_batch_id, o.customer_id, l.product_id, o.store_id,
                   r.quantity AS return_qty, l.unit_price_minor, l.unit_discount_minor, l.unit_cost_minor
            FROM oltp.returns r
            JOIN oltp.order_lines l ON l.line_id = r.line_id
            JOIN oltp.orders o ON o.order_id = l.order_id
            WHERE r.batch_id = %s;
        """, (batch_id,))

        rcols = [
            "return_id", "line_id", "order_id", "return_ts", "return_date_sk", "sale_date_sk",
            "sale_batch_id", "return_batch_id", "customer_sk", "product_sk", "store_sk",
            "return_quantity", "refund_minor", "returned_item_cost_minor"
        ]
        while True:
            rows = cur.fetchmany(50000)
            if not rows:
                break
            out = []
            for ret_id, line_id, order_id, ret_ts, order_ts, s_batch, cid, pid, sid, rqty, price, disc, cost in rows:
                rts = ret_ts.astimezone(timezone.utc)
                ots = order_ts.astimezone(timezone.utc)
                r_date_sk = rts.year * 10000 + rts.month * 100 + rts.day
                s_date_sk = ots.year * 10000 + ots.month * 100 + ots.day
                orig_c_sk = resolve_customer_sk(cust_versions, cid, ots)
                refund = rqty * (price - disc)
                rcost = rqty * cost
                out.append([
                    ret_id, line_id, order_id, rts, r_date_sk, s_date_sk,
                    s_batch, batch_id, orig_c_sk, prod_map[pid], store_map[sid],
                    rqty, refund, rcost
                ])
            ch.insert("fact_returns", out, column_names=rcols)
            ret_count += len(out)

    dur = round(time.time() - t0, 3)
    with pg.cursor() as cur:
        cur.execute("""
            INSERT INTO ops.pipeline_runs (
                dataset_mode, batch_id, stage, input_rows, valid_rows, duration_sec, status
            ) VALUES (%s, %s, 'TRANSFORM_OLAP', %s, %s, %s, 'SUCCESS');
        """, (dataset_mode, batch_id, sales_count + ret_count, sales_count + ret_count, dur))
    pg.commit()
    print(f"[INFO] OLAP Batch {batch_id} ({dataset_mode}): fact_sales={sales_count:,d}, fact_returns={ret_count:,d} in {dur}s")

def verify_scd2(pg, ch):
    with pg.cursor() as cur:
        cur.execute("SELECT COUNT(DISTINCT customer_id) FROM oltp.customers;")
        expected_customers = cur.fetchone()[0]
        cur.execute("SELECT COUNT(DISTINCT customer_id) FROM oltp.customer_changes;")
        expected_changed = cur.fetchone()[0]

    overlaps = ch.query("""
        SELECT count()
        FROM dim_customer a
        JOIN dim_customer b
          ON a.customer_id = b.customer_id
        WHERE a.customer_sk != b.customer_sk
          AND a.valid_from < b.valid_to
          AND b.valid_from < a.valid_to
    """).result_rows[0][0]

    changed_customers = ch.query("""
        SELECT count() FROM (
            SELECT customer_id FROM dim_customer GROUP BY customer_id HAVING count() > 1
        )
    """).result_rows[0][0]

    current_rows = ch.query("SELECT count() FROM dim_customer WHERE is_current = 1").result_rows[0][0]

    print("\n=== SCD TYPE 2 VERIFICATION (DYNAMIC) ===")
    print(f"  Overlapping intervals    : {overlaps} (expected 0) -> {'PASS' if overlaps == 0 else 'FAIL'}")
    print(f"  Changed customers (>1v)  : {changed_customers} (expected {expected_changed}) -> {'PASS' if changed_customers == expected_changed else 'FAIL'}")
    print(f"  Active current rows (=1) : {current_rows} (expected {expected_customers}) -> {'PASS' if current_rows == expected_customers else 'FAIL'}")
    assert overlaps == 0 and changed_customers == expected_changed and current_rows == expected_customers, "SCD2 verification failed!"

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", choices=["dev", "standard"], default="dev")
    p.add_argument("--batch", choices=["01", "02", "03", "all"], default="all")
    args = p.parse_args()

    pg = get_pg(f"retail_oltp_{args.dataset}")
    ch = get_ch(f"retail_olap_{args.dataset}")
    try:
        init_olap_schema(ch)
        store_map, prod_map, cust_versions = load_dimensions(pg, ch)
        if args.batch == "all":
            with pg.cursor() as cur:
                cur.execute("SELECT DISTINCT batch_id FROM oltp.order_lines ORDER BY batch_id;")
                batches = [r[0] for r in cur.fetchall()]
        else:
            batches = [args.batch]
        for b in batches:
            load_facts_for_batch(pg, ch, args.dataset, b, store_map, prod_map, cust_versions)
        verify_scd2(pg, ch)
    finally:
        pg.close()
        ch.close()

if __name__ == "__main__":
    main()
