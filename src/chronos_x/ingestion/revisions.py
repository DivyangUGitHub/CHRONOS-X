"""Revision ledger semantics: which value of each (series, period) was visible at a cutoff."""

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime

Key = tuple[str, date]


@dataclass(frozen=True, slots=True)
class Revision:
    series_id: str
    period: date
    revision: int
    value: float | None  # None marks a tombstone (period retracted)
    visible_at: datetime  # later of source availability and receipt
    censored: bool = False


def latest_as_of(ledger: Iterable[Revision], cutoff: datetime) -> dict[Key, Revision]:
    """Latest visible non-tombstone revision per (series, period); the cutoff is inclusive.

    Ties on revision number are resolved by the later visibility time, so the result is
    independent of ledger order.
    """
    latest: dict[Key, Revision] = {}
    for r in ledger:
        if r.visible_at > cutoff:
            continue
        key = (r.series_id, r.period)
        cur = latest.get(key)
        if cur is None or (r.revision, r.visible_at) > (cur.revision, cur.visible_at):
            latest[key] = r
    return {k: r for k, r in latest.items() if r.value is not None}


def as_of(ledger: Iterable[Revision], cutoff: datetime) -> dict[Key, tuple[int, float]]:
    return {k: (r.revision, r.value) for k, r in latest_as_of(ledger, cutoff).items()}  # type: ignore[misc]


def snapshot_digest(snapshot: Mapping[Key, tuple[int, float]]) -> str:
    h = hashlib.sha256()
    for (series_id, period), (revision, value) in sorted(snapshot.items()):
        h.update(f"{series_id}|{period.isoformat()}|{revision}|{value:g}\n".encode())
    return h.hexdigest()
