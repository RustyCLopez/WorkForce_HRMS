"""Add verified employee name parts without guessing from historical names."""
from alembic import op
import sqlalchemy as sa

revision = "b38dc7ae0622"
down_revision = "a27cb69da561"
branch_labels = None
depends_on = None


def upgrade():
    for name, length in (("first_name", 80), ("middle_initial", 8), ("last_name", 80), ("name_extension", 12)):
        op.add_column("employee", sa.Column(name, sa.String(length), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM employee WHERE first_name IS NOT NULL OR middle_initial IS NOT NULL OR last_name IS NOT NULL OR name_extension IS NOT NULL")):
        raise RuntimeError("Verified employee name parts exist; preserve a backup before a lossy downgrade.")
    with op.batch_alter_table("employee") as batch:
        for name in ("first_name", "middle_initial", "last_name", "name_extension"):
            batch.drop_column(name)
