# Autotask Datasink

Sync your **Autotask PSA** data into **PostgreSQL** on a schedule, then search and
report on the local copy — including from your **Claude agent** via a built-in **MCP
server** — instead of hammering the Autotask REST API every time you need something.

Inspired by [`wyre-technology/autotask-datasink`](https://github.com/wyre-technology/autotask-datasink),
rebuilt in Python with an MCP-first search interface.

## Why

Autotask's REST API is rate-limited and slow to page through (500 records/query). If you
regularly build reports or have an agent look things up, you don't want to re-query the API
each time. This tool keeps a queryable local mirror: a **nightly full sync** plus frequent
**incremental syncs** keep it fresh, and everything is stored so nothing is lost.

## How it works

```
Autotask REST API ──(nightly full + incremental)──▶ PostgreSQL ──▶ MCP server ──▶ your agent
                                                          └──▶ SQL / reporting views
```

- **Autotask client** (`autotask_client.py`) — auto-detects your API zone, authenticates
  with header credentials, and pages through results with cursor-based pagination, with
  retry/backoff on 429/5xx.
- **Entity registry** (`entities.py`) — one data-driven definition per entity. Each maps to a
  local table with a few **typed columns** (for fast filtering/reporting) plus a `data JSONB`
  column holding the **complete raw record**, so new Autotask fields never need a migration.
- **Sync engine** (`sync.py`) — syncs entities in dependency **phases** (parents before
  children), with **full** and watermark-based **incremental** modes.
- **MCP server** (`mcp_server.py`) — read-only search/report tools your agent calls.

### Entities synced

Companies, Contacts, Resources, Tickets, Ticket Notes, Contracts, Contract Services,
Time Entries, Configuration Items, Projects, Tasks, Opportunities. Restrict the set with
`SYNC_ENTITIES` in `.env`.

> Typed columns are a convenience layer. If a field name differs from what's mapped, that
> typed column is simply `NULL` — the full record is always available in the `data` JSONB
> column and via the `get_record` MCP tool.

## Prerequisites

1. **PostgreSQL 15+** (a container is provided).
2. **An Autotask API user.** In Autotask: *Admin → Resources/Users → New → API User*.
   Note the **username**, generated **secret**, and your **integration code** (tracking
   identifier). Give it read access to the entities above.

## Quick start (Docker)

```bash
cp .env.example .env         # fill in AUTOTASK_* credentials
docker compose up -d db      # start Postgres
docker compose run --rm migrate            # create schema + views
docker compose run --rm scheduler sync --full   # first full sync
```

To run scheduled syncs continuously, set `ENABLE_SCHEDULER=true` in `.env` and:

```bash
docker compose up -d scheduler
```

## Quick start (local Python)

```bash
pip install -e ".[dev]"
cp .env.example .env         # fill in credentials + DATABASE_URL

autotask-datasink migrate            # create/upgrade schema
autotask-datasink test-connection    # verify Autotask credentials
autotask-datasink sync --full        # first full sync
autotask-datasink sync               # incremental (default) — schedule this often
autotask-datasink status             # per-entity sync state + row counts
```

### Scheduling options

- **In-process:** set `ENABLE_SCHEDULER=true`, tune `FULL_SYNC_CRON` (default `0 2 * * *`)
  and `INCREMENTAL_SYNC_CRON` (default `*/15 * * * *`), then run `autotask-datasink schedule`.
- **OS cron / systemd:** call `autotask-datasink sync --full` (nightly) and
  `autotask-datasink sync` (incremental) directly.
- **GitHub Actions:** `.github/workflows/sync.yml` is ready to enable — add the
  `AUTOTASK_*` and `DATABASE_URL` repository secrets.

## Using it from your Claude agent (MCP)

The MCP server runs over stdio:

```bash
autotask-datasink serve-mcp
```

Register it with Claude Code:

```bash
claude mcp add autotask-datasink -- autotask-datasink serve-mcp
```

or add it to your MCP client config:

```json
{
  "mcpServers": {
    "autotask-datasink": {
      "command": "autotask-datasink",
      "args": ["serve-mcp"],
      "env": { "DATABASE_URL": "postgresql://autotask:autotask@localhost:5432/autotask" }
    }
  }
}
```

### MCP tools

| Tool | Purpose |
|------|---------|
| `search_tickets` | Full-text + filters (company, status, resource, open-only, date range) |
| `search_companies` | Full-text name search, active-only filter |
| `search_contacts` | Full-text name/email search, by company |
| `search_time_entries` | By resource, ticket, date-worked range |
| `get_record(entity, id)` | The complete raw JSON for one record |
| `list_entities` | Entities + their typed columns |
| `list_reports` / `run_report` | Named reporting views |
| `sync_status` | Last sync times, row counts, errors |
| `sql_query(sql)` | Arbitrary **read-only** `SELECT` escape hatch |

All MCP database access is read-only. `sql_query` accepts a single `SELECT`/`WITH`
statement, runs in a read-only transaction with a statement timeout, and rejects anything
else. For extra safety, point `READONLY_DATABASE_URL` at a Postgres role with only `SELECT`
grants.

### Reporting views

`report_open_tickets_by_company`, `report_ticket_aging`, `report_resource_utilization`,
`report_contract_summary`, `report_customer_health` — see `migrations/001_reporting_views.sql`.
Add your own there; they're picked up by `migrate` and exposed through `run_report`.

## Configuration

All configuration is via environment variables / `.env` — see `.env.example` for the full,
documented list (credentials, `DATABASE_URL`, `SYNC_ENTITIES`, page size, incremental
lookback, scheduler crons, log level).

## Development

```bash
pip install -e ".[dev]"
pytest                                   # unit tests (no DB needed)
TEST_DATABASE_URL=postgresql://autotask:autotask@localhost:5432/autotask pytest  # + integration
```

## License

MIT
