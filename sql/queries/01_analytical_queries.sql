-- Q1: Net Sales, Gross Profit, Distinct Orders & Customers by Channel and Category
WITH sales AS (
    SELECT
        st.channel,
        p.category,
        sum(f.sales_after_discount_minor) AS sales_after_discount,
        sum(f.sales_cost_minor) AS sales_cost,
        sum(f.quantity) AS sold_units,
        uniqExact(f.order_id) AS distinct_orders,
        uniqExact(c.customer_id) AS distinct_customers
    FROM fact_sales f
    JOIN dim_store st ON st.store_sk = f.store_sk
    JOIN dim_product p ON p.product_sk = f.product_sk
    JOIN dim_customer c ON c.customer_sk = f.customer_sk
    GROUP BY st.channel, p.category
),
rets AS (
    SELECT
        st.channel,
        p.category,
        sum(r.refund_minor) AS refund,
        sum(r.returned_item_cost_minor) AS returned_cost,
        sum(r.return_quantity) AS returned_units
    FROM fact_returns r
    JOIN dim_store st ON st.store_sk = r.store_sk
    JOIN dim_product p ON p.product_sk = r.product_sk
    GROUP BY st.channel, p.category
)
SELECT
    s.channel,
    s.category,
    s.sales_after_discount - coalesce(r.refund, 0) AS net_sales_minor,
    (s.sales_after_discount - coalesce(r.refund, 0)) - (s.sales_cost - coalesce(r.returned_cost, 0)) AS gross_profit_minor,
    s.distinct_orders,
    s.distinct_customers,
    round(coalesce(r.returned_units, 0) * 100.0 / s.sold_units, 2) AS return_rate_pct
FROM sales s
LEFT JOIN rets r ON r.channel = s.channel AND r.category = s.category
ORDER BY s.channel, net_sales_minor DESC;

-- Q2: Returns Attribution Matrix (Sale Batch vs Return Batch)
SELECT
    sale_batch_id,
    return_batch_id,
    count() AS return_records,
    sum(return_quantity) AS returned_units,
    sum(refund_minor) AS refund_minor,
    if(sale_batch_id = return_batch_id, 'SAME_BATCH', 'CROSS_BATCH') AS timing_type
FROM fact_returns
GROUP BY sale_batch_id, return_batch_id
ORDER BY sale_batch_id, return_batch_id;

-- Q3: Order Cohort Return Rate by Sale Batch
WITH cohort_sales AS (
    SELECT batch_id AS sale_batch_id, sum(quantity) AS sold_units, uniqExact(order_id) AS distinct_orders
    FROM fact_sales
    GROUP BY batch_id
),
cohort_returns AS (
    SELECT sale_batch_id, sum(return_quantity) AS returned_units, sum(refund_minor) AS refund_minor
    FROM fact_returns
    GROUP BY sale_batch_id
)
SELECT
    s.sale_batch_id,
    s.distinct_orders,
    s.sold_units,
    coalesce(r.returned_units, 0) AS returned_units,
    round(coalesce(r.returned_units, 0) * 100.0 / s.sold_units, 3) AS cohort_return_rate_pct,
    coalesce(r.refund_minor, 0) AS cohort_refund_minor
FROM cohort_sales s
LEFT JOIN cohort_returns r ON r.sale_batch_id = s.sale_batch_id
ORDER BY s.sale_batch_id;

-- Q4: SCD Type 2 Impact (Sales & Returns by Customer Version / Segment per Batch)
WITH s AS (
    SELECT
        f.batch_id,
        c.segment,
        sum(f.sales_after_discount_minor) AS sales_minor,
        uniqExact(c.customer_id) AS active_customers
    FROM fact_sales f
    JOIN dim_customer c ON c.customer_sk = f.customer_sk
    GROUP BY f.batch_id, c.segment
),
r AS (
    SELECT
        r.return_batch_id AS batch_id,
        c.segment,
        sum(r.refund_minor) AS refund_minor,
        countIf(r.sale_batch_id != r.return_batch_id) AS cross_batch_returns
    FROM fact_returns r
    JOIN dim_customer c ON c.customer_sk = r.customer_sk
    GROUP BY r.return_batch_id, c.segment
)
SELECT
    s.batch_id,
    s.segment,
    s.active_customers,
    s.sales_minor,
    coalesce(r.refund_minor, 0) AS refund_minor,
    s.sales_minor - coalesce(r.refund_minor, 0) AS net_sales_minor,
    coalesce(r.cross_batch_returns, 0) AS cross_batch_returns
FROM s
LEFT JOIN r ON r.batch_id = s.batch_id AND r.segment = s.segment
ORDER BY s.batch_id, s.segment;
