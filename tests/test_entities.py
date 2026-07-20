from datetime import datetime

from autotask_datasink.entities import (
    REGISTRY,
    get_entity,
    resolve_entities,
)


def test_registry_has_core_entities():
    for name in ("companies", "contacts", "tickets", "time_entries"):
        assert name in REGISTRY


def test_resolve_entities_ordered_by_phase():
    entities = resolve_entities(None)
    phases = [e.phase for e in entities]
    assert phases == sorted(phases)
    # parents (phase 1) come before deep dependents (phase 3)
    assert entities[0].phase == 1
    assert entities[-1].phase == 3


def test_extract_columns_case_insensitive_and_coercion():
    ticket = get_entity("tickets")
    record = {
        "id": 123,
        "companyID": "45",           # string int -> BIGINT
        "Title": "Server down",       # different case
        "status": 1,
        "lastActivityDate": "2024-01-02T03:04:05Z",
        "dueDateTime": "",           # empty -> None
    }
    cols = ticket.extract_columns(record)
    assert cols["company_id"] == 45
    assert cols["title"] == "Server down"
    assert cols["status"] == 1
    assert isinstance(cols["last_activity_date"], datetime)
    assert cols["due_date_time"] is None
    # A field absent from the record becomes None, never raises.
    assert cols["priority"] is None


def test_bool_coercion_handles_int_flags():
    company = get_entity("companies")
    assert company.extract_columns({"id": 1, "isActive": 1})["is_active"] is True
    assert company.extract_columns({"id": 2, "isActive": 0})["is_active"] is False


def test_unknown_entity_raises():
    try:
        get_entity("nope")
    except KeyError as exc:
        assert "Unknown entity" in str(exc)
    else:
        raise AssertionError("expected KeyError")
