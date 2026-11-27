"""Add review workflows and effective payroll configuration without replacing records."""
from alembic import op
import sqlalchemy as sa

revision = "c83e725d9612"
down_revision = "b72f614c8501"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("shift_assignment", sa.Column("cancelled_at", sa.DateTime()))
    op.add_column("shift_assignment", sa.Column("change_reason", sa.Text()))
    op.add_column("leave_request", sa.Column("review_reason", sa.Text()))
    op.add_column("leave_request", sa.Column("reviewed_at", sa.DateTime()))
    op.add_column("leave_request", sa.Column("cancelled_at", sa.DateTime()))
    op.create_table("overtime_request",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id"), nullable=False, index=True),
        sa.Column("attendance_id", sa.Integer(), sa.ForeignKey("attendance.id"), nullable=False, unique=True),
        sa.Column("requested_minutes", sa.Integer(), nullable=False),
        sa.Column("approved_minutes", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False), sa.Column("status", sa.String(24), nullable=False),
        sa.Column("review_reason", sa.Text()), sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("user.id")),
        sa.Column("reviewed_at", sa.DateTime()), sa.Column("created_at", sa.DateTime(), nullable=False))
    op.create_table("correction_request",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id"), nullable=False, index=True),
        sa.Column("shift_date", sa.Date(), nullable=False), sa.Column("category", sa.String(40), nullable=False),
        sa.Column("time_in", sa.DateTime(), nullable=False), sa.Column("time_out", sa.DateTime()),
        sa.Column("reason", sa.Text(), nullable=False), sa.Column("status", sa.String(24), nullable=False),
        sa.Column("review_reason", sa.Text()), sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("user.id")),
        sa.Column("reviewed_at", sa.DateTime()), sa.Column("original", sa.JSON()),
        sa.Column("created_at", sa.DateTime(), nullable=False))
    op.create_table("payroll_rate_version",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("effective_from", sa.Date(), nullable=False, unique=True),
        sa.Column("rates", sa.JSON(), nullable=False), sa.Column("policy", sa.JSON(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("user.id")),
        sa.Column("created_at", sa.DateTime(), nullable=False))


def downgrade():
    op.drop_table("payroll_rate_version")
    op.drop_table("correction_request")
    op.drop_table("overtime_request")
    for column in ["cancelled_at", "reviewed_at", "review_reason"]:
        op.drop_column("leave_request", column)
    op.drop_column("shift_assignment", "change_reason")
    op.drop_column("shift_assignment", "cancelled_at")
