from autotask_datasink.db import entity_ddl
from autotask_datasink.entities import get_entity


def test_entity_ddl_creates_table_with_typed_and_json_columns():
    stmts = entity_ddl(get_entity("tickets"))
    create = stmts[0]
    assert "CREATE TABLE IF NOT EXISTS tickets" in create
    assert "id BIGINT PRIMARY KEY" in create
    assert "company_id BIGINT" in create
    assert "data JSONB NOT NULL" in create
    assert "synced_at TIMESTAMPTZ" in create


def test_entity_ddl_includes_fts_and_gin_indexes():
    joined = "\n".join(entity_ddl(get_entity("tickets")))
    assert "search_tsv tsvector GENERATED ALWAYS AS" in joined
    assert "to_tsvector('english'" in joined
    assert "USING GIN (search_tsv)" in joined
    assert "USING GIN (data jsonb_path_ops)" in joined


def test_entity_ddl_indexes_foreign_keys():
    joined = "\n".join(entity_ddl(get_entity("tickets")))
    assert "tickets_company_id_idx" in joined
    assert "tickets_last_activity_date_idx" in joined


def test_entity_without_fts_has_no_tsv_column():
    joined = "\n".join(entity_ddl(get_entity("contract_services")))
    assert "search_tsv" not in joined
