"""T04 and stream recovery against a real Kafka-compatible broker (compose profile `streaming`)."""

import json
import threading
import time
import uuid
from datetime import date
from typing import Any

import numpy as np
import pytest
from confluent_kafka import KafkaException, Producer
from confluent_kafka.admin import AdminClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import ProgrammingError

from chronos_x.core.settings import get_settings
from chronos_x.db.models import Import, Observation, QualityIssue, Series, StreamOffset, Tenant
from chronos_x.db.session import owner_transaction, transaction
from chronos_x.fixtures.generate import SMOKE_TENANTS, generate_series
from chronos_x.ingestion import kafka
from tests.integration.test_replay import CUTOFF, _reference_digest

pytestmark = pytest.mark.postgres
SLUGS = [t.slug for t in SMOKE_TENANTS]


@pytest.fixture(scope="module")
def stream(seeded: dict[str, Any]) -> Any:
    """Private topics, so a demo stream on the same broker is not touched."""
    admin = AdminClient({"bootstrap.servers": get_settings().kafka_bootstrap})
    try:
        admin.list_topics(timeout=3)
    except KafkaException:
        pytest.skip("no broker; run `docker compose --profile streaming up -d`")
    prefix = f"test.{uuid.uuid4().hex[:8]}."
    mp = pytest.MonkeyPatch()
    mp.setattr(kafka, "topic_for", lambda slug: prefix + slug)
    for slug in SLUGS:
        kafka.enable(slug)
        kafka.ensure_topic(slug)
    yield prefix
    for f in admin.delete_topics([prefix + s for s in SLUGS]).values():
        f.result(15)
    mp.undo()


def send(slug: str, bodies: list[Any], key: str = "k") -> None:
    p = Producer({"bootstrap.servers": get_settings().kafka_bootstrap})
    for b in bodies:
        p.produce(kafka.topic_for(slug), key=key,
                  value=b if isinstance(b, bytes) else json.dumps(b))  # fmt: skip
    assert p.flush(15) == 0


def drain(slug: str, **kw: Any) -> int:
    return kafka.consume(slug, group=f"g-{uuid.uuid4().hex}", idle_seconds=1, **kw)


def events(series: str, rows: int, seed: int = 5) -> list[dict[str, str]]:
    t = SMOKE_TENANTS[0]
    data = generate_series(t.hotels[1], t, date(2025, 3, 3), 120, np.random.SeedSequence(seed))
    return [
        r | {"series_id": series, "event_id": f"{series}-{r['event_id']}"}
        for r in data.events[:rows]
    ]


def count(slug: str, series: str) -> int:
    with owner_transaction() as s:
        return s.scalar(select(func.count()).select_from(Observation).join(Series, Series.id == Observation.series_id)
                        .join(Tenant, Tenant.id == Series.tenant_id)
                        .where(Tenant.slug == slug, Series.key == series)) or 0  # fmt: skip


def test_stream_and_batch_give_the_same_snapshot(stream: Any, login: Any) -> None:
    """T04: shuffled, duplicated messages through the broker equal the batch reference."""
    rows = events("hotel-kafka", 500)
    rng = np.random.default_rng(1)
    noisy = [rows[i] for i in rng.permutation([*range(len(rows)), *range(0, len(rows), 7)])]
    send(SLUGS[0], noisy)
    assert drain(SLUGS[0], replay=True, max_batch=50) == len(noisy)
    assert count(SLUGS[0], "hotel-kafka") == len(rows)
    snap = login("analyst@northwind.demo").post("/snapshots", json={"as_of": CUTOFF}).json()
    assert snap["digest"] == _reference_digest(rows)


def test_live_messages_become_visible_on_receipt_not_earlier(stream: Any) -> None:
    send(SLUGS[1], events("inn-live", 5))
    drain(SLUGS[1])
    with owner_transaction() as s:
        rows = s.scalars(select(Observation).join(Series, Series.id == Observation.series_id)
                         .where(Series.key == "inn-live")).all()  # fmt: skip
        assert rows and all(o.visible_at == max(o.available_at, o.received_at) for o in rows)
        assert len({o.received_at for o in rows}) == 1


def test_crash_before_broker_ack_does_not_double_count(stream: Any) -> None:
    rows = events("inn-crash", 20)
    send(SLUGS[1], rows)
    group = f"g-{uuid.uuid4().hex}"
    assert kafka.consume(SLUGS[1], group=group, idle_seconds=1, acknowledge=False) >= len(rows)
    # The broker never heard of the progress and would redeliver from the start; the ledger offset wins.
    assert kafka.consume(SLUGS[1], group=group, idle_seconds=1) == 0
    assert count(SLUGS[1], "inn-crash") == len(rows)


def test_crash_inside_the_transaction_loses_nothing(stream: Any, monkeypatch: Any) -> None:
    rows = events("inn-rollback", 10)
    send(SLUGS[1], rows)
    real = kafka.audit
    monkeypatch.setattr(
        kafka, "audit", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash"))
    )
    with pytest.raises(RuntimeError, match="crash"):
        drain(SLUGS[1])
    assert count(SLUGS[1], "inn-rollback") == 0
    monkeypatch.setattr(kafka, "audit", real)
    assert drain(SLUGS[1]) == len(rows)
    assert count(SLUGS[1], "inn-rollback") == len(rows)


def test_malformed_messages_are_kept_and_do_not_block_the_rest(stream: Any) -> None:
    good = events("inn-poison", 3)
    send(SLUGS[1], [good[0], b"\xff not json", good[1] | {"target": "-5"}, [1, 2], *good[2:]])
    drain(SLUGS[1])
    assert count(SLUGS[1], "inn-poison") == len(good) - 1
    with owner_transaction() as s:
        dead = s.scalars(select(Import).where(Import.filename.like("stream-%-dead-%"))).all()
        assert len(dead) == 2 and all(i.status == "rejected" for i in dead)
        reasons = s.scalars(select(QualityIssue.code).where(QualityIssue.import_id.in_([i.id for i in dead])))  # fmt: skip
        assert len(list(reasons)) >= 2


def test_two_consumers_share_partitions_and_a_leaver_is_replaced(stream: Any) -> None:
    group, stopped = f"g-{uuid.uuid4().hex}", threading.Event()
    totals: list[int] = []
    leaver = threading.Thread(target=lambda: totals.append(
        kafka.consume(SLUGS[0], group=group, stop=stopped.is_set, replay=True, max_batch=20)))  # fmt: skip
    stayer = threading.Thread(target=lambda: totals.append(
        kafka.consume(SLUGS[0], group=group, idle_seconds=6, replay=True, max_batch=20)))  # fmt: skip
    leaver.start()
    stayer.start()
    first, second = events("hotel-rb-1", 40, 8), events("hotel-rb-2", 40, 9)
    for i, r in enumerate(first):
        send(SLUGS[0], [r], key=f"k{i}")
    time.sleep(2)
    stopped.set()
    for i, r in enumerate(second):
        send(SLUGS[0], [r], key=f"k{i}")
    leaver.join(40)
    stayer.join(40)
    assert len(totals) == 2 and sum(totals) == len(first) + len(second)
    assert count(SLUGS[0], "hotel-rb-1") == len(first)
    assert count(SLUGS[0], "hotel-rb-2") == len(second)


def test_stream_role_stays_inside_one_tenant(stream: Any) -> None:
    with pytest.raises(SystemExit, match="not enabled"):
        kafka.consume("no-such-tenant", idle_seconds=1)
    with owner_transaction() as s:
        ids = dict(s.execute(select(Tenant.slug, Tenant.id)).tuples().all())
    with transaction(ids[SLUGS[0]], role="worker") as s:
        assert {o.tenant_id for o in s.scalars(select(StreamOffset))} <= {ids[SLUGS[0]]}
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        transaction(role="worker") as s,
    ):
        s.execute(text("SELECT email FROM identities"))
