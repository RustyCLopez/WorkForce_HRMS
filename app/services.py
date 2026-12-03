import hashlib
import math
import secrets
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps

from flask import abort, current_app, g, has_request_context, request
from flask_login import current_user, login_required
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from . import db
from .models import Attendance, AuditLog, DefaultShiftHistory, Employee, LeaveRequest, Notification, Payroll, QRToken, ScanLog, Setting, ShiftAssignment, User, utcnow

PH = timezone(timedelta(hours=8))
DEFAULT_RATES = {
    "version": "SSS 2025 / PhilHealth 2025 / Pag-IBIG 2024 / BIR 2023",
    "sss_rate": 0.05, "sss_min": 5000, "sss_max": 35000,
    "philhealth_rate": 0.025, "philhealth_min": 10000, "philhealth_max": 100000,
    "pagibig_rate": 0.02, "pagibig_low_rate": 0.01, "pagibig_max": 10000,
    "monthly_tax": [[0, 0, 0], [20833, 0, 0.15], [33333, 1875, 0.20], [66667, 8541.80, 0.25], [166667, 33541.80, 0.30], [666667, 183541.80, 0.35]],
    "semi_monthly_tax": [[0, 0, 0], [10417, 0, 0.15], [16667, 937.50, 0.20], [33333, 4270.70, 0.25], [83333, 16770.70, 0.30], [333333, 91770.70, 0.35]],
}


def local_now():
    return datetime.now(PH).replace(tzinfo=None)


def local_date():
    return local_now().date()


def local_time(value, fmt="%I:%M %p"):
    if not value:
        return "—"
    return value.replace(tzinfo=timezone.utc).astimezone(PH).strftime(fmt)


def to_utc(value):
    return value.replace(tzinfo=PH).astimezone(timezone.utc).replace(tzinfo=None)


def hr_required(fn):
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        if not current_user.is_hr:
            abort(403, "This action is restricted to HR administrators.")
        return fn(*args, **kwargs)
    return wrapped


def super_required(fn):
    @wraps(fn)
    @hr_required
    def wrapped(*args, **kwargs):
        if current_user.role != "super_admin":
            abort(403, "Only a Super Admin can change system settings and user permissions.")
        return fn(*args, **kwargs)
    return wrapped


def accessible_employee(employee_id):
    employee = db.get_or_404(Employee, employee_id)
    if not current_user.is_hr and employee.user_id != current_user.id:
        abort(403, "You can only access your own employee record.")
    return employee


def audit(action, entity, before=None, after=None, reason=None):
    db.session.add(AuditLog(actor_id=current_user.id if current_user.is_authenticated else None,
                            action=action, entity=entity, before=before, after=after, reason=reason))


def notify(title, message, employee=None, hr=False):
    users = db.session.scalars(select(User).where(User.active.is_(True))).all()
    for user in users:
        if (hr and user.is_hr) or (employee and employee.user_id == user.id):
            db.session.add(Notification(user_id=user.id, title=title, message=message))


def read_date(value, label="date"):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        abort(400, f"Enter a valid {label}.")


def money(value, label="amount", minimum=0, maximum=10000000):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        abort(400, f"Enter a valid {label}.")
    if not number.is_finite() or number < minimum or number > maximum:
        abort(400, f"{label.capitalize()} must be between {minimum:,} and {maximum:,}.")
    return number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def shift_ranges(employees, start, end):
    """Batch dated overrides and default history for any request or DTR range."""
    employees = list(employees)
    if not employees:
        return {}
    employee_ids = [employee.id for employee in employees]
    assignments = db.session.scalars(select(ShiftAssignment).options(joinedload(ShiftAssignment.shift)).where(
        ShiftAssignment.employee_id.in_(employee_ids),
        ShiftAssignment.cancelled_at.is_(None), ShiftAssignment.starts_on <= end,
        ShiftAssignment.ends_on >= start).order_by(ShiftAssignment.starts_on.desc())).all()
    histories = db.session.scalars(select(DefaultShiftHistory).options(joinedload(DefaultShiftHistory.shift)).where(
        DefaultShiftHistory.employee_id.in_(employee_ids), DefaultShiftHistory.effective_from <= end
        ).order_by(DefaultShiftHistory.effective_from.desc())).all()
    by_employee, defaults, result = {}, {}, {}
    for assignment in assignments:
        by_employee.setdefault(assignment.employee_id, []).append(assignment)
    for history in histories:
        defaults.setdefault(history.employee_id, []).append(history)
    for employee in employees:
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            assigned = next((row for row in by_employee.get(employee.id, []) if row.starts_on <= day <= row.ends_on), None)
            default = next((row for row in defaults.get(employee.id, []) if row.effective_from <= day), None)
            result[employee.id, day] = assigned.shift if assigned else default.shift if default else employee.shift
    return result


def prime_shift_cache(employees, start, end):
    """Cache only within read requests, never across attendance/schedule writes."""
    if has_request_context() and request.method in {"GET", "HEAD"}:
        g.setdefault("workforce_shifts", {}).update(shift_ranges(employees, start, end))


def shift_for(employee, day):
    if has_request_context() and request.method in {"GET", "HEAD"}:
        cache = g.get("workforce_shifts", {})
        if (employee.id, day) in cache:
            return cache[employee.id, day]
    assignment = db.session.scalar(select(ShiftAssignment).options(joinedload(ShiftAssignment.shift)).where(
        ShiftAssignment.employee_id == employee.id, ShiftAssignment.cancelled_at.is_(None), ShiftAssignment.starts_on <= day,
        ShiftAssignment.ends_on >= day).order_by(ShiftAssignment.starts_on.desc()))
    if assignment:
        return assignment.shift
    history = db.session.scalar(select(DefaultShiftHistory).options(joinedload(DefaultShiftHistory.shift)).where(
        DefaultShiftHistory.employee_id == employee.id, DefaultShiftHistory.effective_from <= day
        ).order_by(DefaultShiftHistory.effective_from.desc()).limit(1))
    return history.shift if history else employee.shift


def shift_window(shift, day):
    start = datetime.combine(day, shift.start)
    end = datetime.combine(day, shift.end)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def attendance_day(employee, at=None):
    at = at or local_now()
    previous = at.date() - timedelta(days=1)
    prev_shift = shift_for(employee, previous)
    if prev_shift and prev_shift.end <= prev_shift.start:
        start, end = shift_window(prev_shift, previous)
        today_shift = shift_for(employee, at.date())
        if today_shift and str(at.weekday()) in today_shift.weekdays.split(","):
            today_start, _ = shift_window(today_shift, at.date())
            if at >= end and at >= today_start - timedelta(hours=2):
                return at.date(), today_shift
        if start <= at < start + timedelta(hours=24):
            return previous, prev_shift
    return at.date(), shift_for(employee, at.date())


def refresh_attendance(record):
    start, end = shift_window(record.shift, record.shift_date)
    record.presence_status = "Present" if record.time_in else "Not recorded"
    record.punctuality_status = "On time" if record.time_in else "Not recorded"
    record.late_seconds = 0
    record.late_minutes = Decimal(0)
    record.worked_minutes = record.undertime_minutes = record.overtime_minutes = 0
    if record.time_in:
        # MySQL DATETIME stores whole seconds. Calculate from the saved precision.
        record.time_in = record.time_in.replace(microsecond=0)
        local_in = record.time_in + timedelta(hours=8)
        if local_in > start + timedelta(minutes=record.shift.grace_minutes):
            record.punctuality_status = "Late"
            record.late_seconds = int((local_in - start).total_seconds())
            record.late_minutes = (Decimal(record.late_seconds) / 60).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if record.source != "HR Adjusted":
            record.status = "Late" if record.punctuality_status == "Late" else "Present"
    if record.time_in and record.time_out:
        record.time_out = record.time_out.replace(microsecond=0)
        local_out = record.time_out + timedelta(hours=8)
        record.worked_minutes = max(0, int((record.time_out - record.time_in).total_seconds() // 60) - record.shift.break_minutes)
        record.undertime_minutes = max(0, int((end - local_out).total_seconds() // 60))
        record.overtime_minutes = min(record.worked_minutes,
            max(0, int((local_out - max(end, local_in)).total_seconds() // 60)))


def issue_qr(employee):
    db.session.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    if employee.status != "Active":
        abort(400, "QR issuance is disabled for inactive employees.")
    db.session.query(QRToken).filter_by(employee_id=employee.id, revoked=False).update({"revoked": True})
    token = URLSafeTimedSerializer(current_app.secret_key, salt="workforce-attendance").dumps(
        {"employee_id": employee.id, "nonce": secrets.token_urlsafe(24)})
    expiry = utcnow() + timedelta(seconds=current_app.config["QR_EXPIRY_SECONDS"])
    db.session.add(QRToken(employee_id=employee.id, digest=hashlib.sha256(token.encode()).hexdigest(), expires_at=expiry))
    audit("QR issued", f"Employee {employee.number}")
    db.session.commit()
    return token, expiry


def inspect_qr(token, lock=False):
    try:
        payload = URLSafeTimedSerializer(current_app.secret_key, salt="workforce-attendance").loads(token)
    except BadSignature:
        return None, None, "Invalid", "This QR code is invalid."
    if not isinstance(payload, dict) or not isinstance(payload.get("employee_id"), int):
        return None, None, "Invalid", "This QR code is invalid."
    query = select(QRToken).where(QRToken.digest == hashlib.sha256(token.encode()).hexdigest())
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    qr = db.session.scalar(query)
    employee = db.session.get(Employee, payload["employee_id"])
    if not qr or not employee or qr.employee_id != employee.id or employee.status != "Active":
        return employee, qr, "Invalid", "This employee QR is not valid."
    if qr.revoked:
        return employee, qr, "Invalid", "A newer QR code has been issued."
    if qr.expires_at < utcnow():
        return employee, qr, "Expired", "This QR code expired. Generate a fresh code."
    if qr.consumed_at:
        return employee, qr, "Duplicate", "This QR has already been scanned. Refresh the employee QR for the next action."
    return employee, qr, None, None


def attendance_position(employee, lock=False):
    """Resolve the same shift and attendance rules for scanners and phone cards."""
    def find(query):
        return db.session.scalar(query.with_for_update() if lock else query)

    record = find(select(Attendance).where(Attendance.employee_id == employee.id,
        Attendance.time_in.is_not(None), Attendance.time_out.is_(None)).order_by(Attendance.shift_date.desc()))
    day, shift = attendance_day(employee)
    if record:
        day, shift = record.shift_date, record.shift
        if (utcnow() - record.time_in) > timedelta(hours=24):
            return record, day, shift, "Rejected", "An earlier shift is still open. Ask HR to correct the attendance record."
    else:
        record = find(select(Attendance).where(Attendance.employee_id == employee.id, Attendance.shift_date == day))
    approved_leave = db.session.scalar(select(LeaveRequest).where(LeaveRequest.employee_id == employee.id,
        LeaveRequest.status == "Approved", LeaveRequest.starts_on <= day, LeaveRequest.ends_on >= day))
    finalized = db.session.scalar(select(Payroll).where(Payroll.employee_id == employee.id,
        Payroll.status == "Finalized", Payroll.starts_on <= day, Payroll.ends_on >= day))
    outcome, detail = None, None
    if finalized:
        outcome, detail = "Rejected", "This payroll period is finalized. HR must arrange controlled reprocessing before attendance can change."
    elif not shift or str(day.weekday()) not in shift.weekdays.split(","):
        outcome, detail = "Rejected", "No assigned working shift today. Ask HR to check your schedule."
    elif approved_leave and not record:
        outcome, detail = "Rejected", "You are on approved leave for this shift. Ask HR to review your leave first."
    elif record and record.time_out:
        outcome, detail = "Duplicate", "Attendance Already Completed for this shift."
    elif record and (utcnow() - record.time_in).total_seconds() < current_app.config["SCAN_COOLDOWN_SECONDS"]:
        outcome, detail = "Cooldown", "Please wait before scanning again. Your Time In is already recorded."
    elif not record:
        start, end = shift_window(shift, day)
        opens = start - timedelta(hours=2)
        if local_now() < opens:
            outcome, detail = "Rejected", f"Time In opens on {opens:%d %b %Y at %I:%M %p} PHT for your assigned shift ({shift.name})."
    return record, day, shift, outcome, detail


def phone_attendance_state(employee, qr_ready=True, message=None):
    record, day, shift, outcome, detail = attendance_position(employee)
    cooldown = 0
    if record and record.time_in and not record.time_out:
        cooldown = max(0, math.ceil((record.time_in + timedelta(seconds=current_app.config["SCAN_COOLDOWN_SECONDS"]) - utcnow()).total_seconds()))
    completed = bool(record and record.time_out)
    window_label = "No working shift assigned"
    if shift:
        start, end = shift_window(shift, day)
        window_label = f"{start:%I:%M %p} - {end:%I:%M %p} PHT"
        if end.date() != day:
            window_label += f" (ends {end:%d %b %Y})"
    if completed:
        action_help = "Both attendance actions are complete for this shift."
    elif record:
        if cooldown:
            action_help = f"Time Out is available in {cooldown} seconds. " + ("Keep this card open until then." if qr_ready else "Then generate and scan a fresh QR for Time Out.")
        else:
            action_help = "Tap Time Out to finish your shift." if qr_ready and not outcome else "Generate and scan a fresh QR for Time Out."
    else:
        wait = current_app.config["SCAN_COOLDOWN_SECONDS"]
        action_help = "Record Time In first. For Time Out, " + (f"wait at least {wait} seconds and " if wait else "") + "scan a fresh QR."
    return {
        "shift_date": day.isoformat(), "date_label": day.strftime("%d %b %Y"),
        "shift_name": shift.name if shift else "No shift assigned",
        "shift_window_label": window_label, "action_help": action_help,
        "presence_status": record.presence_status if record else "Not recorded",
        "punctuality_status": record.punctuality_status if record else "Not recorded",
        "late_minutes": float(record.late_minutes or 0) if record else 0,
        "late_seconds": record.late_seconds if record else 0,
        "late_label": record.late_label if record else "0 min",
        "grace_minutes": shift.grace_minutes if shift else 0,
        "time_in": record.time_in.isoformat() + "Z" if record and record.time_in else None,
        "time_out": record.time_out.isoformat() + "Z" if record and record.time_out else None,
        "time_in_label": local_time(record.time_in, "%I:%M:%S %p") if record and record.time_in else "Not recorded",
        "time_out_label": local_time(record.time_out, "%I:%M:%S %p") if record and record.time_out else "Not recorded",
        "time_in_date": local_time(record.time_in, "%d %b %Y") if record and record.time_in else "",
        "time_out_date": local_time(record.time_out, "%d %b %Y") if record and record.time_out else "",
        "status": "Shift completed" if completed else "On duty" if record and record.time_in else "Time In unavailable" if outcome else "Awaiting Time In",
        "can_time_in": bool(qr_ready and not outcome and not record),
        "can_time_out": bool(qr_ready and not outcome and record and not completed),
        "qr_ready": qr_ready, "cooldown_seconds": cooldown,
        "message": message or detail or "Confirm your identity, then choose the available attendance action.",
        "server_time": utcnow().isoformat() + "Z",
    }


def record_scan(token, expected_action=None, source="QR Scan"):
    employee, qr, outcome, detail = inspect_qr(token)
    record = None
    if not outcome:
        # Always lock employee before QR rows, matching the issuance lock order.
        employee = db.session.scalar(select(Employee).where(Employee.id == employee.id).with_for_update().execution_options(populate_existing=True))
        employee, qr, outcome, detail = inspect_qr(token, lock=True)
    if not outcome:
        record, day, shift, outcome, detail = attendance_position(employee, lock=True)
        if not outcome:
            action = "Time Out" if record else "Time In"
            if expected_action and expected_action != action:
                outcome, detail = "Conflict", f"{expected_action} is not available. Refresh the card and use {action}."
            else:
                if not record:
                    record = Attendance(employee_id=employee.id, shift_id=shift.id, shift_date=day, time_in=utcnow(), source=source)
                    record.shift = shift
                    db.session.add(record)
                    outcome, detail = "Time In", f"{employee.name} successfully clocked in."
                else:
                    record.time_out = utcnow()
                    outcome, detail = "Time Out", f"{employee.name} successfully clocked out."
                refresh_attendance(record)
                if outcome == "Time In" and record.punctuality_status == "Late":
                    detail = f"{employee.name} clocked in. Present and Late: {record.late_label}."
                qr.consumed_at = utcnow()
                notify(outcome + " recorded", detail, employee=employee, hr=True)
    db.session.add(ScanLog(employee_id=employee.id if employee else None, actor_id=current_user.id if current_user.is_authenticated else None,
                           outcome=outcome, detail=detail, device=request.user_agent.string[:180]))
    db.session.commit()
    return {"outcome": outcome, "message": detail, "success": outcome in {"Time In", "Time Out"},
            **({"presence_status": record.presence_status, "punctuality_status": record.punctuality_status,
                "late_minutes": float(record.late_minutes), "late_seconds": record.late_seconds} if record else {})}


def payroll_rates(day=None):
    from .workflow_services import rate_configuration
    return rate_configuration(day or local_date())["rates"]


def compute_payroll(employee, data):
    from .workflow_services import payroll_review, rate_configuration
    from .payroll_periods import allocation, payroll_period
    frequency = data.get("frequency", "monthly")
    if frequency not in {"monthly", "semi-monthly"}:
        abort(400, "Select monthly or semi-monthly payroll.")
    basic_monthly = money(data.get("salary", employee.salary), "monthly salary", minimum=1)
    earnings = money(data.get("earnings", 0), "other taxable earnings")
    non_taxable = money(data.get("non_taxable", 0), "eligible non-taxable earnings", maximum=90000)
    other_deductions = money(data.get("deductions", 0), "other deductions")
    overtime_hours = money(data.get("overtime_hours", 0), "approved overtime hours", maximum=200)
    attendance_deduction = Decimal(0)
    start = read_date(data.get("starts_on"), "period start")
    end = read_date(data.get("ends_on"), "period end")
    from .models import PayrollRateVersion
    versions = db.session.scalars(select(PayrollRateVersion.effective_from).order_by(PayrollRateVersion.effective_from)).all()
    paid_start, pay_basis = payroll_period(employee, start, end, frequency, versions)
    base = allocation(basic_monthly, paid_start, end)
    records = db.session.scalars(select(Attendance).where(Attendance.employee_id == employee.id,
        Attendance.shift_date.between(start, end), Attendance.time_out.is_not(None))).all()
    review = payroll_review(employee, start, end)
    if pay_basis["finalization_issue"]:
        review["issues"].append(pay_basis["finalization_issue"])
    if end > local_date():
        review["issues"].append("A future payroll cutoff cannot be finalized.")
    configuration = rate_configuration(paid_start)
    policy = configuration["policy"]
    available_ot = Decimal(review["totals"]["approved_ot"]) / 60
    if data.get("use_all_approved_ot") is True:
        overtime_hours = available_ot
    if data.get("use_all_approved_ot") is not True and overtime_hours * 60 > Decimal(review["totals"]["approved_ot"]):
        abort(400, f"Only {available_ot:.2f} HR-approved overtime hours are available for this period.")
    hourly = basic_monthly / Decimal(str(policy["workdays_per_month"])) / Decimal(str(policy["hours_per_day"]))
    use_attendance = data.get("use_attendance", False)
    if not isinstance(use_attendance, bool):
        abort(400, "Choose whether to apply the authorized attendance deductions.")
    lateness_deduction = undertime_deduction = Decimal(0)
    deduction_details = []
    requested = use_attendance and (policy["deduct_lateness"] or policy["deduct_undertime"])
    basis_valid = isinstance(policy["attendance_deduction_basis"], str) and len(policy["attendance_deduction_basis"].strip()) >= 10
    mode_valid = isinstance(policy["late_deduction_mode"], str) and policy["late_deduction_mode"] in {"scheduled_start", "after_grace"}
    if requested and (not basis_valid or not mode_valid):
        review["issues"].append("Record a reviewed attendance deduction policy and valid grace treatment in an effective payroll configuration before applying lateness/undertime deductions.")
    for record in records:
        seconds = record.late_seconds or 0
        if policy["late_deduction_mode"] == "after_grace":
            seconds = max(0, seconds - record.shift.grace_minutes * 60)
        late = seconds if requested and basis_valid and mode_valid and policy["deduct_lateness"] else 0
        undertime = record.undertime_minutes * 60 if requested and basis_valid and mode_valid and policy["deduct_undertime"] else 0
        shift_start, shift_end = shift_window(record.shift, record.shift_date)
        paid_seconds = max(0, int((shift_end-shift_start).total_seconds()) - record.shift.break_minutes*60)
        needs_review = late + undertime > paid_seconds
        if needs_review:
            review["issues"].append(f"Attendance deductions for {record.shift_date} exceed scheduled paid time. HR must correct or review this attendance before finalization; no lateness/undertime amount is applied to this entry.")
            late = undertime = 0
        deduction_details.append({"attendance_id":record.id, "shift_date":str(record.shift_date),
            "recorded_late_seconds":record.late_seconds or 0, "deductible_late_seconds":late,
            "deductible_undertime_seconds":undertime, "grace_minutes":record.shift.grace_minutes,
            "scheduled_paid_seconds":paid_seconds, "needs_review":needs_review})
    deductible_late_seconds = sum(row["deductible_late_seconds"] for row in deduction_details)
    deductible_undertime_seconds = sum(row["deductible_undertime_seconds"] for row in deduction_details)
    lateness_deduction = (Decimal(deductible_late_seconds) / 3600 * hourly).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    undertime_deduction = (Decimal(deductible_undertime_seconds) / 3600 * hourly).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    attendance_deduction = lateness_deduction + undertime_deduction
    absent_days = review["totals"]["absent"] if policy["deduct_absences"] else 0
    unpaid_days = review["totals"]["unpaid"] if policy["deduct_unpaid_leave"] else 0
    day_rate = basic_monthly / Decimal(str(policy["workdays_per_month"]))
    absence_deduction = (day_rate * absent_days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    unpaid_deduction = (day_rate * unpaid_days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    attendance_deduction += absence_deduction + unpaid_deduction
    overtime = (overtime_hours * hourly * Decimal(str(policy["ordinary_ot_multiplier"]))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    gross = base + earnings + non_taxable + overtime
    # Normalize earnings to a monthly basis, then allocate each contribution once
    # across the same paid days. A short cutoff cannot receive full contributions.
    share = base / basic_monthly
    if share <= 0:
        abort(400, "The paid period must contain a positive prorated salary.")
    contribution_base = max(Decimal(0), (gross - non_taxable - attendance_deduction) / share)
    rates = configuration["rates"]
    dec = lambda key: Decimal(str(rates[key]))
    msc = min(dec("sss_max"), max(dec("sss_min"), ((contribution_base + 250) // 500) * 500))
    sss = allocation(money(msc * dec("sss_rate")), paid_start, end)
    philhealth = allocation(money(min(dec("philhealth_max"), max(dec("philhealth_min"), basic_monthly)) * dec("philhealth_rate")), paid_start, end)
    pg_rate = dec("pagibig_low_rate") if contribution_base <= 1500 else dec("pagibig_rate")
    pagibig = allocation(money(min(dec("pagibig_max"), contribution_base) * pg_rate), paid_start, end)
    taxable = max(Decimal(0), gross - non_taxable - sss - philhealth - pagibig - attendance_deduction)
    brackets = rates["semi_monthly_tax" if frequency == "semi-monthly" else "monthly_tax"]
    tax = Decimal(0)
    for threshold, fixed, rate in reversed(brackets):
        if taxable >= Decimal(str(threshold)):
            tax = money(Decimal(str(fixed)) + (taxable - Decimal(str(threshold))) * Decimal(str(rate)))
            break
    deductions = sss + philhealth + pagibig + tax + other_deductions + attendance_deduction
    if deductions > gross:
        abort(400, "Deductions cannot exceed gross earnings.")
    result = {"base_pay": base, "earnings": earnings, "non_taxable": non_taxable,
        "overtime": overtime, "gross": gross, "sss": sss, "philhealth": philhealth,
        "pagibig": pagibig, "taxable": taxable, "tax": tax, "other_deductions": other_deductions,
        "attendance_deduction": attendance_deduction, "total_deductions": deductions,
        "net": gross - deductions, "monthly_salary": basic_monthly, "overtime_hours": overtime_hours,
        "lateness_deduction": lateness_deduction, "undertime_deduction": undertime_deduction,
        "absence_deduction": absence_deduction, "unpaid_leave_deduction": unpaid_deduction}
    return {**{key: float(value) for key, value in result.items()}, "rate_version": rates["version"],
            "attendance_records": len(records), "frequency": frequency,
            "starts_on": start.isoformat(), "ends_on": end.isoformat(),
            "rounding": "BIR published periodic bracket thresholds; half-up to centavos",
            "configuration": configuration, "use_attendance": bool(data.get("use_attendance")),
            "pay_basis": pay_basis,
            "deductible_late_seconds": deductible_late_seconds,
            "deductible_undertime_seconds": deductible_undertime_seconds,
            "attendance_deduction_details": deduction_details,
            "use_all_approved_ot": data.get("use_all_approved_ot") is True,
            "employee_snapshot": {"name": employee.name, "number": employee.number,
                "position": employee.position, "department": employee.department},
            "attendance_summary": review["totals"], "review_issues": review["issues"],
            "approved_overtime_available": float(available_ot),
            "dtr_snapshot": [{**row, "date": str(row["date"]),
                "time_in": row["time_in"].isoformat() if row["time_in"] else None,
                "time_out": row["time_out"].isoformat() if row["time_out"] else None} for row in review["rows"]]}
