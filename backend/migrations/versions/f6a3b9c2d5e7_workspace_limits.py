"""admin-set limits per workspace: workspaces.limits

Revision ID: f6a3b9c2d5e7
Revises: e5f2a8b1c4d6
"""
from alembic import op
import sqlalchemy as sa

revision = "f6a3b9c2d5e7"
down_revision = "e5f2a8b1c4d6"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("workspaces") as batch:
        batch.add_column(sa.Column("limits", sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table("workspaces") as batch:
        batch.drop_column("limits")
