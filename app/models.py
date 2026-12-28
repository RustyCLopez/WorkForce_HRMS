import secrets
from datetime import datetime, timezone

from flask_login import UserMixin
from . import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(160), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(24), nullable=False, default="employee")
    active = db.Column(db.Boolean, nullable=False, default=True)
    failed_logins = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime)
    photo = db.Column(db.Text)
    employee = db.relationship("Employee", back_populates="user", uselist=False)

    @property
    def avatar_photo(self):
        from .media import photo_url
        return self.employee.photo_url if self.employee else photo_url(self.photo, user=self)

    @property
    def is_active(self):
        return self.active

    @property
    def is_hr(self):
        return self.role in {"super_admin", "hr_admin"}


class Shift(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    start = db.Column(db.Time, nullable=False)
    end = db.Column(db.Time, nullable=False)
    break_minutes = db.Column(db.Integer, nullable=False, default=60)
    grace_minutes = db.Column(db.Integer, nullable=False, default=15)
    weekdays = db.Column(db.String(20), nullable=False, default="0,1,2,3,4")


class Employee(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(30), nullable=False, unique=True)
    name = db.Column(db.String(120), nullable=False)
    first_name = db.Column(db.String(80))
    middle_initial = db.Column(db.String(8))
    last_name = db.Column(db.String(80))
    name_extension = db.Column(db.String(12))
    email = db.Column(db.String(160), nullable=False, unique=True)
    contact_number = db.Column(db.String(30))
    department = db.Column(db.String(80), nullable=False)
    position = db.Column(db.String(100), nullable=False)
    employment_type = db.Column(db.String(32), nullable=False, default="Full-time")
    status = db.Column(db.String(24), nullable=False, default="Active")
    hired_on = db.Column(db.Date, nullable=False)
    salary = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    leave_allowance = db.Column(db.Integer, nullable=False, default=15)
    photo = db.Column(db.Text)
    public_id = db.Column(db.String(64), nullable=False, unique=True, default=lambda: secrets.token_urlsafe(24))
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True)
    shift_id = db.Column(db.Integer, db.ForeignKey("shift.id"))
    user = db.relationship("User", back_populates="employee")
    shift = db.relationship("Shift")

    @property
    def has_structured_name(self):
        return bool(self.first_name and self.last_name)

    @property
    def full_name(self):
        from .names import format_name
        return format_name(self.first_name, self.middle_initial, self.last_name, self.name_extension) if self.has_structured_name else self.name

    @property
    def photo_url(self):
        from .media import photo_url
        return photo_url(self.photo, employee=self)


class ShiftAssignment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False, index=True)
    shift_id = db.Column(db.Integer, db.ForeignKey("shift.id"), nullable=False)
    starts_on = db.Column(db.Date, nullable=False)
    ends_on = db.Column(db.Date, nullable=False)
    cancelled_at = db.Column(db.DateTime)
    change_reason = db.Column(db.Text)
    employee = db.relationship("Employee")
    shift = db.relationship("Shift")


class DefaultShiftHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False, index=True)
    shift_id = db.Column(db.Integer, db.ForeignKey("shift.id"))
    effective_from = db.Column(db.Date, nullable=False)
    reason = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    employee = db.relationship("Employee")
    shift = db.relationship("Shift")
    __table_args__ = (db.UniqueConstraint("employee_id", "effective_from", name="uq_default_shift_effective"),)


class Attendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False, index=True)
    shift_id = db.Column(db.Integer, db.ForeignKey("shift.id"), nullable=False)
    shift_date = db.Column(db.Date, nullable=False, index=True)
    time_in = db.Column(db.DateTime)
    time_out = db.Column(db.DateTime)
    status = db.Column(db.String(32), nullable=False, default="Present")
    presence_status = db.Column(db.String(24), nullable=False, default="Present", server_default="Present")
    punctuality_status = db.Column(db.String(16), nullable=False, default="On time", server_default="On time")
    source = db.Column(db.String(24), nullable=False, default="QR Scan")
    late_minutes = db.Column(db.Numeric(12, 4), nullable=False, default=0, server_default="0")
    late_seconds = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    undertime_minutes = db.Column(db.Integer, nullable=False, default=0)
    overtime_minutes = db.Column(db.Integer, nullable=False, default=0)
    worked_minutes = db.Column(db.Integer, nullable=False, default=0)
    employee = db.relationship("Employee")
    shift = db.relationship("Shift")
    __table_args__ = (db.UniqueConstraint("employee_id", "shift_date", name="uq_attendance_shift"),)

    @property
    def late_label(self):
        minutes, seconds = divmod(self.late_seconds or 0, 60)
        return f"{minutes} min {seconds} sec" if seconds else f"{minutes} min"


class QRToken(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False, index=True)
    digest = db.Column(db.String(64), nullable=False, unique=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    consumed_at = db.Column(db.DateTime)
    revoked = db.Column(db.Boolean, nullable=False, default=False)


class ScanLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    outcome = db.Column(db.String(40), nullable=False)
    detail = db.Column(db.String(255), nullable=False)
    device = db.Column(db.String(180))
    employee = db.relationship("Employee")

    @property
    def display_detail(self):
        # Preserve the original audit text; present successful scans using the
        # canonical employee identity after HR corrects an employee's name.
        if self.employee:
            for marker in (" successfully clocked in.", " successfully clocked out.", " clocked in. Present and Late: "):
                if marker in self.detail:
                    return self.employee.name + self.detail[self.detail.index(marker):]
        return self.detail


class LeaveRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False, index=True)
    kind = db.Column(db.String(30), nullable=False)
    starts_on = db.Column(db.Date, nullable=False)
    ends_on = db.Column(db.Date, nullable=False)
    days = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(24), nullable=False, default="Pending")
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    review_reason = db.Column(db.Text)
    reviewed_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    employee = db.relationship("Employee")


class Payroll(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False, index=True)
    starts_on = db.Column(db.Date, nullable=False)
    ends_on = db.Column(db.Date, nullable=False)
    frequency = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="Draft")
    figures = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    employee = db.relationship("Employee")
    __table_args__ = (db.UniqueConstraint("employee_id", "starts_on", "ends_on", name="uq_payroll_period"),)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(140), nullable=False)
    message = db.Column(db.String(255), nullable=False)
    read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    action = db.Column(db.String(80), nullable=False)
    entity = db.Column(db.String(255), nullable=False)
    before = db.Column(db.JSON)
    after = db.Column(db.JSON)
    reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    actor = db.relationship("User")


class Setting(db.Model):
    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.JSON, nullable=False)


class OvertimeRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False, index=True)
    attendance_id = db.Column(db.Integer, db.ForeignKey("attendance.id"), nullable=False, unique=True)
    requested_minutes = db.Column(db.Integer, nullable=False)
    approved_minutes = db.Column(db.Integer, nullable=False, default=0)
    reason = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(24), nullable=False, default="Pending")
    review_reason = db.Column(db.Text)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    employee = db.relationship("Employee")
    attendance = db.relationship("Attendance")


class CorrectionRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False, index=True)
    shift_date = db.Column(db.Date, nullable=False)
    category = db.Column(db.String(40), nullable=False)
    time_in = db.Column(db.DateTime, nullable=False)
    time_out = db.Column(db.DateTime)
    reason = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(24), nullable=False, default="Pending")
    review_reason = db.Column(db.Text)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewed_at = db.Column(db.DateTime)
    original = db.Column(db.JSON)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    employee = db.relationship("Employee")


class PayrollRateVersion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    effective_from = db.Column(db.Date, nullable=False, unique=True)
    rates = db.Column(db.JSON, nullable=False)
    policy = db.Column(db.JSON, nullable=False)
    reason = db.Column(db.Text, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
