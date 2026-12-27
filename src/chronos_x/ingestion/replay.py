"""Rebuild the ledger from stored raw files, independently of the observations table."""

import random
from collections.abc import Iterable
from datetime import datetime

from chronos_x.ingestion.revisions import Revision, as_of, snapshot_digest
from chronos_x.ingestion.validate import PARSERS, ColumnMap, FileRejected


def replay(
    files: Iterable[tuple[str, bytes, datetime | None, ColumnMap | None]], cutoff: datetime,
    max_rows: int, seed: int,
) -> tuple[str, int, int]:  # fmt: skip
    """(kind, raw bytes, live receipt instant, column mapping) in import order -> (digest, rows, events).

    First-stored events win identity conflicts, as during import. The surviving events are then
    shuffled, because the snapshot must not depend on arrival order.
    """
    seen: set[tuple[str, str]] = set()
    slots: set[tuple[str, object, int]] = set()
    units: dict[str, str] = {}
    ledger: list[Revision] = []
    for kind, raw, received_at, mapping in files:
        try:
            events = PARSERS[kind](raw, max_rows, mapping).events
        except FileRejected:
            continue
        for e in events:
            slot = (e.series_key, e.period, e.revision)
            if (e.source, e.event_id) in seen or units.get(e.series_key, e.unit) != e.unit:
                continue
            if slot in slots:
                continue
            seen.add((e.source, e.event_id))
            slots.add(slot)
            units[e.series_key] = e.unit
            visible = max(e.available_at, received_at or e.available_at)
            ledger.append(
                Revision(e.series_key, e.period, e.revision, e.value, visible, e.censored)
            )
    random.Random(seed).shuffle(ledger)
    snap = as_of(ledger, cutoff)
    return snapshot_digest(snap), len(snap), len(ledger)
