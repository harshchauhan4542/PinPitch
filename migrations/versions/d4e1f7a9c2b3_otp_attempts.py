"""one-time email codes: tokens.attempts

Revision ID: d4e1f7a9c2b3
Revises: c3a9e5d2b710
"""
from alembic import op
import sqlalchemy as sa

revision = "d4e1f7a9c2b3"
down_revision = "c3a9e5d2b710"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("tokens") as batch:
        batch.add_column(sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    with op.batch_alter_table("tokens") as batch:
        batch.drop_column("attempts")
