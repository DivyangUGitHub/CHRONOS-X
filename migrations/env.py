from alembic import context
from sqlalchemy import create_engine

from chronos_x.core.settings import get_settings
from chronos_x.db.models import Base

with create_engine(get_settings().database_url).connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
