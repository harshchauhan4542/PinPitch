"""google sign-in: users.google_sub, users.has_password

Revision ID: c3a9e5d2b710
Revises: b7c2d1e4f901
"""
from alembic import op
import sqlalchemy as sa

revision = "c3a9e5d2b710"
down_revision = "b7c2d1e4f901"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("has_password", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column("google_sub", sa.String(length=64), nullable=True))
        batch.create_unique_constraint("uq_users_google_sub", ["google_sub"])


def downgrade():
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("uq_users_google_sub", type_="unique")
        batch.drop_column("google_sub")
        batch.drop_column("has_password")
