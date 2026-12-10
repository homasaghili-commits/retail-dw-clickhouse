#!/usr/bin/env python3
import gzip
import json
import os
from pathlib import Path
import psycopg2
import clickhouse_connect

PG_HOST = os.getenv("POSTGRES_HOST", "rch_postgres")
PG_USER = os.getenv("POSTGRES_USER", "retail_user")
PG_PASS = os.getenv("POSTGRES_PASSWORD", "change_me_securely")
CH_HOST = os.getenv("CLICKHOUSE_HOST", "rch_clickhouse")
CH_USER = os.getenv("CLICKHOUSE_USER", "retail_olap")
CH_PASS = os.getenv("CLICKHOUSE_PASSWORD", "change_me_securely")

def main():
    pg = psycopg2.connect(host=PG_HOST, port=5432, user=PG_USER, password=PG_PASS, dbname="retail_oltp_standard")
    ch = clickhouse_connect.get_client(host=CH_HOST, port=8123, username=CH_USER, password=CH_PASS, database="retail_olap_standard")

    # Pick a high-value trace record: a VIP-changed customer who bought in Batch 01 and returned in Batch 02!
    with pg.cursor() as cur:
        cur.execute("""
            SELECT l.line_id, l.order_id, o.customer_id, l.batch_id, r.return_id, r.batch_id
            FROM oltp.order_lines l
            JOIN oltp.orders o ON o.order_id = l.order_id
            JOIN oltp.returns r ON r.line_id = l.line_id
            JOIN oltp.customer_changes cc ON cc.customer_id = o.customer_id
            WHERE l.batch_id = '01' AND r.batch_id = '02'
            LIMIT 1;
        """)
        line_id, order_id, cust_id, s_batch, ret_id, r_batch = cur.fetchone()

    print(f"================ END-TO-END RECORD TRACE: {line_id} ================")
    print(f"Selected: line_id={line_id} | order_id={order_id} | customer={cust_id} | sale_batch={s_batch} -> return_batch={r_batch}\n")

    # 1. RAW FILE
    std_dir = Path("/app/data/standard")
    raw_found = None
    for fname in [f"pos_batch_{s_batch}.csv.gz", f"online_batch_{s_batch}.jsonl.gz"]:
        with gzip.open(std_dir / fname, "rt", encoding="utf-8") as f:
            for line in f:
                if line_id in line:
                    raw_found = (fname, line.strip())
                    break
        if raw_found:
            break
    print(f"[1. RAW ZONE] File: {raw_found[0]}")
    print(f"    Raw Line: {raw_found[1]}\n")

    # 2. POSTGRESQL OLTP
    with pg.cursor() as cur:
        cur.execute("""
            SELECT l.line_id, o.order_ts, o.customer_id, l.product_id, o.store_id,
                   l.quantity, l.unit_price_minor, l.unit_discount_minor, l.unit_cost_minor
            FROM oltp.order_lines l JOIN oltp.orders o ON o.order_id = l.order_id
            WHERE l.line_id = %s;
        """, (line_id,))
        oltp_sale = cur.fetchone()
        cur.execute("SELECT return_id, return_ts, quantity, batch_id FROM oltp.returns WHERE line_id = %s;", (line_id,))
        oltp_ret = cur.fetchone()
    print(f"[2. POSTGRESQL OLTP]")
    print(f"    oltp.order_lines: {oltp_sale}")
    print(f"    oltp.returns    : {oltp_ret}\n")

    # 3. CLICKHOUSE SCD2 DIMENSION
    scd_rows = ch.query(f"""
        SELECT customer_sk, customer_id, segment, valid_from, valid_to, is_current
        FROM dim_customer WHERE customer_id = '{cust_id}' ORDER BY valid_from
    """).result_rows
    print(f"[3. CLICKHOUSE dim_customer (SCD Type 2 versions for {cust_id})]")
    for r in scd_rows:
        print(f"    {r}")
    print()

    # 4. CLICKHOUSE FACTS & KPI CONTRIBUTION
    fs = ch.query(f"""
        SELECT line_id, customer_sk, quantity, sales_after_discount_minor, sales_cost_minor
        FROM fact_sales WHERE line_id = '{line_id}'
    """).result_rows[0]
    fr = ch.query(f"""
        SELECT return_id, customer_sk, sale_batch_id, return_batch_id, return_quantity, refund_minor, returned_item_cost_minor
        FROM fact_returns WHERE line_id = '{line_id}'
    """).result_rows[0]
    net_sales = fs[3] - fr[5]
    net_cost = fs[4] - fr[6]
    gross_profit = net_sales - net_cost

    print(f"[4. CLICKHOUSE STAR SCHEMA FACTS]")
    print(f"    fact_sales  : {fs}")
    print(f"    fact_returns: {fr}")
    print(f"    -> Notice: fact_returns.customer_sk ({fr[1]}) == fact_sales.customer_sk ({fs[1]}) (Original Batch-01 Segment, NOT VIP!)\n")
    print(f"[5. FINAL FINANCIAL KPI CONTRIBUTION (minor units)]")
    print(f"    sales_after_discount = {fs[3]:,d} | refund = {fr[5]:,d} -> net_sales = {net_sales:,d}")
    print(f"    sales_cost           = {fs[4]:,d} | returned_cost = {fr[6]:,d} -> net_cost = {net_cost:,d}")
    print(f"    gross_profit         = {gross_profit:,d}")

    pg.close()
    ch.close()

if __name__ == "__main__":
    main()
