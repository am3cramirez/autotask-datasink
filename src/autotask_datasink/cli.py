"""Command-line interface."""

from __future__ import annotations

import json
import sys

import typer

from . import db
from .config import configure_logging, get_settings

app = typer.Typer(
    add_completion=False,
    help="Autotask Datasink — sync Autotask PSA into PostgreSQL and search it via MCP.",
)


@app.command()
def migrate() -> None:
    """Create/upgrade the database schema (entity tables, indexes, views)."""
    configure_logging()
    settings = get_settings()
    db.ensure_schema(settings.database_url, settings.selected_entities())
    applied = db.apply_sql_migrations(settings.database_url)
    if applied:
        typer.echo(f"Applied migrations: {', '.join(applied)}")
    typer.echo("Schema is up to date.")


@app.command()
def sync(
    full: bool = typer.Option(
        False, "--full/--incremental", help="Full re-pull vs incremental (default)."
    ),
) -> None:
    """Run a sync now (incremental by default; --full for a complete re-pull)."""
    configure_logging()
    from .sync import run_sync  # deferred: avoids importing httpx for `migrate`

    settings = get_settings()
    results = run_sync(settings, full=full)
    failed = [r for r in results if r.status == "error"]
    for r in results:
        typer.echo(f"  {r.entity:<22} {r.mode:<12} {r.records:>7} records  [{r.status}]")
    if failed:
        typer.echo(f"{len(failed)} entit(ies) failed.", err=True)
        raise typer.Exit(code=1)


@app.command()
def status() -> None:
    """Show last sync times and row counts per entity."""
    configure_logging("WARNING")
    settings = get_settings()
    result = db.run_readonly_query(
        settings.database_url,
        "SELECT entity, last_full_sync_at, last_incremental_sync_at, "
        "row_count, last_status, last_error FROM sync_state ORDER BY entity",
    )
    typer.echo(json.dumps(result["rows"], default=str, indent=2))


@app.command(name="test-connection")
def test_connection() -> None:
    """Verify Autotask credentials by resolving the API zone and querying once."""
    configure_logging()
    from .autotask_client import AutotaskClient

    settings = get_settings()
    settings.require_autotask_credentials()
    with AutotaskClient(
        settings.autotask_username,
        settings.autotask_secret,
        settings.autotask_integration_code,
        base_url=settings.autotask_api_base_url or None,
    ) as client:
        info = client.test_connection()
    typer.echo(f"OK. Zone: {info['base_url']} (sample query returned "
               f"{info['sample_count']} record).")


@app.command()
def schedule() -> None:
    """Run the in-process scheduler (full + incremental on cron)."""
    configure_logging()
    from .scheduler import run_scheduler

    settings = get_settings()
    if not settings.enable_scheduler:
        typer.echo(
            "ENABLE_SCHEDULER is false. Set it to true to run the scheduler.",
            err=True,
        )
        raise typer.Exit(code=1)
    run_scheduler(settings)


@app.command(name="serve-mcp")
def serve_mcp() -> None:
    """Start the MCP server (stdio) exposing search/report tools over the DB."""
    from .mcp_server import main as mcp_main

    mcp_main()


def main() -> None:
    app()


if __name__ == "__main__":
    sys.exit(app())
