"""Recreate the disposable chronos_e2e database and print shell exports that point at it."""

import shlex
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from chronos_x.core.settings import Settings

NAME = f"chronos_e2e_{int(sys.argv[1])}"
st = Settings()
admin = create_engine(make_url(st.database_url).set(database="postgres"), isolation_level="AUTOCOMMIT")  # fmt: skip
with admin.connect() as c:
    c.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
    c.execute(text(f"CREATE DATABASE {NAME}"))
admin.dispose()
for key, url in (("", st.database_url), ("APP_", st.url_for("app")), ("WORKER_", st.url_for("worker"))):  # fmt: skip
    value = make_url(url).set(database=NAME).render_as_string(hide_password=False)
    print(f"export CHRONOS_{key}DATABASE_URL={shlex.quote(value)}")
