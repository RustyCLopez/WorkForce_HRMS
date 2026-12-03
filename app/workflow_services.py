"""Shared DTR, approval, and payroll review rules."""
from copy import deepcopy
from datetime import date, datetime, timedelta

from flask import abort
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from . import db
from .models import (Attendance, CorrectionRequest, DefaultShiftHistory, LeaveRequest, OvertimeRequest,
                     Payroll, PayrollRateVersion, Setting)
from .services import local_date, local_now, shift_ranges, shift_window

DEFAULT_POLICY = {"workdays_per_month": 22, "hours_per_day": 8,
                  "ordinary_ot_multiplier": 1.25,
                  "deduct_lateness": False, "deduct_undertime": False,
                  "late_deduction_mode": "scheduled_start", "attendance_deduction_basis": "",
                  "deduct_absences": False, "deduct_unpaid_leave": False}
CATEGORIES = ("Business meeting", "Client visit", "Company errand", "Fieldwork",
              "Missed scan", "Other authorized work")


def change_default_shift(employee, shift, effective, reason, actor_id):
    """Append a future default; dated assignments retain priority over defaults."""
    if effective <= local_date():
        abort(400, "A default-shift change must take effect after today to preserve historical DTR and leave counts.")
    latest = db.session.scalar(select(DefaultShiftHistory).where(DefaultShiftHistory.employee_id == employee.id
        ).order_by(DefaultShiftHistory.effective_from.desc()).limit(1))
    if latest and effective <= latest.effective_from:
        abort(409, "Choose an effective date after the last scheduled default-shift change.")
    assert_unlocked(employee.id, effective, date(9999,12,31))
    if db.session.scalar(select(Attendance.id).where(Attendance.employee_id == employee.id,
            Attendance.shift_date >= effective).limit(1)):
        abort(409, "The new default overlaps recorded attendance. Choose a later effective date.")
    if db.session.scalar(select(LeaveRequest.id).where(LeaveRequest.employee_id == employee.id,
            LeaveRequest.status.in_(["Pending", "Approved"]), LeaveRequest.ends_on >= effective).limit(1)):
        abort(409, "Resolve future leave before changing the default shift that determines its working-day count.")
    if not latest:
        db.session.add(DefaultShiftHistory(employee_id=employee.id, shift_id=employee.shift_id,
            effective_from=date(1000,1,1), reason="Preserved original default shift", created_by=actor_id))
    db.session.add(DefaultShiftHistory(employee_id=employee.id, shift_id=shift.id,
        effective_from=effective, reason=reason, created_by=actor_id))
    before = employee.shift_id
    employee.shift = shift
    from .services import audit
    audit("Default shift changed", employee.number,
        before={"shift_id":before}, after={"shift_id":shift.id,"effective_from":str(effective)}, reason=reason)


def assert_unlocked(employee_id, start, end):
    if db.session.scalar(select(Payroll.id).where(Payroll.employee_id == employee_id,
            Payroll.status == "Finalized", Payroll.starts_on <= end, Payroll.ends_on >= start)):
        abort(409, "This period has finalized payroll. A Super Admin must reopen it with a reason before records can change.")


def rate_configuration(day):
    from .services import DEFAULT_RATES
    version = db.session.scalar(select(PayrollRateVersion).where(
        PayrollRateVersion.effective_from <= day).order_by(PayrollRateVersion.effective_from.desc()))
    if version:
        return {"id": version.id, "effective_from": str(version.effective_from),
                "rates": deepcopy(version.rates), "policy": {**deepcopy(DEFAULT_POLICY), **deepcopy(version.policy)}}
    legacy = db.session.get(Setting, "payroll_rates")
    return {"id": None, "effective_from": None,
            "rates": deepcopy(legacy.value if legacy else DEFAULT_RATES),
            "policy": deepcopy(DEFAULT_POLICY)}


def leave_ledger(employee, year):
    return leave_ledgers([employee], year)[0]


def leave_ledgers(employees, year):
    employees = list(employees)
    if not employees:
        return []
    leaves = db.session.scalars(select(LeaveRequest).where(LeaveRequest.employee_id.in_([employee.id for employee in employees]),
        LeaveRequest.starts_on >= date(year, 1, 1), LeaveRequest.starts_on <= date(year, 12, 31))).all()
    by_employee = {}
    for row in leaves:
        by_employee.setdefault(row.employee_id, []).append(row)
    return [_leave_ledger(employee, year, by_employee.get(employee.id, [])) for employee in employees]


def _leave_ledger(employee, year, leaves):
    paid = [row for row in leaves if row.kind != "Unpaid"]
    used = sum(row.days for row in paid if row.status == "Approved")
    reserved = sum(row.days for row in paid if row.status == "Pending")
    return {"employee": employee, "year": year, "allowance": employee.leave_allowance,
            "used": used, "reserved": reserved, "available": max(0, employee.leave_allowance - used - reserved),
            "unpaid": sum(row.days for row in leaves if row.kind == "Unpaid" and row.status == "Approved")}


def dtr(employee, start, end):
    """Include every calendar day, keeping overnight rows on their shift date."""
    records = {row.shift_date: row for row in db.session.scalars(select(Attendance).options(joinedload(Attendance.shift)).where(
        Attendance.employee_id == employee.id, Attendance.shift_date.between(start, end))).all()}
    shifts = shift_ranges([employee], start, end)
    leaves = db.session.scalars(select(LeaveRequest).where(LeaveRequest.employee_id == employee.id,
        LeaveRequest.status == "Approved", LeaveRequest.starts_on <= end, LeaveRequest.ends_on >= start)).all()
    overtime = {row.attendance_id: row for row in db.session.scalars(select(OvertimeRequest).where(
        OvertimeRequest.employee_id == employee.id)).all()}
    rows, totals = [], dict(worked=0, late=0, late_seconds=0, undertime=0, potential_ot=0, approved_ot=0,
                           absent=0, unpaid=0, paid_leave=0, missing_out=0, unscheduled=0, future=0, unreviewed_ot=0)
    now = local_now()
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        record = records.get(day)
        shift = record.shift if record else shifts[employee.id, day]
        working = bool(shift and str(day.weekday()) in shift.weekdays.split(","))
        leave = next((row for row in leaves if row.starts_on <= day <= row.ends_on), None)
        row = {"date": day, "shift": shift.name if shift else "No shift", "hours": "",
               "time_in": record.time_in if record else None, "time_out": record.time_out if record else None,
               "worked": 0, "late": 0, "undertime": 0, "potential_ot": 0, "approved_ot": 0,
               "attendance_id": record.id if record else None}
        row.update(presence_status=record.presence_status if record else "Not recorded",
                   punctuality_status=record.punctuality_status if record else "Not recorded",
                   late_seconds=record.late_seconds if record else 0,
                   late_label=record.late_label if record else "0 min")
        if shift:
            shift_start, shift_end = shift_window(shift, day)
            row["hours"] = shift_start.strftime("%H:%M") + " - " + shift_end.strftime("%H:%M") + (" (+1 day)" if shift_end.date() > day else "")
        if record:
            row.update(status=record.status if record.time_out else "Missing Time Out",
                       worked=record.worked_minutes, late=float(record.late_minutes),
                       undertime=record.undertime_minutes, potential_ot=record.overtime_minutes)
            if not record.time_out:
                totals["missing_out"] += 1
            ot = overtime.get(record.id)
            row["ot_status"] = ot.status if ot else "Not requested"
            if ot and ot.status == "Approved":
                row["approved_ot"] = min(ot.approved_minutes, record.overtime_minutes)
            if record.overtime_minutes and not ot:
                totals["unreviewed_ot"] += 1
        elif day < employee.hired_on:
            row["status"] = "Before employment"
        elif not working:
            row["status"] = "Rest day" if shift else "No shift"
            if not shift:
                totals["unscheduled"] += 1
        elif leave:
            row["status"] = "Unpaid leave" if leave.kind == "Unpaid" else leave.kind + " leave"
            totals["unpaid" if leave.kind == "Unpaid" else "paid_leave"] += 1
        elif now < shift_end:
            row["status"] = "Scheduled"
            totals["future"] += 1
        else:
            row["status"] = "Absent"
            totals["absent"] += 1
        for key in ("worked", "late_seconds", "undertime", "potential_ot", "approved_ot"):
            totals[key] += row[key]
        rows.append(row)
    totals["late"] = round(totals["late_seconds"] / 60, 4)
    return {"employee": employee, "start": start, "end": end, "rows": rows, "totals": totals}


def payroll_review(employee, start, end):
    result = dtr(employee, start, end)
    totals = result["totals"]
    issues = []
    for key, label in [("missing_out", "attendance record(s) missing Time Out"),
                       ("unscheduled", "day(s) without an assigned shift"),
                       ("future", "scheduled shift(s) not yet completed"),
                       ("unreviewed_ot", "overtime record(s) awaiting a decision")]:
        if totals[key]:
            issues.append(f"{totals[key]} {label}")
    for model, conditions, label in [
        (OvertimeRequest, [OvertimeRequest.attendance_id.in_(select(Attendance.id).where(
            Attendance.shift_date.between(start, end)))], "pending overtime request(s)"),
        (CorrectionRequest, [CorrectionRequest.shift_date.between(start, end)], "pending attendance correction(s)"),
        (LeaveRequest, [LeaveRequest.starts_on <= end, LeaveRequest.ends_on >= start], "pending leave request(s)")]:
        count = len(db.session.scalars(select(model.id).where(model.employee_id == employee.id,
            model.status == "Pending", *conditions)).all())
        if count:
            issues.append(f"{count} {label}")
    if employee.hired_on > end:
        issues.append("The payroll period is before the employee's hire date")
    result["issues"] = issues
    return result


def attendance_snapshot(record, include_metrics=False):
    snapshot = {"time_in": record.time_in.isoformat() if record.time_in else None,
            "time_out": record.time_out.isoformat() if record.time_out else None,
            "shift_id": record.shift_id, "source": record.source, "status": record.status} if record else None
    if snapshot and include_metrics:
        snapshot.update(presence_status=record.presence_status, punctuality_status=record.punctuality_status,
                        late_minutes=float(record.late_minutes or 0), late_seconds=record.late_seconds or 0)
    return snapshot


def correction_times(employee, data):
    from .services import read_date, shift_for, to_utc
    day = read_date(data.get("date"), "attendance date")
    if data.get("category") not in CATEGORIES:
        abort(400, "Select a valid attendance adjustment category.")
    assert_unlocked(employee.id, day, day)
    existing = db.session.scalar(select(Attendance).where(Attendance.employee_id == employee.id, Attendance.shift_date == day))
    shift = existing.shift if existing else shift_for(employee, day)
    if not shift:
        abort(400, "Assign a shift to this employee first.")
    try:
        local_in = datetime.fromisoformat(data.get("time_in", ""))
        local_out = datetime.fromisoformat(data["time_out"]) if data.get("time_out") else None
        if local_in.tzinfo or (local_out and local_out.tzinfo):
            abort(400, "Enter attendance times as Philippine local times without a timezone suffix.")
    except (ValueError, TypeError):
        abort(400, "Enter a valid Time In and optional Time Out.")
    start, end = shift_window(shift, day)
    if not start - timedelta(hours=4) <= local_in < start + timedelta(hours=24):
        abort(400, "Time In must belong to the selected shift.")
    if local_out and (local_out <= local_in or local_out - local_in > timedelta(hours=24)):
        abort(400, "Time Out must be after Time In and within 24 hours.")
    if local_in > local_now() or (local_out and local_out > local_now()):
        abort(400, "Attendance corrections cannot record future times.")
    return day, shift, to_utc(local_in), to_utc(local_out) if local_out else None


def apply_attendance_override(data, review_reason=None):
    from .models import Employee, utcnow
    from .routes import integer, text_value
    from .services import audit, notify, refresh_attendance
    from sqlalchemy import or_
    employee = db.get_or_404(Employee, integer(data.get("employee_id"), "employee"))
    db.session.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    reason = text_value(data, "reason", 10, 1000)
    if review_reason:
        reason += " | HR review: " + review_reason
    day, shift, time_in, time_out = correction_times(employee, data)
    record = db.session.scalar(select(Attendance).where(Attendance.employee_id == employee.id,
        Attendance.shift_date == day).with_for_update())
    if db.session.scalar(select(Attendance.id).where(Attendance.employee_id == employee.id,
            Attendance.shift_date != day, Attendance.time_in < (time_out or time_in + timedelta(seconds=1)),
            or_(Attendance.time_out.is_(None), Attendance.time_out > time_in))):
        abort(409, "This correction overlaps another attendance entry.")
    before = attendance_snapshot(record, include_metrics=True)
    if not record:
        record = Attendance(employee_id=employee.id, shift_id=shift.id, shift_date=day)
        record.shift = shift
        db.session.add(record)
    record.time_in, record.time_out = time_in, time_out
    record.source = "HR Adjusted"
    record.status = "HR Adjusted" if data["category"] == "Missed scan" else "Official Business"
    refresh_attendance(record)
    if record.id:
        ot = db.session.scalar(select(OvertimeRequest).where(OvertimeRequest.attendance_id == record.id))
        if ot and ot.status == "Approved":
            ot.status, ot.approved_minutes = "Pending", 0
            ot.review_reason = "Attendance changed; HR must review overtime again."
            ot.reviewed_by, ot.reviewed_at = None, None
    audit("Attendance override", f"{employee.number} / {day}", before=before,
          after={**attendance_snapshot(record, include_metrics=True), "category": data["category"]}, reason=reason)
    notify("Attendance adjusted", f"HR updated your attendance for {day}: {data['category']}.", employee=employee, hr=True)
    return record
