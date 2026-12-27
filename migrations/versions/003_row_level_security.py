"""row-level security, runtime roles and least-privilege grants

Revision ID: 003
Revises: 002

chronos_app (API) and chronos_worker own nothing and cannot bypass row security. Every row access
needs the transaction-scoped setting app.tenant_id; without it the policies match no rows. Three
SECURITY DEFINER functions cover the lookups that must happen before a tenant is known.
"""

from alembic import op

revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None

CTX = "nullif(current_setting('app.tenant_id', true), '')::uuid"
RW = "SELECT, INSERT, UPDATE"
# table: (app privileges, worker privileges)
GRANTS = {
    "memberships": ("SELECT, UPDATE", ""),
    "sessions": (RW, ""),
    "audit_events": ("SELECT, INSERT", "INSERT"),
    "imports": (RW, RW),
    "series": (RW, RW),
    "observations": ("SELECT, INSERT", "SELECT, INSERT"),
    "covariates": ("SELECT, INSERT", "SELECT, INSERT"),
    "stream_offsets": ("SELECT", RW),
    "quality_issues": ("SELECT, INSERT", "SELECT, INSERT"),
    "snapshots": (RW, RW),
    "snapshot_rows": ("SELECT, INSERT", "SELECT, INSERT"),
    "runs": (RW, "SELECT, UPDATE"),
    "run_events": ("SELECT, INSERT", "SELECT, INSERT"),
    "forecasts": ("SELECT", "SELECT, INSERT"),
    "run_metrics": ("SELECT", "SELECT, INSERT"),
    "sim_truth": ("SELECT", "SELECT"),
    "plans": (RW, "SELECT"),
    "model_versions": ("SELECT, UPDATE", RW),
    "model_aliases": (RW, "SELECT"),
    "approvals": (RW, "SELECT"),
    "janus_state": (RW, RW),
    "janus_transitions": ("SELECT, INSERT", "SELECT, INSERT"),
    "drift_events": ("SELECT", "SELECT, INSERT"),
    "metric_windows": ("SELECT", "SELECT, INSERT"),
    "scenarios": ("SELECT, INSERT", "SELECT"),
    "export_requests": ("SELECT, INSERT", ""),
}
FUNCTIONS = {
    "auth_identity(p_email text)": (
        "TABLE (id uuid, password_hash text)",
        "SELECT i.id, i.password_hash FROM public.identities i WHERE i.email = p_email",
    ),
    "auth_membership(p_identity uuid)": (
        "uuid",
        "SELECT m.tenant_id FROM public.memberships m WHERE m.identity_id = p_identity "
        "ORDER BY m.tenant_id LIMIT 1",
    ),
    "auth_session(p_token_hash text)": (
        "uuid",
        "SELECT s.tenant_id FROM public.sessions s WHERE s.id = p_token_hash",
    ),
}


def upgrade() -> None:
    for role in ("chronos_app", "chronos_worker"):
        op.execute(f"""DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                CREATE ROLE {role} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            END IF; END $$""")
        op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
        op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}")
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")

    for table, privileges in GRANTS.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        for role, privs in zip(("chronos_app", "chronos_worker"), privileges, strict=True):
            if privs:
                op.execute(f"GRANT {privs} ON {table} TO {role}")
        if table != "audit_events":
            op.execute(f"CREATE POLICY tenant_isolation ON {table} "
                       f"USING (tenant_id = {CTX}) WITH CHECK (tenant_id = {CTX})")  # fmt: skip
    op.execute("GRANT DELETE ON metric_windows TO chronos_worker")
    op.execute("GRANT DELETE ON model_aliases TO chronos_app")  # failed first promotion

    # Failed sign-ins have no tenant yet; they can be written but are readable by no tenant.
    op.execute(f"CREATE POLICY audit_read ON audit_events FOR SELECT USING (tenant_id = {CTX})")
    op.execute("CREATE POLICY audit_append ON audit_events FOR INSERT "
               f"WITH CHECK (tenant_id IS NULL OR tenant_id = {CTX})")  # fmt: skip

    for table in ("tenants", "identities"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY own_tenant ON tenants USING (id = {CTX}) WITH CHECK (id = {CTX})")
    op.execute("CREATE POLICY own_members ON identities FOR SELECT USING "
               "(EXISTS (SELECT 1 FROM memberships m WHERE m.identity_id = identities.id))")  # fmt: skip
    op.execute("GRANT SELECT, UPDATE ON tenants TO chronos_app")
    op.execute("GRANT SELECT ON tenants TO chronos_worker")
    op.execute("GRANT SELECT (id, email, display_name, created_at) ON identities TO chronos_app")

    # Queue operations run before a tenant is known, and only while no tenant context is set.
    op.execute("CREATE POLICY worker_queue ON runs TO chronos_worker "
               f"USING ({CTX} IS NULL) WITH CHECK ({CTX} IS NULL)")  # fmt: skip

    for signature, (returns, body) in FUNCTIONS.items():
        name = signature.split("(")[0]
        op.execute(f"CREATE FUNCTION {signature} RETURNS {returns} LANGUAGE sql STABLE "
                   f"SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$ {body} $$")  # fmt: skip
        args = "uuid" if "uuid" in signature else "text"
        op.execute(f"REVOKE ALL ON FUNCTION {name}({args}) FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {name}({args}) TO chronos_app")


def downgrade() -> None:
    for signature in FUNCTIONS:
        args = "uuid" if "uuid" in signature else "text"
        op.execute(f"DROP FUNCTION {signature.split('(')[0]}({args})")
    op.execute("DROP POLICY worker_queue ON runs")
    policies = {t: ["tenant_isolation"] for t in GRANTS} | {
        "audit_events": ["audit_read", "audit_append"],
        "tenants": ["own_tenant"],
        "identities": ["own_members"],
    }
    for table, names in policies.items():
        for name in names:
            op.execute(f"DROP POLICY {name} ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    for role in ("chronos_app", "chronos_worker"):
        op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}")
        op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role}")
        op.execute(f"REVOKE USAGE ON SCHEMA public FROM {role}")
