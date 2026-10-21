"""drop invites (team feature removed)

Revision ID: b7c2d1e4f901
Revises: 68191b17ad88
"""
from alembic import op
import sqlalchemy as sa
import web.models

revision = "b7c2d1e4f901"
down_revision = "68191b17ad88"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_table("invites")


def downgrade():
    op.create_table(
        "invites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("invited_by", sa.Integer(), nullable=True),
        sa.Column("created_at", web.models.UTCDateTime(timezone=True), nullable=True),
        sa.Column("expires_at", web.models.UTCDateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", web.models.UTCDateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["invited_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
