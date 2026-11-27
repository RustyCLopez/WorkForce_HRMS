"""Add a personal photo for every account role.

Revision ID: b72f614c8501
Revises: a000ca69048f
"""
from alembic import op
import sqlalchemy as sa

revision = "b72f614c8501"
down_revision = "a000ca69048f"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user", sa.Column("photo", sa.Text(), nullable=True))
    users = sa.table("user", sa.column("id", sa.Integer()), sa.column("photo", sa.Text()))
    employees = sa.table("employee", sa.column("user_id", sa.Integer()), sa.column("photo", sa.Text()))
    op.execute(users.update().values(photo=sa.select(employees.c.photo).where(employees.c.user_id == users.c.id).scalar_subquery()))


def downgrade():
    op.drop_column("user", "photo")
