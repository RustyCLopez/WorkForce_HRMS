"""Preserve full audit identities for valid long email addresses."""
from alembic import op
import sqlalchemy as sa

revision = "a27cb69da561"
down_revision = "f16ba58c9450"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("audit_log") as batch:
        batch.alter_column("entity", existing_type=sa.String(80), type_=sa.String(255), existing_nullable=False)


def downgrade():
    connection = op.get_bind()
    # Refuse a lossy downgrade; long audit history must remain intact.
    if connection.scalar(sa.text("SELECT COUNT(*) FROM audit_log WHERE length(entity) > 80")):
        raise RuntimeError("Audit identities longer than 80 characters exist; preserve them before downgrading.")
    with op.batch_alter_table("audit_log") as batch:
        batch.alter_column("entity", existing_type=sa.String(255), type_=sa.String(80), existing_nullable=False)
