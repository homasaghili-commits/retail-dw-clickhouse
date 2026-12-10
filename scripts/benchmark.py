#!/usr/bin/env python3
import gzip
import json
import os
import time
from pathlib import Path
import pandas as pd
import psutil
import clickhouse_connect

CH_HOST = os.getenv("CLICKHOUSE_HOST", "rch_clickhouse")
CH_USER = os.getenv("CLICKHOUSE_USER", "retail_olap")
CH_PASS = os.getenv("CLICKHOUSE_PASSWORD", "change_me_securely")

def benchmark_olap_scan(dataset: str):
    proc = psutil.Process(os.getpid())
    ch = clickhouse_connect.get_client(host=CH_HOST, port=8123, username=CH_USER, password=CH_PASS, database=f"retail_olap_{dataset}")
    t0 = time.perf_counter()
    res = ch.query("""
        SELECT count(), sum(sales_after_discount_minor), uniqExact(order_id)
        FROM fact_sales
    """).result_rows[0]
    dur = time.perf_counter() - t0
    disk_bytes = ch.query(f"""
        SELECT sum(bytes_on_disk) FROM system.parts
        WHERE database = 'retail_olap_{dataset}' AND active = 1
    """).result_rows[0][0]
    ch.close()
    rows = res[0]
    rss_mb = proc.memory_info().rss / (1024 * 1024)
    return {
        "dataset": dataset,
        "rows": rows,
        "olap_scan_sec": round(dur, 4),
        "throughput_rows_per_sec": int(rows / max(dur, 1e-6)),
        "clickhouse_disk_mb": round(disk_bytes / (1024 * 1024), 2),
        "client_rss_mb": round(rss_mb, 1),
    }

def benchmark_format_parquet():
    std_dir = Path("/app/data/standard")
    pos_files = sorted(std_dir.glob("pos_batch_*.csv.gz"))
    pq_path = Path("/tmp/standard_pos.parquet")

    # 1. Read & aggregate directly from CSV.gz
    t0 = time.perf_counter()
    dfs = [pd.read_csv(f, compression="gzip") for f in pos_files]
    df = pd.concat(dfs, ignore_index=True)
    agg_csv = (df["quantity"] * (df["unit_price_minor"] - df["unit_discount_minor"])).sum()
    t_csv = time.perf_counter() - t0
    csv_gz_mb = sum(f.stat().st_size for f in pos_files) / (1024 * 1024)

    # 2. Write Parquet (Snappy) and read & aggregate from Parquet
    df.to_parquet(pq_path, index=False, compression="snappy")
    pq_mb = pq_path.stat().st_size / (1024 * 1024)

    t0 = time.perf_counter()
    df_pq = pd.read_parquet(pq_path, columns=["quantity", "unit_price_minor", "unit_discount_minor"])
    agg_pq = (df_pq["quantity"] * (df_pq["unit_price_minor"] - df_pq["unit_discount_minor"])).sum()
    t_pq = time.perf_counter() - t0

    assert int(agg_csv) == int(agg_pq), "Mismatch between CSV.gz and Parquet!"
    peak_mem_mb = psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    cpu_pct = psutil.cpu_percent(interval=0.2)
    pq_path.unlink(missing_ok=True)

    return {
        "pos_rows": len(df),
        "csv_gz_size_mb": round(csv_gz_mb, 2),
        "parquet_size_mb": round(pq_mb, 2),
        "csv_gz_read_agg_sec": round(t_csv, 3),
        "parquet_read_agg_sec": round(t_pq, 3),
        "speedup_x": round(t_csv / max(t_pq, 1e-4), 1),
        "peak_ram_mb": round(peak_mem_mb, 1),
        "cpu_pct": cpu_pct,
    }

def main():
    print("=== 1) DEV vs STANDARD BENCHMARK (ClickHouse OLAP) ===")
    for ds in ["dev", "standard"]:
        m = benchmark_olap_scan(ds)
        print(f"  {m['dataset']:8s} | rows={m['rows']:>9,d} | scan={m['olap_scan_sec']:6.4f}s | "
              f"rate={m['throughput_rows_per_sec']:>11,d} rows/s | CH_disk={m['clickhouse_disk_mb']:6.2f} MB")

    print("\n=== 2) FORMAT COMPARISON: CSV.gz vs PARQUET (standard POS ~600k rows) ===")
    f = benchmark_format_parquet()
    print(f"  Rows            : {f['pos_rows']:,d}")
    print(f"  CSV.gz          : size={f['csv_gz_size_mb']} MB | read+agg={f['csv_gz_read_agg_sec']}s")
    print(f"  Parquet (Snappy): size={f['parquet_size_mb']} MB | read+agg={f['parquet_read_agg_sec']}s ({f['speedup_x']}x faster!)")
    print(f"  Peak RAM / CPU  : {f['peak_ram_mb']} MB RAM | {f['cpu_pct']}% CPU")

if __name__ == "__main__":
    main()
