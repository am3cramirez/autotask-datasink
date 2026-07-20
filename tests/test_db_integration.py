"""Integration tests that exercise the real schema + upsert path.

Skipped automatically unless a reachable Postgres is provided via TEST_DATABASE_URL
(falls back to DATABASE_URL).
"""

import os

import psycopg
import pytest

from autotask_datasink import db
from autotask_datasink.entities import get_entity

DSN = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")


def _db_available() -> bool:
    if not DSN:
        return False
    try:
        with psycopg.connect(DSN, connect_timeout=3):
            return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _db_available(), reason="no reachable Postgres (set TEST_DATABASE_URL)"
)


@pytest.fixture(autouse=True)
def _clean_pool():
    db.close_pool()
    yield
    db.close_pool()


def test_migrate_upsert_and_search():
    db.migrate(DSN, ["companies", "tickets"])

    companies = get_entity("companies")
    tickets = get_entity("tickets")

    n = db.upsert_records(
        DSN,
        companies,
        [{"id": 1, "companyName": "Acme Corp", "isActive": 1}],
    )
    assert n == 1

    inserted = db.upsert_records(
        DSN,
        tickets,
        [
            {
                "id": 100,
                "ticketNumber": "T20240101.0001",
                "companyID": 1,
                "title": "Email server outage",
                "description": "Exchange is down for everyone",
                "status": 1,
                "lastActivityDate": "2024-01-01T10:00:00Z",
            }
        ],
    )
    assert inserted == 1

    # Re-sync the same ticket (full record, changed status) must update, not duplicate.
    db.upsert_records(
        DSN,
        tickets,
        [
            {
                "id": 100,
                "ticketNumber": "T20240101.0001",
                "companyID": 1,
                "title": "Email server outage",
                "description": "Exchange is down for everyone",
                "status": 5,
                "lastActivityDate": "2024-01-02T09:00:00Z",
            }
        ],
    )
    assert db.row_count(DSN, "tickets") == 1
    status_rows = db.fetch(DSN, "SELECT status FROM tickets WHERE id = %s", (100,))
    assert status_rows[0]["status"] == 5

    # Full-text search over the generated tsvector.
    rows = db.fetch(
        DSN,
        "SELECT id, title FROM tickets "
        "WHERE search_tsv @@ plainto_tsquery('english', %s)",
        ("outage",),
    )
    assert any(r["id"] == 100 for r in rows)

    # Raw JSON preserved in `data`.
    data_rows = db.fetch(DSN, "SELECT data FROM tickets WHERE id = %s", (100,))
    assert data_rows[0]["data"]["ticketNumber"] == "T20240101.0001"


def test_readonly_query_rejects_writes():
    with pytest.raises(ValueError):
        db.run_readonly_query(DSN, "DELETE FROM companies")
    with pytest.raises(ValueError):
        db.run_readonly_query(DSN, "SELECT 1; DROP TABLE companies")
