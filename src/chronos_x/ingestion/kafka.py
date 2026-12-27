"""Kafka-compatible ingestion (streaming profile).

One topic per tenant, so broker ACLs decide who may write for a tenant; the message key is
`tenant/series`, so all revisions of a series stay in one partition. Events and the next offset are
written in one PostgreSQL transaction and only then acknowledged to the broker. After a crash or a
rebalance the stored offset wins, so a message may be delivered twice but counts once.
"""

import csv
import json
import logging
import random
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic
from prometheus_client import Gauge
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from chronos_x.core.settings import get_settings
from chronos_x.db import repositories as repo
from chronos_x.db.models import StreamOffset, Tenant
from chronos_x.db.session import transaction
from chronos_x.observability.audit import audit

log = logging.getLogger("chronos.stream")
LAG = Gauge("chronos_stream_lag_messages", "Messages behind the broker", ["partition"])
MAX_BATCH = 500


def topic_for(slug: str) -> str:
    return f"chronos.demand.{slug}"


def ensure_topic(slug: str, partitions: int = 3) -> None:
    admin = AdminClient({"bootstrap.servers": get_settings().kafka_bootstrap})
    for f in admin.create_topics([NewTopic(topic_for(slug), partitions, 1)]).values():
        try:
            f.result(15)
        except KafkaException as e:
            if e.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise


def produce_csv(slug: str, path: Path, seed: int = 42, duplicates: float = 0.05) -> int:
    """Replay a revision-event CSV out of order, with some duplicates."""
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    rng = random.Random(seed)
    rows += rng.sample(rows, int(len(rows) * duplicates))
    rng.shuffle(rows)
    p = Producer({"bootstrap.servers": get_settings().kafka_bootstrap, "enable.idempotence": True})
    for r in rows:
        p.produce(topic_for(slug), key=f"{slug}/{r['series_id']}", value=json.dumps(r))
        p.poll(0)
    if left := p.flush(30):
        raise RuntimeError(f"{left} messages were not delivered")
    return len(rows)


def _offset(m: Message) -> int:
    offset = m.offset()
    assert offset is not None  # only messages that were never delivered lack one
    return offset


def store(s: Session, tenant_id: uuid.UUID, actor: uuid.UUID, msgs: list[Message], replay: bool) -> int:  # fmt: skip
    """Persist one partition's messages and its next offset in the caller's transaction."""
    topic, partition = msgs[0].topic(), msgs[0].partition()
    first, last = _offset(msgs[0]), _offset(msgs[-1])
    s.execute(insert(StreamOffset).values(tenant_id=tenant_id, topic=topic, partition=partition, next_offset=0)
              .on_conflict_do_nothing())  # fmt: skip
    row = s.scalars(select(StreamOffset).where(StreamOffset.tenant_id == tenant_id, StreamOffset.topic == topic,
                                               StreamOffset.partition == partition).with_for_update()).one()  # fmt: skip
    new = [m for m in msgs if _offset(m) >= row.next_offset]
    if not new:
        return 0
    tenant = s.get(Tenant, tenant_id)
    assert tenant
    now = repo.workspace_cutoff(tenant) if tenant.simulation else datetime.now(UTC)
    good: list[Any] = []
    bad: list[bytes] = []
    for m in new:
        body = m.value() or b""
        try:
            event = json.loads(body)
        except (ValueError, RecursionError):
            event = None
        if isinstance(event, dict):
            good.append(event)
        else:
            bad.append(body)
    label = f"stream-{partition}-{max(first, row.next_offset)}"

    def load(name: str, raw: bytes) -> str:
        return repo.import_file(s, tenant_id, actor, name, raw, "events",
                                received_at=None if replay else now).status  # fmt: skip

    if good and load(f"{label}.json", json.dumps(good).encode()) == "rejected" and len(good) > 1:
        for i, event in enumerate(good):  # one malformed event must not reject its neighbours
            load(f"{label}-{i}.json", json.dumps([event]).encode())
    for i, body in enumerate(bad):  # dead letters: kept as raw files with a recorded reason
        load(f"{label}-dead-{i}.bin", body or b"empty")
    row.next_offset, row.updated_at = last + 1, datetime.now(UTC)
    audit(s, "stream_import", "success", tenant_id=tenant_id, actor_id=actor, object_type="partition",
          object_id=partition, events=len(good), dead_letters=len(bad), through=last)  # fmt: skip
    return len(new)


def consume(
    slug: str, *, replay: bool = False, idle_seconds: float | None = None, group: str | None = None,
    stop: Callable[[], bool] = lambda: False, acknowledge: bool = True, max_batch: int = MAX_BATCH,
) -> int:  # fmt: skip
    """Run until stopped, or until no message arrives for `idle_seconds`. Returns stored messages."""
    with transaction(role="worker") as s:
        found = s.execute(text("SELECT tenant_id, identity_id FROM stream_actor(:s)"), {"s": slug}).first()  # fmt: skip
    if found is None:
        raise SystemExit(f"streaming is not enabled for {slug!r}; run `chronos stream-enable`")
    tenant_id, actor = found
    topic = topic_for(slug)
    c = Consumer({"bootstrap.servers": get_settings().kafka_bootstrap, "group.id": group or f"chronos-{slug}",
                  "enable.auto.commit": False, "auto.offset.reset": "earliest", "session.timeout.ms": 10_000,
                  "queued.max.messages.kbytes": 16_384, "fetch.message.max.bytes": 1_048_576})  # fmt: skip

    def assigned(consumer: Consumer, parts: list[TopicPartition]) -> None:
        with transaction(tenant_id, role="worker") as s:
            known = {o.partition: o.next_offset for o in s.scalars(
                select(StreamOffset).where(StreamOffset.tenant_id == tenant_id, StreamOffset.topic == topic))}  # fmt: skip
        for p in parts:
            if p.partition in known:
                p.offset = known[p.partition]
        consumer.assign(parts)

    c.subscribe([topic], on_assign=assigned)
    total, quiet_since = 0, None
    try:
        while not stop():
            msgs = c.consume(max_batch, timeout=0.5)
            for e in (m.error() for m in msgs):
                if e and (e.fatal() or not e.retriable()):
                    raise KafkaException(e)
            msgs = [m for m in msgs if not m.error()]
            if not msgs:
                now = datetime.now(UTC)
                quiet_since = quiet_since or now
                assigned_now = bool(c.assignment())
                if idle_seconds is not None and assigned_now and (now - quiet_since).total_seconds() >= idle_seconds:  # fmt: skip
                    break
                continue
            quiet_since = None
            by_partition: dict[int, list[Message]] = {}
            for m in msgs:
                by_partition.setdefault(m.partition() or 0, []).append(m)
            for partition, batch in by_partition.items():
                reached = _offset(batch[-1]) + 1
                with transaction(tenant_id, role="worker") as s:
                    total += store(s, tenant_id, actor, batch, replay)
                if acknowledge:
                    c.commit(offsets=[TopicPartition(topic, partition, reached)], asynchronous=False)  # fmt: skip
                _, high = c.get_watermark_offsets(TopicPartition(topic, partition), cached=True)
                LAG.labels(partition).set(max(0, high - reached))
    finally:
        c.close()
    return total


def enable(slug: str) -> None:
    """Owner only: create the service identity. It has no password and no membership, so it cannot sign in."""
    from chronos_x.db.models import Identity
    from chronos_x.db.session import owner_transaction

    email = f"stream@{slug}.service"
    with owner_transaction() as s:
        if s.scalar(select(Tenant.id).where(Tenant.slug == slug)) is None:
            raise SystemExit(f"unknown workspace {slug!r}")
        if s.scalar(select(Identity.id).where(Identity.email == email)) is None:
            s.add(Identity(email=email, display_name="Demand stream", password_hash="!"))  # noqa: S106 - matches no password
