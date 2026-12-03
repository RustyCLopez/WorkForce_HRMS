"""Separate presence and punctuality; retain second-accurate arrival delay."""
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from alembic import op
import sqlalchemy as sa

revision = "d94f836ea723"
down_revision = "c83e725d9612"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("attendance") as batch:
        batch.add_column(sa.Column("presence_status", sa.String(24), nullable=False, server_default="Present"))
        batch.add_column(sa.Column("punctuality_status", sa.String(16), nullable=False, server_default="On time"))
        batch.add_column(sa.Column("late_seconds", sa.Integer(), nullable=False, server_default="0"))
        batch.alter_column("late_minutes", existing_type=sa.Integer(), type_=sa.Numeric(12, 4),
                           existing_nullable=False, server_default="0")
    connection = op.get_bind()
    metadata = sa.MetaData()
    attendance = sa.Table("attendance", metadata, autoload_with=connection)
    shift = sa.Table("shift", metadata, autoload_with=connection)
    # Only derived arrival fields change. Saved payroll JSON/calculation snapshots stay intact.
    rows = connection.execute(sa.select(attendance.c.id, attendance.c.time_in, attendance.c.shift_date,
        attendance.c.status, attendance.c.source, shift.c.start, shift.c.grace_minutes)
        .join(shift, attendance.c.shift_id == shift.c.id)).mappings().all()
    for row in rows:
        seconds, punctuality = 0, "Not recorded"
        if row["time_in"]:
            start = datetime.combine(row["shift_date"], row["start"]) - timedelta(hours=8)
            delayed = row["time_in"].replace(microsecond=0) > start + timedelta(minutes=row["grace_minutes"])
            punctuality = "Late" if delayed else "On time"
            seconds = int((row["time_in"].replace(microsecond=0) - start).total_seconds()) if delayed else 0
        values = dict(presence_status="Present" if row["time_in"] else "Not recorded",
                      punctuality_status=punctuality, late_seconds=seconds,
                      late_minutes=(Decimal(seconds)/60).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
        if row["source"] != "HR Adjusted" and row["status"] in {"Present", "Late"}:
            values["status"] = "Late" if punctuality == "Late" else "Present"
        connection.execute(attendance.update().where(attendance.c.id == row["id"]).values(**values))


def downgrade():
    # Truncation is explicit for compatibility with the previous whole-minute schema.
    expression = "FLOOR(late_minutes)" if op.get_bind().dialect.name == "mysql" else "CAST(late_minutes AS INTEGER)"
    op.execute(sa.text(f"UPDATE attendance SET late_minutes = {expression}"))
    with op.batch_alter_table("attendance") as batch:
        batch.alter_column("late_minutes", existing_type=sa.Numeric(12, 4), type_=sa.Integer(), existing_nullable=False,
                           server_default=None)
        batch.drop_column("late_seconds")
        batch.drop_column("punctuality_status")
        batch.drop_column("presence_status")
