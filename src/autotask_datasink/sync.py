"""Phased full / incremental sync engine."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from . import db
from .autotask_client import AutotaskClient, incremental_filter
from .config import Settings
from .entities import Entity, resolve_entities, utcnow

logger = logging.getLogger(__name__)

BATCH_SIZE = 500


@dataclass
class EntityResult:
    entity: str
    mode: str
    records: int
    status: str
    error: str | None = None


def _sync_entity(
    settings: Settings,
    client: AutotaskClient,
    entity: Entity,
    *,
    full: bool,
) -> EntityResult:
    dsn = settings.database_url
    started = utcnow()

    watermark = None if full else db.get_watermark(dsn, entity.name)
    use_incremental = (
        not full and entity.incremental_field is not None and watermark is not None
    )
    mode = "incremental" if use_incremental else "full"

    if use_incremental:
        since = watermark.isoformat()
        filters = incremental_filter(entity.incremental_field, since)
        logger.info("Sync %s (incremental since %s)", entity.name, since)
    else:
        filters = None
        logger.info("Sync %s (full)", entity.name)

    log_id = db.start_sync_log(dsn, entity.name, mode)
    total = 0
    batch: list[dict] = []
    try:
        for record in client.query_all(entity.api_name, filters=filters):
            batch.append(record)
            if len(batch) >= BATCH_SIZE:
                total += db.upsert_records(dsn, entity, batch)
                batch = []
        if batch:
            total += db.upsert_records(dsn, entity, batch)
    except Exception as exc:  # noqa: BLE001 - record failure, continue other entities
        logger.exception("Sync failed for %s", entity.name)
        db.finish_sync_log(dsn, log_id, records=total, status="error", error=str(exc))
        db.update_sync_state(
            dsn, entity.name, mode=mode, watermark=None, records=total,
            status="error", error=str(exc),
        )
        return EntityResult(entity.name, mode, total, "error", str(exc))

    # Advance the watermark to when this sync started (with idempotent overlap).
    new_watermark = started if entity.incremental_field else None
    db.finish_sync_log(dsn, log_id, records=total, status="success")
    db.update_sync_state(
        dsn, entity.name, mode=mode, watermark=new_watermark, records=total,
        status="success",
    )
    logger.info("Synced %s: %d records (%s)", entity.name, total, mode)
    return EntityResult(entity.name, mode, total, "success")


def run_sync(settings: Settings, *, full: bool) -> list[EntityResult]:
    """Sync all selected entities, ordered by dependency phase."""
    settings.require_autotask_credentials()
    entities = resolve_entities(settings.selected_entities())
    results: list[EntityResult] = []
    with AutotaskClient(
        settings.autotask_username,
        settings.autotask_secret,
        settings.autotask_integration_code,
        base_url=settings.autotask_api_base_url or None,
        page_size=settings.autotask_page_size,
    ) as client:
        current_phase = None
        for entity in entities:
            if entity.phase != current_phase:
                current_phase = entity.phase
                logger.info("=== Phase %d ===", current_phase)
            results.append(_sync_entity(settings, client, entity, full=full))
    ok = sum(r.records for r in results if r.status == "success")
    errs = [r.entity for r in results if r.status == "error"]
    logger.info(
        "Sync complete: %d records across %d entities%s",
        ok,
        len(results),
        f"; errors: {', '.join(errs)}" if errs else "",
    )
    return results
