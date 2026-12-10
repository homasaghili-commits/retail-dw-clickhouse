#!/usr/bin/env python3
import os
import time
import psycopg2
import clickhouse_connect

PG_HOST = os.getenv("POSTGRES_HOST", "rch_postgres")
PG_USER = os.getenv("POSTGRES_USER", "retail_user")
PG_PASS = os.getenv("POSTGRES_PASSWORD", "change_me_securely")

CH_HOST = os.getenv("CLICKHOUSE_HOST", "rch_clickhouse")
CH_USER = os.getenv("CLICKHOUSE_USER", "retail_olap")
CH_PASS = os.getenv("CLICKHOUSE_PASSWORD", "change_me_securely")

PG_QUERY = """
SELECT st.channel, p.category,
       SUM(l.quantity * (l.unit_price_minor - l.unit_discount_minor)) AS sales_minor,
       COUNT(DISTINCT l.order_id) AS distinct_orders
FROM oltp.order_lines l
JOIN oltp.orders o ON o.order_id = l.order_id
JOIN oltp.stores st ON st.store_id = o.store_id
JOIN oltp.products p ON p.product_id = l.product_id
WHERE o.order_ts >= '2025-01-21T00:00:00Z' AND o.order_ts < '2025-02-10T00:00:00Z'
GROUP BY st.channel, p.category
ORDER BY sales_minor DESC;
"""

CH_QUERY = """
SELECT st.channel, p.category,
       sum(f.sales_after_discount_minor) AS sales_minor,
       uniqExact(f.order_id) AS distinct_orders
FROM fact_sales f
JOIN dim_store st ON st.store_sk = f.store_sk
JOIN dim_product p ON p.product_sk = f.product_sk
WHERE f.order_date_sk >= 20250121 AND f.order_date_sk < 20250210
GROUP BY st.channel, p.category
ORDER BY sales_minor DESC
"""

def run_pg_explain(conn, label: str):
    t0 = time.perf_counter()
    with conn.cursor() as cur:
        cur.execute("EXPLAIN ANALYZE " + PG_QUERY)
        plan = [r[0] for r in cur.fetchall()]
    elapsed = (time.perf_counter() - t0) * 1000
    print(f"\n=== {label} ({elapsed:.1f} ms) ===")
    for line in plan[:10]:
        print(" ", line)
    for line in plan[-2:]:
        print(" ", line)
    return elapsed

def main():
    pg = psycopg2.connect(host=PG_HOST, port=5432, user=PG_USER, password=PG_PASS, dbname="retail_oltp_standard")
    pg.autocommit = True

    # Ensure no extra indexes exist first
    with pg.cursor() as cur:
        cur.execute("DROP INDEX IF EXISTS oltp.idx_orders_ts_store;")
        cur.execute("DROP INDEX IF EXISTS oltp.idx_lines_order_prod;")

    t_pg_no_idx = run_pg_explain(pg, "1) PostgreSQL OLTP - BEFORE Index")

    # Add Composite Indexes
    with pg.cursor() as cur:
        cur.execute("CREATE INDEX idx_orders_ts_store ON oltp.orders (order_ts, store_id, order_id);")
        cur.execute("CREATE INDEX idx_lines_order_prod ON oltp.order_lines (order_id, product_id);")
        cur.execute("ANALYZE oltp.orders; ANALYZE oltp.order_lines;")

    t_pg_idx = run_pg_explain(pg, "2) PostgreSQL OLTP - AFTER Composite Index")
    pg.close()

    # ClickHouse OLAP
    ch = clickhouse_connect.get_client(host=CH_HOST, port=8123, username=CH_USER, password=CH_PASS, database="retail_olap_standard")
    t0 = time.perf_counter()
    ch.query(CH_QUERY)
    t_ch = (time.perf_counter() - t0) * 1000
    plan_ch = [r[0] for r in ch.query("EXPLAIN indexes = 1 " + CH_QUERY).result_rows]
    print(f"\n=== 3) ClickHouse OLAP Columnar MergeTree ({t_ch:.1f} ms) ===")
    for line in plan_ch[:14]:
        print(" ", line)
    ch.close()

    print("\n================ OPTIMIZATION SUMMARY (standard 1M rows) ================")
    print(f"  PostgreSQL (Before Index) : {t_pg_no_idx:8.1f} ms")
    print(f"  PostgreSQL (After Index)  : {t_pg_idx:8.1f} ms")
    print(f"  ClickHouse (Columnar OLAP): {t_ch:8.1f} ms  ({t_pg_no_idx / max(t_ch, 0.1):.1f}x faster than unindexed PG)")

if __name__ == "__main__":
    main()
