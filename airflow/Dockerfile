FROM apache/airflow:2.9.3-python3.11

USER airflow
RUN pip install --no-cache-dir \
    psycopg2-binary==2.9.9 \
    clickhouse-connect==0.7.19
