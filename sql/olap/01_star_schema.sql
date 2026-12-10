CREATE TABLE IF NOT EXISTS dim_date (
    date_sk     UInt32,
    full_date   Date,
    year        UInt16,
    month       UInt8,
    day         UInt8,
    batch_id    LowCardinality(String)
) ENGINE = MergeTree()
ORDER BY date_sk;

CREATE TABLE IF NOT EXISTS dim_store (
    store_sk    UInt64,
    store_id    String,
    channel     LowCardinality(String),
    region      LowCardinality(String)
) ENGINE = MergeTree()
ORDER BY store_sk;

CREATE TABLE IF NOT EXISTS dim_product (
    product_sk   UInt64,
    product_id   String,
    category     LowCardinality(String),
    product_name String
) ENGINE = MergeTree()
ORDER BY product_sk;

CREATE TABLE IF NOT EXISTS dim_customer (
    customer_sk UInt64,
    customer_id String,
    segment     LowCardinality(String),
    region      LowCardinality(String),
    valid_from  DateTime64(0, 'UTC'),
    valid_to    DateTime64(0, 'UTC'),
    is_current  UInt8
) ENGINE = MergeTree()
ORDER BY (customer_id, valid_from);

CREATE TABLE IF NOT EXISTS fact_sales (
    line_id                    String,
    order_id                   String,
    order_ts                   DateTime64(0, 'UTC'),
    order_date_sk              UInt32,
    customer_sk                UInt64,
    product_sk                 UInt64,
    store_sk                   UInt64,
    batch_id                   LowCardinality(String),
    quantity                   Int64,
    unit_price_minor           Int64,
    unit_discount_minor        Int64,
    unit_cost_minor            Int64,
    sales_after_discount_minor Int64,
    sales_cost_minor           Int64
) ENGINE = MergeTree()
PARTITION BY batch_id
ORDER BY (store_sk, order_date_sk, product_sk, line_id);

CREATE TABLE IF NOT EXISTS fact_returns (
    return_id                String,
    line_id                  String,
    order_id                 String,
    return_ts                DateTime64(0, 'UTC'),
    return_date_sk           UInt32,
    sale_date_sk             UInt32,
    sale_batch_id            LowCardinality(String),
    return_batch_id          LowCardinality(String),
    customer_sk              UInt64,
    product_sk               UInt64,
    store_sk                 UInt64,
    return_quantity          Int64,
    refund_minor             Int64,
    returned_item_cost_minor Int64
) ENGINE = MergeTree()
PARTITION BY return_batch_id
ORDER BY (store_sk, return_date_sk, sale_batch_id, return_id);
