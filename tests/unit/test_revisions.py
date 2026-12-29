"""T01: point-in-time snapshots over a revision ledger (§2 fixture).

Expected values are written by hand from the specification, not derived from
production code: 100 is visible at 10:00 UTC, 130 at 13:00 UTC, and the earlier
snapshot digest must not change once the revision arrives.
"""

import hashlib
from datetime import UTC, date, datetime

from chronos_x.ingestion.revisions import Revision, as_of, snapshot_digest

PERIOD = date(2026, 1, 5)


def t(hour: int) -> datetime:
    return datetime(2026, 1, 6, hour, tzinfo=UTC)


LEDGER = [
    Revision("hotel-07", PERIOD, 1, 100.0, visible_at=t(6)),
    Revision("hotel-07", PERIOD, 2, 130.0, visible_at=t(12)),
]


def test_snapshot_at_10_reads_original_value() -> None:
    assert as_of(LEDGER, t(10)) == {("hotel-07", PERIOD): (1, 100.0)}


def test_snapshot_at_13_reads_revision() -> None:
    assert as_of(LEDGER, t(13)) == {("hotel-07", PERIOD): (2, 130.0)}


def test_before_first_availability_nothing_is_visible() -> None:
    assert as_of(LEDGER, t(5)) == {}


def test_visibility_boundary_is_inclusive() -> None:
    assert as_of(LEDGER, t(12))[("hotel-07", PERIOD)] == (2, 130.0)


def test_ledger_order_does_not_matter() -> None:
    assert as_of(list(reversed(LEDGER)), t(13)) == as_of(LEDGER, t(13))


def test_original_report_digest_is_unchanged_after_revision() -> None:
    # Independent expectation: the digest format is "series|period|revision|value\n" lines.
    expected_10 = hashlib.sha256(b"hotel-07|2026-01-05|1|100\n").hexdigest()
    before = snapshot_digest(as_of(LEDGER[:1], t(10)))  # ledger before the revision lands
    after_revision_arrives = snapshot_digest(as_of(LEDGER, t(10)))
    assert before == expected_10
    assert after_revision_arrives == expected_10
    assert snapshot_digest(as_of(LEDGER, t(13))) != expected_10


def test_tombstone_removes_period() -> None:
    ledger = LEDGER + [Revision("hotel-07", PERIOD, 3, None, visible_at=t(14))]
    assert as_of(ledger, t(15)) == {}
    assert as_of(ledger, t(13)) == {("hotel-07", PERIOD): (2, 130.0)}
