"""share Google results between customers: places_cache (per workspace) -> cached_queries

Revision ID: e5f2a8b1c4d6
Revises: d4e1f7a9c2b3
"""
from alembic import op
import sqlalchemy as sa

from web.models import UTCDateTime

revision = "e5f2a8b1c4d6"
down_revision = "d4e1f7a9c2b3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "cached_queries",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("fetched_at", UTCDateTime(timezone=True), nullable=True),
    )
    # Keep the newest copy of each query, so nothing already paid for is fetched again.
    op.execute("""
        INSERT INTO cached_queries (key, data, fetched_at)
        SELECT p.key, p.data, p.fetched_at FROM places_cache p
        WHERE p.workspace_id = (SELECT q.workspace_id FROM places_cache q WHERE q.key = p.key
                                ORDER BY q.fetched_at DESC, q.workspace_id LIMIT 1)
    """)
    op.drop_table("places_cache")


def downgrade():
    op.create_table(
        "places_cache",
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("fetched_at", UTCDateTime(timezone=True), nullable=True),
    )
    op.drop_table("cached_queries")
