FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY etl/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY etl /app/etl
COPY sql /app/sql
COPY scripts /app/scripts
COPY reports /app/reports
COPY tests /app/tests

CMD ["tail", "-f", "/dev/null"]
