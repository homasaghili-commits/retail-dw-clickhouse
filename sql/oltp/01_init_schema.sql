CREATE SCHEMA IF NOT EXISTS stg;
CREATE SCHEMA IF NOT EXISTS oltp;
CREATE SCHEMA IF NOT EXISTS ops;

-- ==========================================
-- 1. Staging & Quality Rejections
-- ==========================================
CREATE TABLE IF NOT EXISTS stg.stg_rejected_records (
    reject_id       BIGSERIAL PRIMARY KEY,
    batch_id        VARCHAR(10) NOT NULL,
    source_file     TEXT NOT NULL,
    record_key      TEXT,
    raw_payload     TEXT NOT NULL,
    status          VARCHAR(20) NOT NULL, -- 'DUPLICATE' or 'REJECTED'
    reject_reason   TEXT NOT NULL,
    ingested_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ==========================================
-- 2. OLTP Operational Model (3NF + Constraints)
-- ==========================================
CREATE TABLE IF NOT EXISTS oltp.customers (
    customer_id     VARCHAR(20) PRIMARY KEY,
    segment         VARCHAR(20) NOT NULL,
    region          VARCHAR(20) NOT NULL
);

CREATE TABLE IF NOT EXISTS oltp.products (
    product_id      VARCHAR(20) PRIMARY KEY,
    category        VARCHAR(30) NOT NULL,
    product_name    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS oltp.stores (
    store_id        VARCHAR(20) PRIMARY KEY,
    channel         VARCHAR(20) NOT NULL CHECK (channel IN ('POS', 'ONLINE')),
    region          VARCHAR(20) NOT NULL
);

CREATE TABLE IF NOT EXISTS oltp.customer_changes (
    customer_id     VARCHAR(20) NOT NULL REFERENCES oltp.customers(customer_id),
    segment         VARCHAR(20) NOT NULL,
    effective_ts    TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (customer_id, effective_ts)
);

CREATE TABLE IF NOT EXISTS oltp.orders (
    order_id        VARCHAR(30) PRIMARY KEY,
    order_ts        TIMESTAMPTZ NOT NULL,
    customer_id     VARCHAR(20) NOT NULL REFERENCES oltp.customers(customer_id),
    store_id        VARCHAR(20) NOT NULL REFERENCES oltp.stores(store_id),
    batch_id        VARCHAR(10) NOT NULL
);

CREATE TABLE IF NOT EXISTS oltp.order_lines (
    line_id             VARCHAR(30) PRIMARY KEY,
    order_id            VARCHAR(30) NOT NULL REFERENCES oltp.orders(order_id),
    product_id          VARCHAR(20) NOT NULL REFERENCES oltp.products(product_id),
    quantity            INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_minor    BIGINT NOT NULL CHECK (unit_price_minor >= 0),
    unit_discount_minor BIGINT NOT NULL CHECK (unit_discount_minor >= 0 AND unit_discount_minor <= unit_price_minor),
    unit_cost_minor     BIGINT NOT NULL CHECK (unit_cost_minor >= 0),
    batch_id            VARCHAR(10) NOT NULL
);

CREATE TABLE IF NOT EXISTS oltp.returns (
    return_id       VARCHAR(30) PRIMARY KEY,
    line_id         VARCHAR(30) NOT NULL REFERENCES oltp.order_lines(line_id),
    return_ts       TIMESTAMPTZ NOT NULL,
    quantity        INTEGER NOT NULL CHECK (quantity > 0),
    batch_id        VARCHAR(10) NOT NULL
);

-- ==========================================
-- 3. Observability & Pipeline Audit
-- ==========================================
CREATE TABLE IF NOT EXISTS ops.pipeline_runs (
    run_id          BIGSERIAL PRIMARY KEY,
    dataset_mode    VARCHAR(20) NOT NULL,
    batch_id        VARCHAR(10) NOT NULL,
    stage           VARCHAR(40) NOT NULL,
    input_rows      BIGINT NOT NULL DEFAULT 0,
    valid_rows      BIGINT NOT NULL DEFAULT 0,
    duplicate_rows  BIGINT NOT NULL DEFAULT 0,
    rejected_rows   BIGINT NOT NULL DEFAULT 0,
    duration_sec    NUMERIC(10,3) NOT NULL DEFAULT 0,
    status          VARCHAR(20) NOT NULL,
    error_message   TEXT,
    finished_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
