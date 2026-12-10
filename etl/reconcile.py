#!/usr/bin/env python3
import argparse
import os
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

def get_pg(dataset: str):
    return psycopg2.connect(host=PG_HOST, port=PG_PORT, user=PG_USER, password=PG_PASS, dbname=f"retail_oltp_{dataset}")

def get_ch(dataset: str):
    return clickhouse_connect.get_client(host=CH_HOST, port=CH_PORT, username=CH_USER, password=CH_PASS, database=f"retail_olap_{dataset}")

def fetch_pg_metrics(pg, level: str):
    if level == "total":
        s_grp, r_grp, key_expr_s, key_expr_r = "", "", "'ALL'", "'ALL'"
    elif level == "channel":
        s_grp, r_grp, key_expr_s, key_expr_r = "GROUP BY st.channel", "GROUP BY st.channel", "st.channel", "st.channel"
    elif level == "batch":
        s_grp, r_grp, key_expr_s, key_expr_r = "GROUP BY l.batch_id", "GROUP BY r.batch_id", "l.batch_id", "r.batch_id"
    else:
        raise ValueError(level)

    sql = f"""
    WITH sales AS (
        SELECT
            {key_expr_s} AS grp_key,
            SUM(l.quantity * (l.unit_price_minor - l.unit_discount_minor))::BIGINT AS sales_after_discount,
            SUM(l.quantity * l.unit_cost_minor)::BIGINT AS sales_cost,
            COUNT(DISTINCT l.order_id)::BIGINT AS distinct_orders,
            COUNT(DISTINCT o.customer_id)::BIGINT AS distinct_customers
        FROM oltp.order_lines l
        JOIN oltp.orders o ON o.order_id = l.order_id
        JOIN oltp.stores st ON st.store_id = o.store_id
        {s_grp}
    ),
    rets AS (
        SELECT
            {key_expr_r} AS grp_key,
            SUM(r.quantity * (l.unit_price_minor - l.unit_discount_minor))::BIGINT AS refund,
            SUM(r.quantity * l.unit_cost_minor)::BIGINT AS returned_cost
        FROM oltp.returns r
        JOIN oltp.order_lines l ON l.line_id = r.line_id
        JOIN oltp.orders o ON o.order_id = l.order_id
        JOIN oltp.stores st ON st.store_id = o.store_id
        {r_grp}
    )
    SELECT
        s.grp_key,
        s.sales_after_discount,
        COALESCE(r.refund, 0) AS refund,
        (s.sales_after_discount - COALESCE(r.refund, 0)) AS net_sales,
        (s.sales_cost - COALESCE(r.returned_cost, 0)) AS net_cost,
        ((s.sales_after_discount - COALESCE(r.refund, 0)) - (s.sales_cost - COALESCE(r.returned_cost, 0))) AS gross_profit,
        s.distinct_orders,
        s.distinct_customers
    FROM sales s
    LEFT JOIN rets r ON r.grp_key = s.grp_key
    ORDER BY s.grp_key;
    """
    with pg.cursor() as cur:
        cur.execute(sql)
        return {row[0]: tuple(int(x) for x in row[1:]) for row in cur.fetchall()}

def fetch_ch_metrics(ch, level: str):
    if level == "total":
        s_grp, r_grp, key_expr_s, key_expr_r = "", "", "'ALL'", "'ALL'"
    elif level == "channel":
        s_grp, r_grp, key_expr_s, key_expr_r = "GROUP BY st.channel", "GROUP BY st.channel", "st.channel", "st.channel"
    elif level == "batch":
        s_grp, r_grp, key_expr_s, key_expr_r = "GROUP BY f.batch_id", "GROUP BY r.return_batch_id", "f.batch_id", "r.return_batch_id"
    else:
        raise ValueError(level)

    sql = f"""
    WITH sales AS (
        SELECT
            {key_expr_s} AS grp_key,
            toInt64(sum(f.sales_after_discount_minor)) AS sales_after_discount,
            toInt64(sum(f.sales_cost_minor)) AS sales_cost,
            toInt64(uniqExact(f.order_id)) AS distinct_orders,
            toInt64(uniqExact(c.customer_id)) AS distinct_customers
        FROM fact_sales f
        JOIN dim_store st ON st.store_sk = f.store_sk
        JOIN dim_customer c ON c.customer_sk = f.customer_sk
        {s_grp}
    ),
    rets AS (
        SELECT
            {key_expr_r} AS grp_key,
            toInt64(sum(r.refund_minor)) AS refund,
            toInt64(sum(r.returned_item_cost_minor)) AS returned_cost
        FROM fact_returns r
        JOIN dim_store st ON st.store_sk = r.store_sk
        {r_grp}
    )
    SELECT
        s.grp_key,
        s.sales_after_discount,
        coalesce(r.refund, 0) AS refund,
        s.sales_after_discount - coalesce(r.refund, 0) AS net_sales,
        s.sales_cost - coalesce(r.returned_cost, 0) AS net_cost,
        (s.sales_after_discount - coalesce(r.refund, 0)) - (s.sales_cost - coalesce(r.returned_cost, 0)) AS gross_profit,
        s.distinct_orders,
        s.distinct_customers
    FROM sales s
    LEFT JOIN rets r ON r.grp_key = s.grp_key
    ORDER BY s.grp_key
    """
    rows = ch.query(sql).result_rows
    return {row[0]: tuple(int(x) for x in row[1:]) for row in rows}

def compare_level(pg, ch, level: str) -> bool:
    pg_res = fetch_pg_metrics(pg, level)
    ch_res = fetch_ch_metrics(ch, level)
    print(f"\n=== RECONCILIATION LEVEL: {level.upper()} (minor units) ===")
    header = f"{'KEY':<10} | {'NET_SALES (OLAP)':>18} | {'GROSS_PROFIT (OLAP)':>19} | {'ORDERS':>10} | {'MAX_DIFF':>8} | STATUS"
    print(header)
    print("-" * len(header))
    ok = True
    for k in sorted(set(pg_res.keys()) | set(ch_res.keys())):
        a = pg_res.get(k)
        b = ch_res.get(k)
        if a is None or b is None:
            ok = False
            print(f"{k:<10} | MISSING KEY | FAIL")
            continue
        diffs = [abs(x - y) for x, y in zip(a, b)]
        max_diff = max(diffs)
        status = "PASS" if max_diff == 0 else "FAIL"
        if max_diff != 0:
            ok = False
        print(f"{k:<10} | {b[2]:>18,d} | {b[4]:>19,d} | {b[5]:>10,d} | {max_diff:>8,d} | {status}")
    return ok

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", choices=["dev", "standard"], default="standard")
    args = p.parse_args()

    pg = get_pg(args.dataset)
    ch = get_ch(args.dataset)
    try:
        all_ok = True
        for lvl in ["total", "channel", "batch"]:
            if not compare_level(pg, ch, lvl):
                all_ok = False
        assert all_ok, "Financial reconciliation FAILED!"
        print(f"\n[PASS] Exact 0-diff financial reconciliation across TOTAL, CHANNEL, and BATCH for '{args.dataset}'!")
    finally:
        pg.close()
        ch.close()

if __name__ == "__main__":
    main()
