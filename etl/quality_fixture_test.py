#!/usr/bin/env python3
import argparse
import json
import os
from pathlib import Path
import psycopg2

PG_HOST = os.getenv("POSTGRES_HOST", "rch_postgres")
PG_PORT = 5432
PG_USER = os.getenv("POSTGRES_USER", "retail_user")
PG_PASS = os.getenv("POSTGRES_PASSWORD", "change_me_securely")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", choices=["dev", "standard"], default="dev")
    args = p.parse_args()

    db_name = f"retail_oltp_{args.dataset}"
    fixture_file = Path("/app/data") / args.dataset / "quality_fixture.jsonl"

    conn = psycopg2.connect(host=PG_HOST, port=PG_PORT, user=PG_USER, password=PG_PASS, dbname=db_name)
    with conn.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS fixture_test CASCADE;")
        cur.execute("CREATE SCHEMA fixture_test;")
        cur.execute("CREATE TABLE fixture_test.customers AS SELECT * FROM oltp.customers;")
        cur.execute("CREATE TABLE fixture_test.products AS SELECT * FROM oltp.products;")
        cur.execute("CREATE TABLE fixture_test.stores AS SELECT * FROM oltp.stores;")
        cur.execute("""
            CREATE TABLE fixture_test.valid_sales (
                line_id VARCHAR(30) PRIMARY KEY,
                order_id VARCHAR(30),
                customer_id VARCHAR(20),
                product_id VARCHAR(20),
                quantity INTEGER
            );
            CREATE TABLE fixture_test.rejected_sales (
                id SERIAL PRIMARY KEY,
                line_id TEXT,
                status VARCHAR(20),
                reject_reason TEXT,
                raw_payload TEXT
            );
        """)

        cur.execute("SELECT customer_id FROM fixture_test.customers;")
        valid_customers = {r[0] for r in cur.fetchall()}
        cur.execute("SELECT product_id FROM fixture_test.products;")
        valid_products = {r[0] for r in cur.fetchall()}
        cur.execute("SELECT store_id FROM fixture_test.stores;")
        valid_stores = {r[0] for r in cur.fetchall()}

        seen_lines = set()
        counts = {"VALID": 0, "DUPLICATE": 0, "REJECTED": 0}

        with fixture_file.open("r", encoding="utf-8") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                d = json.loads(raw)
                lid = d.get("line_id")
                reason = None

                if not d.get("customer_id"):
                    reason = "NULL customer_id"
                elif d.get("customer_id") not in valid_customers:
                    reason = f"UNKNOWN customer_id: {d.get('customer_id')}"
                elif d.get("product_id") not in valid_products:
                    reason = f"UNKNOWN product_id: {d.get('product_id')}"
                elif d.get("store_id") not in valid_stores:
                    reason = f"UNKNOWN store_id: {d.get('store_id')}"
                elif d.get("quantity") is None or int(d["quantity"]) <= 0:
                    reason = f"INVALID quantity: {d.get('quantity')}"

                if reason:
                    counts["REJECTED"] += 1
                    cur.execute(
                        "INSERT INTO fixture_test.rejected_sales (line_id, status, reject_reason, raw_payload) VALUES (%s, 'REJECTED', %s, %s);",
                        (lid, reason, raw)
                    )
                elif lid in seen_lines:
                    counts["DUPLICATE"] += 1
                    cur.execute(
                        "INSERT INTO fixture_test.rejected_sales (line_id, status, reject_reason, raw_payload) VALUES (%s, 'DUPLICATE', 'Duplicate line_id', %s);",
                        (lid, raw)
                    )
                else:
                    seen_lines.add(lid)
                    counts["VALID"] += 1
                    cur.execute(
                        "INSERT INTO fixture_test.valid_sales (line_id, order_id, customer_id, product_id, quantity) VALUES (%s, %s, %s, %s, %s);",
                        (lid, d["order_id"], d["customer_id"], d["product_id"], d["quantity"])
                    )
    conn.commit()

    print(f"=== QUALITY FIXTURE TEST ({args.dataset}) ===")
    print(f"  VALID     = {counts['VALID']} (expected 1)")
    print(f"  DUPLICATE = {counts['DUPLICATE']} (expected 1)")
    print(f"  REJECTED  = {counts['REJECTED']} (expected 3)")

    with conn.cursor() as cur:
        cur.execute("SELECT line_id, status, reject_reason FROM fixture_test.rejected_sales ORDER BY id;")
        print("\nDetails in fixture_test.rejected_sales:")
        for row in cur.fetchall():
            print(f"  - line_id={row[0]} | status={row[1]} | reason={row[2]}")
    conn.close()

    assert counts == {"VALID": 1, "DUPLICATE": 1, "REJECTED": 3}, f"Unexpected fixture result: {counts}"
    print("\n[PASS] Quality fixture test passed exact acceptance criteria!")

if __name__ == "__main__":
    main()
