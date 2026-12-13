FROM postgres:16-trixie AS postgres_tools

FROM python:3.13-slim-trixie

RUN apt-get update && apt-get install -y --no-install-recommends libpq5 liblz4-1 libzstd1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=postgres_tools /usr/lib/postgresql/16/bin/pg_dump /usr/local/bin/
COPY --from=postgres_tools /usr/lib/postgresql/16/bin/pg_restore /usr/local/bin/
RUN pg_dump --version && pg_restore --version

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
