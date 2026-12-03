"""Keep effective-dated default shifts without changing historical workdays."""
from datetime import date, datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "e05a947fb834"
down_revision = "d94f836ea723"
branch_labels = None
depends_on = None


def upgrade():
    history = op.create_table("default_shift_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id"), nullable=False),
        sa.Column("shift_id", sa.Integer(), sa.ForeignKey("shift.id")),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("user.id")),
        sa.UniqueConstraint("employee_id", "effective_from", name="uq_default_shift_effective"))
    op.create_index("ix_default_shift_history_employee_id", "default_shift_history", ["employee_id"])
    connection = op.get_bind()
    employees = sa.Table("employee", sa.MetaData(), autoload_with=connection)
    rows = connection.execute(sa.select(employees.c.id, employees.c.shift_id)).all()
    if rows:
        connection.execute(history.insert(), [dict(employee_id=row.id, shift_id=row.shift_id,
            effective_from=date(1000,1,1), reason="Preserved default shift before effective-date tracking",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None)) for row in rows])


def downgrade():
    # Restore the latest configured default so the prior schema can still run.
    connection = op.get_bind()
    metadata = sa.MetaData()
    history = sa.Table("default_shift_history", metadata, autoload_with=connection)
    employees = sa.Table("employee", metadata, autoload_with=connection)
    for row in connection.execute(sa.select(history).order_by(history.c.effective_from)).mappings():
        connection.execute(employees.update().where(employees.c.id==row["employee_id"]).values(shift_id=row["shift_id"]))
    op.drop_index("ix_default_shift_history_employee_id", table_name="default_shift_history")
    op.drop_table("default_shift_history")
