import os
from datetime import date
from typing import Optional
import clickhouse_connect
from fastapi import FastAPI, HTTPException, Query

app = FastAPI(title="Retail Analytics API (ClickHouse OLAP)", version="1.0.0")

def get_ch_client(dataset: str = "standard"):
    db_name = f"retail_olap_{dataset}"
    return clickhouse_connect.get_client(
        host=os.getenv("CLICKHOUSE_HOST", "rch_clickhouse"),
        port=8123,
        username=os.getenv("CLICKHOUSE_USER", "retail_olap"),
        password=os.getenv("CLICKHOUSE_PASSWORD", "change_me_securely"),
        database=db_name,
    )

@app.get("/health")
def health():
    try:
        client = get_ch_client("standard")
        client.command("SELECT 1")
        return {"status": "ok", "olap": "clickhouse", "database": "retail_olap_standard"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"ClickHouse unreachable: {e}")

@app.get("/api/v1/sales")
def get_sales_analytics(
    start_date: Optional[date] = Query(default=None, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[date] = Query(default=None, description="End date (YYYY-MM-DD)"),
    channel: Optional[str] = Query(default=None, pattern="^(POS|ONLINE)$", description="Channel: POS or ONLINE"),
    dataset: str = Query(default="standard", pattern="^(dev|standard)$"),
):
    client = get_ch_client(dataset)
    s_conds = ["1=1"]
    r_conds = ["1=1"]
    params = {}

    if start_date:
        s_sk = int(start_date.strftime("%Y%m%d"))
        s_conds.append("f.order_date_sk >= %(start_sk)s")
        r_conds.append("r.return_date_sk >= %(start_sk)s")
        params["start_sk"] = s_sk
    if end_date:
        e_sk = int(end_date.strftime("%Y%m%d"))
        s_conds.append("f.order_date_sk <= %(end_sk)s")
        r_conds.append("r.return_date_sk <= %(end_sk)s")
        params["end_sk"] = e_sk
    if channel:
        s_conds.append("st.channel = %(channel)s")
        r_conds.append("st.channel = %(channel)s")
        params["channel"] = channel

    sql = f"""
    WITH sales AS (
        SELECT
            st.channel,
            toInt64(sum(f.sales_after_discount_minor)) AS sales_after_discount_minor,
            toInt64(sum(f.sales_cost_minor)) AS sales_cost_minor,
            toInt64(sum(f.quantity)) AS sold_units,
            toInt64(uniqExact(f.order_id)) AS distinct_orders,
            toInt64(uniqExact(c.customer_id)) AS distinct_customers
        FROM fact_sales f
        JOIN dim_store st ON st.store_sk = f.store_sk
        JOIN dim_customer c ON c.customer_sk = f.customer_sk
        WHERE {' AND '.join(s_conds)}
        GROUP BY st.channel
    ),
    rets AS (
        SELECT
            st.channel,
            toInt64(sum(r.refund_minor)) AS refund_minor,
            toInt64(sum(r.returned_item_cost_minor)) AS returned_cost_minor,
            toInt64(sum(r.return_quantity)) AS returned_units
        FROM fact_returns r
        JOIN dim_store st ON st.store_sk = r.store_sk
        WHERE {' AND '.join(r_conds)}
        GROUP BY st.channel
    )
    SELECT
        s.channel,
        s.sales_after_discount_minor,
        coalesce(r.refund_minor, 0) AS refund_minor,
        s.sales_after_discount_minor - coalesce(r.refund_minor, 0) AS net_sales_minor,
        (s.sales_after_discount_minor - coalesce(r.refund_minor, 0)) - (s.sales_cost_minor - coalesce(r.returned_cost_minor, 0)) AS gross_profit_minor,
        s.distinct_orders,
        s.distinct_customers,
        s.sold_units,
        coalesce(r.returned_units, 0) AS returned_units,
        round(coalesce(r.returned_units, 0) * 100.0 / greatest(s.sold_units, 1), 2) AS return_rate_pct
    FROM sales s
    LEFT JOIN rets r ON r.channel = s.channel
    ORDER BY s.channel
    """
    res = client.query(sql, parameters=params)
    rows = [dict(zip(res.column_names, row)) for row in res.result_rows]
    client.close()
    return {
        "dataset": dataset,
        "filters": {"start_date": start_date, "end_date": end_date, "channel": channel},
        "data": rows,
    }
