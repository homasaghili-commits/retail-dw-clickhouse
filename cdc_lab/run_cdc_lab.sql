-- Clean previous lab state if re-run
SELECT pg_drop_replication_slot('retail_cdc_slot')
WHERE EXISTS (SELECT 1 FROM pg_replication_slots WHERE slot_name = 'retail_cdc_slot');

DROP TABLE IF EXISTS ops.cdc_lab_demo;

-- 1. Create lab table with PRIMARY KEY (required for UPDATE/DELETE logical decoding)
CREATE TABLE ops.cdc_lab_demo (
    id          SERIAL PRIMARY KEY,
    sku         VARCHAR(20) NOT NULL,
    price_minor BIGINT NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Create Logical Replication Slot using built-in test_decoding plugin
SELECT * FROM pg_create_logical_replication_slot('retail_cdc_slot', 'test_decoding');

-- 3. Execute 3 DML events: INSERT, UPDATE, DELETE
INSERT INTO ops.cdc_lab_demo (sku, price_minor) VALUES ('P000001', 150000);
UPDATE ops.cdc_lab_demo SET price_minor = 175000, updated_at = NOW() WHERE sku = 'P000001';
DELETE FROM ops.cdc_lab_demo WHERE sku = 'P000001';

-- 4. Capture and display CDC change stream from WAL
SELECT lsn, xid, data
FROM pg_logical_slot_get_changes('retail_cdc_slot', NULL, NULL)
WHERE data LIKE 'table ops.cdc_lab_demo:%';

-- 5. Clean up slot so WAL does not accumulate on disk
SELECT pg_drop_replication_slot('retail_cdc_slot');
