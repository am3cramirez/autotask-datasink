"""Entity registry.

Each entity maps an Autotask REST entity to a local table. The table has a small
set of *typed columns* (for fast filtering / reporting) plus a ``data JSONB``
column holding the complete raw record, so nothing is ever lost and new Autotask
fields require no migration.

The registry drives both DDL generation (see ``db.ensure_schema``) and value
extraction (see ``extract_columns``), so the two can never drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# --- coercion helpers -------------------------------------------------------


def _coerce(value: Any, sql_type: str) -> Any:
    """Coerce a raw JSON value into something psycopg can bind for ``sql_type``."""
    if value is None or value == "":
        return None
    try:
        if sql_type == "int":
            return int(value)
        if sql_type == "numeric":
            return float(value)
        if sql_type == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return value != 0
            return str(value).strip().lower() in {"1", "true", "yes", "t"}
        if sql_type == "timestamptz":
            # Autotask returns ISO 8601; normalise the trailing Z.
            text = str(value).replace("Z", "+00:00")
            return datetime.fromisoformat(text)
        return str(value)
    except (ValueError, TypeError):
        return None


def _get_ci(record: dict[str, Any], key: str) -> Any:
    """Case-insensitive lookup so `companyID` / `companyId` / `CompanyID` all match."""
    if key in record:
        return record[key]
    lowered = key.lower()
    for k, v in record.items():
        if k.lower() == lowered:
            return v
    return None


PG_TYPES = {
    "int": "BIGINT",
    "numeric": "NUMERIC",
    "bool": "BOOLEAN",
    "timestamptz": "TIMESTAMPTZ",
    "text": "TEXT",
}


@dataclass(frozen=True)
class Column:
    """A typed column extracted from the raw record."""

    name: str  # database column name (snake_case)
    field: str  # source JSON field (matched case-insensitively)
    type: str  # one of PG_TYPES keys

    @property
    def pg_type(self) -> str:
        return PG_TYPES[self.type]


@dataclass(frozen=True)
class Entity:
    name: str  # registry key + local table name (snake_case, plural)
    api_name: str  # Autotask REST entity name
    phase: int  # sync order: parents (1) before children (3)
    columns: list[Column]
    incremental_field: str | None = None  # JSON field for incremental watermark
    fts_columns: tuple[str, ...] = ()  # typed text columns fed into the tsvector

    def extract_columns(self, record: dict[str, Any]) -> dict[str, Any]:
        return {c.name: _coerce(_get_ci(record, c.field), c.type) for c in self.columns}


def _col(name: str, field: str, type_: str) -> Column:
    return Column(name=name, field=field, type=type_)


# --- registry ---------------------------------------------------------------
# Field-name guesses below are a convenience layer. Any mismatch simply yields a
# NULL typed column; the full record is always preserved in `data` JSONB.

REGISTRY: dict[str, Entity] = {}


def _register(entity: Entity) -> None:
    REGISTRY[entity.name] = entity


_register(
    Entity(
        name="companies",
        api_name="Companies",
        phase=1,
        incremental_field="lastActivityDate",
        fts_columns=("name",),
        columns=[
            _col("name", "companyName", "text"),
            _col("company_type", "companyType", "int"),
            _col("phone", "phone", "text"),
            _col("city", "city", "text"),
            _col("state", "state", "text"),
            _col("is_active", "isActive", "bool"),
            _col("last_activity_date", "lastActivityDate", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="resources",
        api_name="Resources",
        phase=1,
        incremental_field=None,
        fts_columns=("first_name", "last_name", "email"),
        columns=[
            _col("user_name", "userName", "text"),
            _col("first_name", "firstName", "text"),
            _col("last_name", "lastName", "text"),
            _col("email", "email", "text"),
            _col("title", "title", "text"),
            _col("is_active", "isActive", "bool"),
        ],
    )
)

_register(
    Entity(
        name="contacts",
        api_name="Contacts",
        phase=2,
        incremental_field="lastActivityDate",
        fts_columns=("first_name", "last_name", "email"),
        columns=[
            _col("company_id", "companyID", "int"),
            _col("first_name", "firstName", "text"),
            _col("last_name", "lastName", "text"),
            _col("email", "emailAddress", "text"),
            _col("title", "title", "text"),
            _col("is_active", "isActive", "bool"),
            _col("last_activity_date", "lastActivityDate", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="tickets",
        api_name="Tickets",
        phase=2,
        incremental_field="lastActivityDate",
        fts_columns=("title", "description"),
        columns=[
            _col("ticket_number", "ticketNumber", "text"),
            _col("company_id", "companyID", "int"),
            _col("contact_id", "contactID", "int"),
            _col("title", "title", "text"),
            _col("description", "description", "text"),
            _col("status", "status", "int"),
            _col("priority", "priority", "int"),
            _col("queue_id", "queueID", "int"),
            _col("issue_type", "issueType", "int"),
            _col("assigned_resource_id", "assignedResourceID", "int"),
            _col("create_date", "createDate", "timestamptz"),
            _col("due_date_time", "dueDateTime", "timestamptz"),
            _col("completed_date", "completedDate", "timestamptz"),
            _col("last_activity_date", "lastActivityDate", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="contracts",
        api_name="Contracts",
        phase=2,
        incremental_field=None,
        fts_columns=("contract_name",),
        columns=[
            _col("company_id", "companyID", "int"),
            _col("contract_name", "contractName", "text"),
            _col("contract_type", "contractType", "int"),
            _col("status", "status", "int"),
            _col("start_date", "startDate", "timestamptz"),
            _col("end_date", "endDate", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="configuration_items",
        api_name="ConfigurationItems",
        phase=2,
        incremental_field=None,
        fts_columns=("reference_title", "serial_number"),
        columns=[
            _col("company_id", "companyID", "int"),
            _col("reference_title", "referenceTitle", "text"),
            _col("serial_number", "serialNumber", "text"),
            _col("configuration_item_type", "configurationItemType", "int"),
            _col("is_active", "isActive", "bool"),
            _col("install_date", "installDate", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="projects",
        api_name="Projects",
        phase=2,
        incremental_field=None,
        fts_columns=("project_name",),
        columns=[
            _col("company_id", "companyID", "int"),
            _col("project_name", "projectName", "text"),
            _col("status", "status", "int"),
            _col("project_type", "type", "int"),
            _col("start_date", "startDate", "timestamptz"),
            _col("end_date", "endDate", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="opportunities",
        api_name="Opportunities",
        phase=2,
        incremental_field=None,
        fts_columns=("title",),
        columns=[
            _col("company_id", "companyID", "int"),
            _col("title", "title", "text"),
            _col("amount", "amount", "numeric"),
            _col("stage", "stage", "int"),
            _col("status", "status", "int"),
            _col("probability", "probability", "numeric"),
            _col("projected_close_date", "projectedCloseDate", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="ticket_notes",
        api_name="TicketNotes",
        phase=3,
        incremental_field="lastActivityDate",
        fts_columns=("title", "description"),
        columns=[
            _col("ticket_id", "ticketID", "int"),
            _col("title", "title", "text"),
            _col("description", "description", "text"),
            _col("note_type", "noteType", "int"),
            _col("create_date_time", "createDateTime", "timestamptz"),
            _col("last_activity_date", "lastActivityDate", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="tasks",
        api_name="Tasks",
        phase=3,
        incremental_field=None,
        fts_columns=("title", "description"),
        columns=[
            _col("project_id", "projectID", "int"),
            _col("title", "title", "text"),
            _col("description", "description", "text"),
            _col("status", "status", "int"),
            _col("assigned_resource_id", "assignedResourceID", "int"),
            _col("create_date_time", "createDateTime", "timestamptz"),
        ],
    )
)

_register(
    Entity(
        name="contract_services",
        api_name="ContractServices",
        phase=3,
        incremental_field=None,
        columns=[
            _col("contract_id", "contractID", "int"),
            _col("service_id", "serviceID", "int"),
            _col("unit_price", "unitPrice", "numeric"),
            _col("unit_cost", "unitCost", "numeric"),
            _col("units", "units", "numeric"),
        ],
    )
)

_register(
    Entity(
        name="time_entries",
        api_name="TimeEntries",
        phase=3,
        incremental_field=None,
        fts_columns=("summary_notes",),
        columns=[
            _col("ticket_id", "ticketID", "int"),
            _col("task_id", "taskID", "int"),
            _col("resource_id", "resourceID", "int"),
            _col("date_worked", "dateWorked", "timestamptz"),
            _col("hours_worked", "hoursWorked", "numeric"),
            _col("hours_to_bill", "hoursToBill", "numeric"),
            _col("billable_to_account", "billableToAccount", "bool"),
            _col("summary_notes", "summaryNotes", "text"),
        ],
    )
)


def get_entity(name: str) -> Entity:
    try:
        return REGISTRY[name]
    except KeyError:
        raise KeyError(
            f"Unknown entity '{name}'. Known: {', '.join(sorted(REGISTRY))}"
        ) from None


def resolve_entities(names: list[str] | None) -> list[Entity]:
    """Return entities to sync (all if ``names`` is None), ordered by phase."""
    chosen = [get_entity(n) for n in names] if names else list(REGISTRY.values())
    return sorted(chosen, key=lambda e: (e.phase, e.name))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
