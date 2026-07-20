"""Database layer: connection pool, schema generation from the entity registry,
static SQL migrations, batched JSONB upserts, and a read-only query helper."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .entities import Entity, resolve_entities

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"

# Bookkeeping tables are static; entity tables are generated from the registry.
BOOKKEEPING_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename    TEXT PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sync_state (
    entity                    TEXT PRIMARY KEY,
    last_full_sync_at         TIMESTAMPTZ,
    last_incremental_sync_at  TIMESTAMPTZ,
    watermark                 TIMESTAMPTZ,
    row_count                 BIGINT NOT NULL DEFAULT 0,
    last_status               TEXT,
    last_error                TEXT,
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sync_log (
    id            BIGSERIAL PRIMARY KEY,
    entity        TEXT NOT NULL,
    mode          TEXT NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    records       BIGINT NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'running',
    error         TEXT
);
"""

_pool: ConnectionPool | None = None


def get_pool(dsn: str) -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(dsn, min_size=1, max_size=8, open=True)
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


# --- schema generation ------------------------------------------------------


def entity_ddl(entity: Entity) -> list[str]:
    """Return the DDL statements (table + indexes) for one entity."""
    cols = [f"    id BIGINT PRIMARY KEY"]
    for c in entity.columns:
        cols.append(f"    {c.name} {c.pg_type}")
    if entity.fts_columns:
        concat = " || ' ' || ".join(
            f"coalesce({name}, '')" for name in entity.fts_columns
        )
        cols.append(
            f"    search_tsv tsvector GENERATED ALWAYS AS "
            f"(to_tsvector('english', {concat})) STORED"
        )
    cols.append("    data JSONB NOT NULL")
    cols.append("    synced_at TIMESTAMPTZ NOT NULL DEFAULT now()")
    statements = [
        f"CREATE TABLE IF NOT EXISTS {entity.name} (\n"
        + ",\n".join(cols)
        + "\n);"
    ]
    # GIN index over the raw JSON for ad-hoc key lookups.
    statements.append(
        f"CREATE INDEX IF NOT EXISTS {entity.name}_data_idx "
        f"ON {entity.name} USING GIN (data jsonb_path_ops);"
    )
    # Full-text index.
    if entity.fts_columns:
        statements.append(
            f"CREATE INDEX IF NOT EXISTS {entity.name}_tsv_idx "
            f"ON {entity.name} USING GIN (search_tsv);"
        )
    # B-tree indexes on foreign-key-ish columns and the incremental field.
    indexed: set[str] = set()
    for c in entity.columns:
        if c.name.endswith("_id") or c.type == "timestamptz":
            if c.name not in indexed:
                statements.append(
                    f"CREATE INDEX IF NOT EXISTS {entity.name}_{c.name}_idx "
                    f"ON {entity.name} ({c.name});"
                )
                indexed.add(c.name)
    return statements


def ensure_schema(dsn: str, entity_names: list[str] | None = None) -> None:
    """Create bookkeeping + entity tables/indexes if they do not exist."""
    pool = get_pool(dsn)
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(BOOKKEEPING_DDL)
            for entity in resolve_entities(entity_names):
                for stmt in entity_ddl(entity):
                    cur.execute(stmt)
        conn.commit()
    logger.info("Schema ensured for %s", entity_names or "all entities")


def apply_sql_migrations(dsn: str) -> list[str]:
    """Apply un-applied *.sql files from the migrations directory, in order."""
    pool = get_pool(dsn)
    applied: list[str] = []
    if not MIGRATIONS_DIR.is_dir():
        return applied
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT filename FROM schema_migrations")
            done = {row[0] for row in cur.fetchall()}
        for path in files:
            if path.name in done:
                continue
            logger.info("Applying migration %s", path.name)
            with conn.cursor() as cur:
                cur.execute(path.read_text())
                cur.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s)",
                    (path.name,),
                )
            conn.commit()
            applied.append(path.name)
    return applied


def migrate(dsn: str, entity_names: list[str] | None = None) -> list[str]:
    ensure_schema(dsn, entity_names)
    return apply_sql_migrations(dsn)


# --- upserts ----------------------------------------------------------------


def _record_id(record: dict[str, Any]) -> int | None:
    for key in ("id", "Id", "ID"):
        if key in record:
            try:
                return int(record[key])
            except (ValueError, TypeError):
                return None
    return None


def upsert_records(
    dsn: str, entity: Entity, records: list[dict[str, Any]]
) -> int:
    """Insert or update a batch of raw records into the entity table."""
    if not records:
        return 0
    col_names = [c.name for c in entity.columns]
    all_cols = ["id", *col_names, "data", "synced_at"]
    placeholders = ", ".join(["%s"] * (len(all_cols) - 1) + ["now()"])
    update_cols = [*col_names, "data"]
    update_clause = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
    update_clause += ", synced_at = now()"
    sql = (
        f"INSERT INTO {entity.name} ({', '.join(all_cols)}) "
        f"VALUES ({placeholders}) "
        f"ON CONFLICT (id) DO UPDATE SET {update_clause}"
    )

    rows: list[tuple[Any, ...]] = []
    for record in records:
        rid = _record_id(record)
        if rid is None:
            logger.warning("Skipping %s record without id", entity.name)
            continue
        typed = entity.extract_columns(record)
        rows.append((rid, *[typed[c] for c in col_names], Jsonb(record)))

    if not rows:
        return 0
    pool = get_pool(dsn)
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
        conn.commit()
    return len(rows)


# --- sync-state helpers ------------------------------------------------------


def get_watermark(dsn: str, entity_name: str) -> Any:
    pool = get_pool(dsn)
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT watermark FROM sync_state WHERE entity = %s", (entity_name,)
        )
        row = cur.fetchone()
        return row[0] if row else None


def row_count(dsn: str, entity_name: str) -> int:
    pool = get_pool(dsn)
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {entity_name}")
        return int(cur.fetchone()[0])


def start_sync_log(dsn: str, entity_name: str, mode: str) -> int:
    pool = get_pool(dsn)
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sync_log (entity, mode) VALUES (%s, %s) RETURNING id",
            (entity_name, mode),
        )
        log_id = int(cur.fetchone()[0])
        conn.commit()
        return log_id


def finish_sync_log(
    dsn: str,
    log_id: int,
    *,
    records: int,
    status: str,
    error: str | None = None,
) -> None:
    pool = get_pool(dsn)
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_log SET finished_at = now(), records = %s, "
            "status = %s, error = %s WHERE id = %s",
            (records, status, error, log_id),
        )
        conn.commit()


def update_sync_state(
    dsn: str,
    entity_name: str,
    *,
    mode: str,
    watermark: Any,
    records: int,
    status: str,
    error: str | None = None,
) -> None:
    count = row_count(dsn, entity_name) if status == "success" else 0
    full_ts = "now()" if mode == "full" and status == "success" else "sync_state.last_full_sync_at"
    inc_ts = "now()" if status == "success" else "sync_state.last_incremental_sync_at"
    pool = get_pool(dsn)
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO sync_state
                (entity, last_full_sync_at, last_incremental_sync_at,
                 watermark, row_count, last_status, last_error, updated_at)
            VALUES (%s,
                    {'now()' if mode == 'full' and status == 'success' else 'NULL'},
                    {'now()' if status == 'success' else 'NULL'},
                    %s, %s, %s, %s, now())
            ON CONFLICT (entity) DO UPDATE SET
                last_full_sync_at = {full_ts},
                last_incremental_sync_at = {inc_ts},
                watermark = COALESCE(EXCLUDED.watermark, sync_state.watermark),
                row_count = EXCLUDED.row_count,
                last_status = EXCLUDED.last_status,
                last_error = EXCLUDED.last_error,
                updated_at = now()
            """,
            (entity_name, watermark, count, status, error),
        )
        conn.commit()


# --- read-only query helper (used by the MCP sql_query tool) ----------------


def fetch(
    dsn: str,
    sql: str,
    params: tuple[Any, ...] | None = None,
    *,
    max_rows: int = 500,
) -> list[dict[str, Any]]:
    """Run a parameterized SELECT in a read-only transaction; return dict rows.

    Used by the MCP search tools, where the SQL is trusted but values are bound.
    """
    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET statement_timeout = 15000")
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            columns = [d.name for d in cur.description] if cur.description else []
            fetched = cur.fetchmany(max_rows)
        conn.rollback()
    return [dict(zip(columns, r)) for r in fetched]


def run_readonly_query(
    dsn: str, sql: str, *, statement_timeout_ms: int = 15000, max_rows: int = 500
) -> dict[str, Any]:
    """Run a single SELECT in a read-only transaction and return rows as dicts."""
    stripped = sql.strip().rstrip(";").strip()
    lowered = stripped.lower()
    if not (lowered.startswith("select") or lowered.startswith("with")):
        raise ValueError("Only SELECT / WITH queries are allowed.")
    if ";" in stripped:
        raise ValueError("Only a single statement is allowed.")

    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute(f"SET statement_timeout = {int(statement_timeout_ms)}")
        with conn.cursor() as cur:
            cur.execute(stripped)
            columns = [d.name for d in cur.description] if cur.description else []
            fetched = cur.fetchmany(max_rows)
        conn.rollback()
    rows = [dict(zip(columns, r)) for r in fetched]
    return {"columns": columns, "rows": rows, "row_count": len(rows)}
