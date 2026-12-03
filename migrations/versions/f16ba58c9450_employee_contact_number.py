"""Add optional employee contact number without changing identities or links."""
from alembic import op
import sqlalchemy as sa

revision = "f16ba58c9450"
down_revision = "e05a947fb834"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("employee", sa.Column("contact_number", sa.String(30), nullable=True))


def downgrade():
    op.drop_column("employee", "contact_number")
