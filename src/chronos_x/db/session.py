"""Engines per database role and transaction-scoped tenant context for row-level security."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from chronos_x.core.settings import get_settings


@lru_cache
def engine(role: str = "app") -> Engine:
    return create_engine(get_settings().url_for(role), pool_pre_ping=True, pool_size=5)


@lru_cache
def _factory(role: str) -> sessionmaker[Session]:
    return sessionmaker(engine(role), expire_on_commit=False)


def set_tenant(s: Session, tenant_id: uuid.UUID) -> None:
    # is_local=true: the value ends with the transaction, so a pooled connection never carries it over.
    s.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})


@contextmanager
def transaction(tenant_id: uuid.UUID | None = None, role: str = "app") -> Iterator[Session]:
    with _factory(role)() as s, s.begin():
        if tenant_id is not None:
            set_tenant(s, tenant_id)
        yield s


@contextmanager
def owner_transaction() -> Iterator[Session]:
    """Table owner, for seeding, backup checks and tests. Never used by the API or the worker."""
    e = create_engine(get_settings().database_url)
    try:
        with Session(e, expire_on_commit=False) as s, s.begin():
            yield s
    finally:
        e.dispose()
