#!/usr/bin/env python3
import argparse
import os
from pathlib import Path
import clickhouse_connect
import pandas as pd

CH_HOST = os.getenv("CLICKHOUSE_HOST", "rch_clickhouse")
CH_USER = os.getenv("CLICKHOUSE_USER", "retail_olap")
CH_PASS = os.getenv("CLICKHOUSE_PASSWORD", "change_me_securely")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", choices=["dev", "standard"], default="standard")
    args = p.parse_args()

    ch = clickhouse_connect.get_client(
        host=CH_HOST, port=8123, username=CH_USER, password=CH_PASS, database=f"retail_olap_{args.dataset}"
    )
    sql_text = Path("/app/sql/queries/01_analytical_queries.sql").read_text(encoding="utf-8")
    queries = [q.strip() for q in sql_text.split(";") if q.strip()]

    titles = [
        "Q1: Net Sales & Gross Profit by Channel and Category",
        "Q2: Returns Attribution Matrix (Sale Batch vs Return Batch)",
        "Q3: Order Cohort Return Rate by Sale Batch",
        "Q4: SCD Type 2 Segment Attribution by Batch",
    ]
    pd.set_option("display.max_columns", 20)
    pd.set_option("display.width", 160)

    for title, q in zip(titles, queries):
        res = ch.query(q)
        df = pd.DataFrame(res.result_rows, columns=res.column_names)
        print(f"\n================ {title} ({args.dataset}) ================")
        print(df.to_string(index=False))

    ch.close()

if __name__ == "__main__":
    main()
