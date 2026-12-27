"""Create or refresh the two runtime login roles from the URLs in .env. Idempotent; owner only."""

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from chronos_x.core.settings import get_settings


def ensure_roles() -> None:
    st = get_settings()
    e = create_engine(st.database_url, isolation_level="AUTOCOMMIT")
    try:
        with e.connect() as c:
            for role in ("app", "worker"):
                url = make_url(st.url_for(role))
                if url.username != f"chronos_{role}" or not url.password:
                    raise SystemExit(f"CHRONOS_{role.upper()}_DATABASE_URL must use chronos_{role}")
                exists = c.scalar(
                    text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": url.username}
                )
                # Utility statements cannot take bind parameters; quote_literal escapes the password.
                pw = c.scalar(text("SELECT quote_literal(:p)"), {"p": url.password})
                verb = "ALTER" if exists else "CREATE"
                c.execute(text(f"{verb} ROLE chronos_{role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                               f"NOBYPASSRLS NOINHERIT PASSWORD {pw}".replace(":", "\\:")))  # fmt: skip
    finally:
        e.dispose()
