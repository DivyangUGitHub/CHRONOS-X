"""lookup of the service identity that a stream consumer acts as

Revision ID: 004
Revises: 003

The worker role cannot read identities or list tenants. This function reveals one tenant, and only
when the owner has enabled streaming for it by creating the service identity.
"""

from alembic import op

revision = "004"
down_revision = "003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION stream_actor(p_slug text) RETURNS TABLE (tenant_id uuid, identity_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT t.id, i.id FROM public.tenants t
            JOIN public.identities i ON i.email = 'stream@' || t.slug || '.service'
            WHERE t.slug = p_slug $$""")
    op.execute("REVOKE ALL ON FUNCTION stream_actor(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION stream_actor(text) TO chronos_worker")


def downgrade() -> None:
    op.execute("DROP FUNCTION stream_actor(text)")
