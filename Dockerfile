FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY migrations ./migrations

RUN pip install --upgrade pip && pip install .

# Default: run the in-process scheduler. Override in compose for sync/serve-mcp.
ENTRYPOINT ["autotask-datasink"]
CMD ["schedule"]
