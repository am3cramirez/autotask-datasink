"""MCP server exposing the synced Autotask data to an agent.

Run with ``autotask-datasink serve-mcp`` (stdio transport). All database access
is read-only.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from . import db
from .config import get_settings
from .entities import REGISTRY, get_entity

mcp = FastMCP("autotask-datasink")

# Named reporting views (see migrations/001_reporting_views.sql).
REPORTS: dict[str, str] = {
    "open_tickets_by_company": "report_open_tickets_by_company",
    "ticket_aging": "report_ticket_aging",
    "resource_utilization": "report_resource_utilization",
    "contract_summary": "report_contract_summary",
    "customer_health": "report_customer_health",
}


def _dsn() -> str:
    return get_settings().database_url


def _ro_dsn() -> str:
    return get_settings().readonly_dsn()


def _where(clauses: list[str]) -> str:
    return (" WHERE " + " AND ".join(clauses)) if clauses else ""


# --- search tools -----------------------------------------------------------


@mcp.tool()
def search_tickets(
    query: str | None = None,
    company_id: int | None = None,
    status: int | None = None,
    assigned_resource_id: int | None = None,
    open_only: bool = False,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Search tickets by full-text query and/or filters.

    ``query`` runs a full-text match over title + description. Dates filter on
    last_activity_date (ISO 8601). Returns typed ticket fields; use get_record
    for the complete raw record.
    """
    clauses: list[str] = []
    params: list[Any] = []
    if query:
        clauses.append("search_tsv @@ plainto_tsquery('english', %s)")
        params.append(query)
    if company_id is not None:
        clauses.append("company_id = %s")
        params.append(company_id)
    if status is not None:
        clauses.append("status = %s")
        params.append(status)
    if assigned_resource_id is not None:
        clauses.append("assigned_resource_id = %s")
        params.append(assigned_resource_id)
    if open_only:
        clauses.append("completed_date IS NULL")
    if date_from:
        clauses.append("last_activity_date >= %s")
        params.append(date_from)
    if date_to:
        clauses.append("last_activity_date <= %s")
        params.append(date_to)
    sql = (
        "SELECT id, ticket_number, company_id, contact_id, title, status, "
        "priority, queue_id, assigned_resource_id, create_date, due_date_time, "
        "completed_date, last_activity_date FROM tickets"
        + _where(clauses)
        + " ORDER BY last_activity_date DESC NULLS LAST LIMIT %s"
    )
    params.append(_clamp(limit))
    return db.fetch(_ro_dsn(), sql, tuple(params), max_rows=_clamp(limit))


@mcp.tool()
def search_companies(
    query: str | None = None,
    active_only: bool = False,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Search companies by name (full-text) and/or active status."""
    clauses: list[str] = []
    params: list[Any] = []
    if query:
        clauses.append("search_tsv @@ plainto_tsquery('english', %s)")
        params.append(query)
    if active_only:
        clauses.append("is_active = true")
    sql = (
        "SELECT id, name, company_type, phone, city, state, is_active, "
        "last_activity_date FROM companies"
        + _where(clauses)
        + " ORDER BY name LIMIT %s"
    )
    params.append(_clamp(limit))
    return db.fetch(_ro_dsn(), sql, tuple(params), max_rows=_clamp(limit))


@mcp.tool()
def search_contacts(
    query: str | None = None,
    company_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Search contacts by name/email (full-text) and/or company."""
    clauses: list[str] = []
    params: list[Any] = []
    if query:
        clauses.append("search_tsv @@ plainto_tsquery('english', %s)")
        params.append(query)
    if company_id is not None:
        clauses.append("company_id = %s")
        params.append(company_id)
    sql = (
        "SELECT id, company_id, first_name, last_name, email, title, is_active "
        "FROM contacts"
        + _where(clauses)
        + " ORDER BY last_name, first_name LIMIT %s"
    )
    params.append(_clamp(limit))
    return db.fetch(_ro_dsn(), sql, tuple(params), max_rows=_clamp(limit))


@mcp.tool()
def search_time_entries(
    resource_id: int | None = None,
    ticket_id: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Search time entries by resource, ticket, and date-worked range (ISO 8601)."""
    clauses: list[str] = []
    params: list[Any] = []
    if resource_id is not None:
        clauses.append("resource_id = %s")
        params.append(resource_id)
    if ticket_id is not None:
        clauses.append("ticket_id = %s")
        params.append(ticket_id)
    if date_from:
        clauses.append("date_worked >= %s")
        params.append(date_from)
    if date_to:
        clauses.append("date_worked <= %s")
        params.append(date_to)
    sql = (
        "SELECT id, ticket_id, task_id, resource_id, date_worked, hours_worked, "
        "hours_to_bill, billable_to_account, summary_notes FROM time_entries"
        + _where(clauses)
        + " ORDER BY date_worked DESC NULLS LAST LIMIT %s"
    )
    params.append(_clamp(limit))
    return db.fetch(_ro_dsn(), sql, tuple(params), max_rows=_clamp(limit))


@mcp.tool()
def get_record(entity: str, record_id: int) -> dict[str, Any] | None:
    """Return the complete raw JSON record for one entity row by id.

    ``entity`` is a registry key, e.g. tickets, companies, contacts.
    """
    ent = get_entity(entity)  # validates name
    rows = db.fetch(
        _ro_dsn(),
        f"SELECT data FROM {ent.name} WHERE id = %s",
        (record_id,),
        max_rows=1,
    )
    return rows[0]["data"] if rows else None


# --- reporting tools --------------------------------------------------------


@mcp.tool()
def list_entities() -> list[dict[str, Any]]:
    """List the entities available in the datasink and their typed columns."""
    return [
        {
            "entity": e.name,
            "autotask_entity": e.api_name,
            "columns": [c.name for c in e.columns],
        }
        for e in REGISTRY.values()
    ]


@mcp.tool()
def list_reports() -> list[str]:
    """List the named reports available to run_report."""
    return sorted(REPORTS)


@mcp.tool()
def run_report(name: str, limit: int = 100) -> list[dict[str, Any]]:
    """Run a named report (see list_reports) and return its rows."""
    view = REPORTS.get(name)
    if view is None:
        raise ValueError(f"Unknown report '{name}'. Available: {sorted(REPORTS)}")
    return db.fetch(
        _ro_dsn(), f"SELECT * FROM {view} LIMIT %s", (_clamp(limit, 1000),),
        max_rows=_clamp(limit, 1000),
    )


@mcp.tool()
def sync_status() -> list[dict[str, Any]]:
    """Show per-entity last sync times, row counts, and last errors."""
    return db.fetch(
        _ro_dsn(),
        "SELECT entity, last_full_sync_at, last_incremental_sync_at, watermark, "
        "row_count, last_status, last_error FROM sync_state ORDER BY entity",
    )


@mcp.tool()
def sql_query(sql: str) -> dict[str, Any]:
    """Run an arbitrary read-only SELECT/WITH query against the datasink.

    Only a single SELECT (or WITH ... SELECT) statement is permitted; it runs in
    a read-only transaction with a statement timeout. Table names match the
    entity registry (tickets, companies, contacts, time_entries, ...); report_*
    views are also available.
    """
    return db.run_readonly_query(_ro_dsn(), sql)


def _clamp(limit: int, maximum: int = 500) -> int:
    try:
        return max(1, min(int(limit), maximum))
    except (ValueError, TypeError):
        return 50


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
