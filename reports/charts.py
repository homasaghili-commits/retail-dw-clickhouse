#!/usr/bin/env python3
import argparse
import os
from pathlib import Path
import clickhouse_connect
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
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
    out_dir = Path("/app/reports/charts")
    out_dir.mkdir(parents=True, exist_ok=True)

    # Chart 1: Net Sales & Gross Profit by Channel and Category (in Major Units = minor / 100)
    q1 = """
    WITH s AS (
        SELECT st.channel, p.category,
               sum(f.sales_after_discount_minor) AS sad, sum(f.sales_cost_minor) AS sc
        FROM fact_sales f
        JOIN dim_store st ON st.store_sk = f.store_sk
        JOIN dim_product p ON p.product_sk = f.product_sk
        GROUP BY st.channel, p.category
    ),
    r AS (
        SELECT st.channel, p.category,
               sum(r.refund_minor) AS ref, sum(r.returned_item_cost_minor) AS rc
        FROM fact_returns r
        JOIN dim_store st ON st.store_sk = r.store_sk
        JOIN dim_product p ON p.product_sk = r.product_sk
        GROUP BY st.channel, p.category
    )
    SELECT concat(s.channel, ' - ', s.category) AS label,
           (s.sad - coalesce(r.ref, 0)) / 100.0 AS net_sales,
           ((s.sad - coalesce(r.ref, 0)) - (s.sc - coalesce(r.rc, 0))) / 100.0 AS gross_profit
    FROM s LEFT JOIN r ON r.channel = s.channel AND r.category = s.category
    ORDER BY net_sales DESC
    """
    df1 = pd.DataFrame(ch.query(q1).result_rows, columns=["label", "net_sales", "gross_profit"])
    fig, ax = plt.subplots(figsize=(11, 5.5))
    x = range(len(df1))
    w = 0.38
    ax.bar([i - w/2 for i in x], df1["net_sales"] / 1e6, width=w, label="Net Sales (M)", color="#1f77b4")
    ax.bar([i + w/2 for i in x], df1["gross_profit"] / 1e6, width=w, label="Gross Profit (M)", color="#2ca02c")
    ax.set_xticks(list(x))
    ax.set_xticklabels(df1["label"], rotation=25, ha="right")
    ax.set_ylabel("Amount (Million Major Units)")
    ax.set_title(f"Net Sales vs Gross Profit by Channel & Category ({args.dataset})")
    ax.legend()
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    plt.tight_layout()
    c1 = out_dir / "01_net_sales_profit_channel_category.png"
    plt.savefig(c1, dpi=300)
    plt.close()

    # Chart 2: Daily Sales After Discount vs Refunds Trend
    q2 = """
    WITH ds AS (
        SELECT d.full_date AS dt, sum(f.sales_after_discount_minor) / 100.0 AS sales
        FROM fact_sales f
        JOIN dim_date d ON d.date_sk = f.order_date_sk
        GROUP BY dt
    ),
    dr AS (
        SELECT d.full_date AS dt, sum(r.refund_minor) / 100.0 AS refunds
        FROM fact_returns r
        JOIN dim_date d ON d.date_sk = r.return_date_sk
        GROUP BY dt
    )
    SELECT ds.dt, ds.sales, coalesce(dr.refunds, 0) AS refunds
    FROM ds LEFT JOIN dr ON dr.dt = ds.dt
    ORDER BY ds.dt
    """
    df2 = pd.DataFrame(ch.query(q2).result_rows, columns=["dt", "sales", "refunds"])
    fig, ax1 = plt.subplots(figsize=(11, 5))
    ax1.plot(df2["dt"], df2["sales"] / 1e6, color="#1f77b4", linewidth=2, label="Daily Sales (M)")
    ax1.set_ylabel("Sales (Million Major Units)", color="#1f77b4")
    ax1.set_xlabel("Date")
    ax2 = ax1.twinx()
    ax2.plot(df2["dt"], df2["refunds"] / 1e6, color="#d62728", linestyle="--", linewidth=1.8, label="Daily Refunds (M)")
    ax2.set_ylabel("Refunds (Million Major Units)", color="#d62728")
    ax1.set_title(f"Daily Sales & Refunds Trend ({args.dataset})")
    ax1.grid(True, linestyle="--", alpha=0.35)
    fig.autofmt_xdate()
    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="upper left")
    plt.tight_layout()
    c2 = out_dir / "02_daily_sales_refunds_trend.png"
    plt.savefig(c2, dpi=300)
    plt.close()

    # Chart 3: Return Rate (%) by Product Category & Sale Batch Cohort
    q3 = """
    WITH s AS (
        SELECT f.batch_id AS cohort, p.category, sum(f.quantity) AS sold_units
        FROM fact_sales f
        JOIN dim_product p ON p.product_sk = f.product_sk
        GROUP BY cohort, p.category
    ),
    r AS (
        SELECT r.sale_batch_id AS cohort, p.category, sum(r.return_quantity) AS ret_units
        FROM fact_returns r
        JOIN dim_product p ON p.product_sk = r.product_sk
        GROUP BY cohort, p.category
    )
    SELECT s.cohort, s.category, round(coalesce(r.ret_units, 0) * 100.0 / s.sold_units, 2) AS return_rate_pct
    FROM s LEFT JOIN r ON r.cohort = s.cohort AND r.category = s.category
    ORDER BY s.cohort, s.category
    """
    df3 = pd.DataFrame(ch.query(q3).result_rows, columns=["cohort", "category", "return_rate_pct"])
    piv = df3.pivot(index="category", columns="cohort", values="return_rate_pct")
    ax = piv.plot(kind="bar", figsize=(10, 5), colormap="viridis")
    ax.set_ylabel("Return Rate (%)")
    ax.set_xlabel("Product Category")
    ax.set_title(f"Order Cohort Return Rate by Category & Sale Batch ({args.dataset})")
    ax.legend(title="Sale Batch")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    plt.xticks(rotation=0)
    plt.tight_layout()
    c3 = out_dir / "03_return_rate_cohort_category.png"
    plt.savefig(c3, dpi=300)
    plt.close()

    ch.close()
    print(f"[OK] Generated 3 charts in {out_dir}:")
    for c in [c1, c2, c3]:
        print(f"  - {c.name} ({c.stat().st_size:,d} bytes)")

if __name__ == "__main__":
    main()
