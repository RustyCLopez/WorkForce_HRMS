"""Role-scoped requests, DTR exports, and editable future assignments."""
import csv
import io
from datetime import datetime, time, timedelta

from flask import Blueprint, abort, jsonify, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from . import db
from .models import (Attendance, AuditLog, CorrectionRequest, DefaultShiftHistory, Employee, LeaveRequest,
                     OvertimeRequest, PayrollRateVersion, ScanLog, Shift, ShiftAssignment, User, utcnow)
from .routes import employee_query, integer, owned_query, payload, text_value
from .services import (accessible_employee, audit, hr_required, local_date, local_time,
                       notify, read_date, to_utc)
from .workflow_services import (CATEGORIES, apply_attendance_override, assert_unlocked,
    attendance_snapshot, correction_times, dtr, leave_ledgers, rate_configuration)

workflows = Blueprint("workflows", __name__)


def paginate(query, per_page=25):
    number = integer(request.args.get("p", 1), "page", 1, 1000000)
    count = db.session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    pages = max(1, (count + per_page - 1) // per_page)
    number = min(number, pages)
    arguments = request.args.to_dict()
    def link(page):
        return url_for("web.page", page=request.args.get("page") if request.path == "/api/live-view" else request.view_args.get("page"),
                       **{**{k: v for k, v in arguments.items() if k != "page"}, "p": page})
    return {"items": db.session.scalars(query.offset((number - 1) * per_page).limit(per_page)).all(),
            "number": number, "pages": pages, "total": count,
            "previous": link(number - 1) if number > 1 else None,
            "next": link(number + 1) if number < pages else None}


def range_args(max_days=366):
    start = read_date(request.args.get("start", str(local_date().replace(day=1))))
    end = read_date(request.args.get("end", str(local_date())))
    if end < start or (end - start).days >= max_days:
        abort(400, f"Choose a date range of up to {max_days} days.")
    return start, end


def workflow_context(page, employees):
    context = {}
    if page == "dtr":
        start, end = range_args()
        employee_id = request.args.get("employee_id") or (employees[0].id if employees else None)
        employee = accessible_employee(integer(employee_id, "employee")) if employee_id else None
        context.update(dtr_start=start, dtr_end=end, selected_employee=employee,
                       dtr_data=dtr(employee, start, end) if employee else None)
    elif page == "requests":
        kind = request.args.get("kind", "overtime")
        if kind not in {"overtime", "corrections"}:
            abort(400, "Choose overtime or corrections.")
        model = OvertimeRequest if kind == "overtime" else CorrectionRequest
        query = owned_query(model).order_by(model.created_at.desc(), model.id.desc())
        status = request.args.get("status", "")
        if status:
            query = query.where(model.status == status)
        employee_id = request.args.get("employee_id", "")
        if employee_id:
            accessible_employee(integer(employee_id, "employee"))
            query = query.where(model.employee_id == int(employee_id))
        pagination = paginate(query)
        context.update(request_kind=kind, workflow_rows=pagination["items"], pagination=pagination,
                       selected_request_employee=employee_id, correction_categories=CATEGORIES)
    elif page == "leave":
        year = integer(request.args.get("year", local_date().year), "leave year", 2000, 2200)
        context.update(leave_year=year, ledgers=leave_ledgers(employees, year))
    elif page == "schedules":
        query = owned_query(ShiftAssignment).order_by(ShiftAssignment.starts_on.desc(), ShiftAssignment.id.desc())
        pagination = paginate(query)
        history = db.session.scalars(owned_query(DefaultShiftHistory).options(
            joinedload(DefaultShiftHistory.employee),joinedload(DefaultShiftHistory.shift)
            ).order_by(DefaultShiftHistory.effective_from.desc(),DefaultShiftHistory.id.desc()).limit(50)).all()
        context.update(assignments=pagination["items"], pagination=pagination, default_shift_history=history)
    elif page == "settings":
        configuration = rate_configuration(local_date())
        versions = db.session.scalars(select(PayrollRateVersion).order_by(PayrollRateVersion.effective_from.desc())).all()
        context.update(rate_versions=versions, next_configuration_date=max(local_date(), versions[0].effective_from + timedelta(days=1)) if versions else local_date(),
                       payroll_policy=configuration["policy"])
    elif page in {"audit", "scan-history"}:
        model = AuditLog if page == "audit" else ScanLog
        query = select(model).order_by(model.created_at.desc(), model.id.desc())
        term = request.args.get("q", "").strip()[:120]
        if term:
            pattern = "%" + term + "%"
            if page == "audit":
                query = query.outerjoin(User, model.actor_id == User.id).where(or_(model.action.ilike(pattern),
                    model.entity.ilike(pattern), model.reason.ilike(pattern), User.name.ilike(pattern)))
            else:
                query = query.outerjoin(Employee, model.employee_id == Employee.id).where(or_(
                    Employee.name.ilike(pattern), Employee.number.ilike(pattern), model.outcome.ilike(pattern),
                    model.detail.ilike(pattern), model.device.ilike(pattern)))
        for field, operator in [("start", "start"), ("end", "end")]:
            value = request.args.get(field)
            if value:
                day = read_date(value)
                boundary = to_utc(datetime.combine(day + timedelta(days=1) if operator == "end" else day, time.min))
                query = query.where(model.created_at < boundary if operator == "end" else model.created_at >= boundary)
        if request.args.get("start") and request.args.get("end") and request.args["start"] > request.args["end"]:
            abort(400, "End date must be on or after start date.")
        if page == "scan-history" and request.args.get("outcome"):
            query = query.where(ScanLog.outcome == request.args["outcome"])
        pagination = paginate(query)
        context.update(pagination=pagination, **{"logs" if page == "audit" else "scans": pagination["items"]})
    return context


@workflows.get("/dtr/<int:employee_id>.<format>")
@login_required
def export_dtr(employee_id, format):
    employee = accessible_employee(employee_id)
    start, end = range_args()
    result = dtr(employee, start, end)
    headers = ["Date", "Shift", "Status", "Presence", "Punctuality", "Time In (PHT)", "Time Out (PHT)", "Worked min", "Late min", "Late sec", "UT min", "OT min", "Approved OT min"]
    rows = [[str(row["date"]), row["shift"], row["status"], row["presence_status"], row["punctuality_status"], local_time(row["time_in"], "%d %b %H:%M:%S"),
             local_time(row["time_out"], "%d %b %H:%M:%S"), *[row[k] for k in ("worked", "late", "late_seconds", "undertime", "potential_ot", "approved_ot")]] for row in result["rows"]]
    totals = result["totals"]
    rows.append(["TOTAL", "", "", "", "", "", "", *[totals[k] for k in ("worked", "late", "late_seconds", "undertime", "potential_ot", "approved_ot")]])
    if format == "csv":
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["'" + str(cell) if str(cell).startswith(("=", "+", "-", "@", "\t", "\r")) else cell
                         for cell in [employee.number, employee.name, str(start), str(end)]])
        writer.writerow(headers)
        writer.writerows([["'" + str(cell) if str(cell).startswith(("=", "+", "-", "@", "\t", "\r")) else cell for cell in row] for row in rows])
        content, mimetype = io.BytesIO(output.getvalue().encode("utf-8-sig")), "text/csv"
    elif format == "pdf":
        from .reports import report_pdf
        content, mimetype = report_pdf(f"DTR - {employee.number} - {employee.name} - {start} to {end}", headers, rows), "application/pdf"
    else:
        abort(404)
    audit("DTR exported", employee.number, after={"start": str(start), "end": str(end), "format": format})
    db.session.commit()
    return send_file(content, mimetype=mimetype, as_attachment=True, download_name=f"WorkForce-DTR-{employee.number}-{start}.{format}")


@workflows.post("/api/overtime")
@login_required
def request_overtime():
    data = payload()
    if data.get("attendance_id"):
        attendance = db.get_or_404(Attendance, integer(data["attendance_id"], "attendance record"))
    else:
        employee = accessible_employee(integer(data.get("employee_id"), "employee"))
        day = read_date(data.get("date"), "shift date")
        attendance = db.session.scalar(select(Attendance).where(Attendance.employee_id == employee.id, Attendance.shift_date == day))
        if not attendance:
            abort(400, "No completed attendance was found for that employee and shift date.")
    employee = accessible_employee(attendance.employee_id)
    db.session.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    db.session.refresh(attendance, with_for_update=True)
    if employee.status != "Active":
        abort(409, "Only active employees can submit requests.")
    assert_unlocked(employee.id, attendance.shift_date, attendance.shift_date)
    minutes = integer(data.get("requested_minutes"), "requested overtime minutes", 1, 1440)
    if not attendance.time_out or minutes > attendance.overtime_minutes:
        abort(400, "Requested overtime must fit the completed attendance overtime minutes.")
    row = db.session.scalar(select(OvertimeRequest).where(OvertimeRequest.attendance_id == attendance.id)
        .with_for_update().execution_options(populate_existing=True))
    if row and row.status != "Cancelled":
        abort(409, "This attendance already has an overtime request. Pending requests can be cancelled and submitted again; reviewed decisions remain in history.")
    reason = text_value(data, "reason", 10, 1000)
    before = None
    if row:
        # One request per attendance is kept by the existing unique constraint.
        # Preserve the cancelled submission in audit before reusing that row.
        before = {"status": row.status, "requested_minutes": row.requested_minutes,
            "approved_minutes": row.approved_minutes, "reason": row.reason,
            "review_reason": row.review_reason, "reviewed_by": row.reviewed_by,
            "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
            "created_at": row.created_at.isoformat()}
        row.requested_minutes, row.reason, row.status = minutes, reason, "Pending"
        row.approved_minutes, row.review_reason, row.reviewed_by, row.reviewed_at = 0, None, None, None
        row.created_at = utcnow()
    else:
        row = OvertimeRequest(employee_id=employee.id, attendance_id=attendance.id,
                              requested_minutes=minutes, reason=reason)
        db.session.add(row)
    audit("Overtime resubmitted" if before else "Overtime requested", employee.number, before=before,
        after={"date": str(attendance.shift_date), "minutes": minutes, "status": "Pending"}, reason=row.reason)
    notify("Overtime needs review", f"{employee.name} requested {minutes} OT minutes for {attendance.shift_date}.", hr=True)
    db.session.commit()
    return jsonify(message="Overtime request submitted for HR approval.")


@workflows.post("/api/corrections")
@login_required
def request_correction():
    data = payload()
    employee = accessible_employee(integer(data.get("employee_id"), "employee"))
    db.session.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    if employee.status != "Active":
        abort(409, "Only active employees can submit requests.")
    day, shift, time_in, time_out = correction_times(employee, data)
    if db.session.scalar(select(CorrectionRequest.id).where(CorrectionRequest.employee_id == employee.id,
            CorrectionRequest.shift_date == day, CorrectionRequest.status == "Pending")):
        abort(409, "A correction for this shift is already awaiting review.")
    existing = db.session.scalar(select(Attendance).where(Attendance.employee_id == employee.id, Attendance.shift_date == day))
    row = CorrectionRequest(employee_id=employee.id, shift_date=day, category=data["category"], time_in=time_in,
                            time_out=time_out, reason=text_value(data, "reason", 10, 1000), original=attendance_snapshot(existing))
    db.session.add(row)
    audit("Attendance correction requested", employee.number, after={"date": str(day)}, reason=row.reason)
    notify("Attendance correction needs review", f"{employee.name} submitted a correction for {day}.", hr=True)
    db.session.commit()
    return jsonify(message="Correction submitted. Recorded attendance changes only after HR approval.")


@workflows.post("/api/requests/<kind>/<int:record_id>/decision")
@hr_required
def decide_request(kind, record_id):
    model = {"overtime": OvertimeRequest, "corrections": CorrectionRequest}.get(kind)
    if not model:
        abort(404)
    # Employee lock serializes this with payroll finalization, scans and corrections.
    reference = db.get_or_404(model, record_id)
    db.session.scalar(select(Employee).where(Employee.id == reference.employee_id).with_for_update())
    row = db.session.scalar(select(model).where(model.id == record_id).with_for_update().execution_options(populate_existing=True))
    data = payload()
    if row.status != "Pending" or data.get("decision") not in {"Approved", "Rejected"}:
        abort(409, "Only pending requests can be approved or rejected.")
    if row.employee.user_id == current_user.id:
        abort(403, "Another HR administrator must review your own request.")
    reason = text_value(data, "reason", 10, 1000)
    day = row.attendance.shift_date if kind == "overtime" else row.shift_date
    assert_unlocked(row.employee_id, day, day)
    if data["decision"] == "Approved":
        if row.employee.status != "Active":
            abort(409, "This employee is inactive. Reject the request or restore access first.")
        if kind == "overtime":
            minutes = integer(data.get("approved_minutes"), "approved minutes", 1, row.requested_minutes)
            if not row.attendance.time_out or minutes > row.attendance.overtime_minutes:
                abort(409, "Attendance changed. Approved OT must fit the current completed attendance.")
            row.approved_minutes = minutes
        else:
            attendance = db.session.scalar(select(Attendance).where(Attendance.employee_id == row.employee_id, Attendance.shift_date == day))
            if attendance_snapshot(attendance) != row.original:
                abort(409, "Attendance changed after this request was submitted. Reject it and ask for a fresh request.")
            apply_attendance_override({"employee_id": row.employee_id, "date": str(day), "category": row.category,
                "time_in": local_time(row.time_in, "%Y-%m-%dT%H:%M:%S"),
                "time_out": local_time(row.time_out, "%Y-%m-%dT%H:%M:%S") if row.time_out else "",
                "reason": row.reason}, review_reason=reason)
    row.status, row.review_reason = data["decision"], reason
    row.reviewed_by, row.reviewed_at = current_user.id, utcnow()
    audit(f"{kind.title()} {row.status.lower()}", f"Request {row.id}", after={"status": row.status,
        "approved_minutes": row.approved_minutes if kind == "overtime" else None}, reason=reason)
    notify(f"{kind.title()} {row.status.lower()}", f"Your request for {day} was {row.status.lower()}: {reason[:120]}", employee=row.employee)
    db.session.commit()
    return jsonify(message=f"Request {row.status.lower()}.")


@workflows.post("/api/requests/<kind>/<int:record_id>/cancel")
@login_required
def cancel_request(kind, record_id):
    model = {"overtime": OvertimeRequest, "corrections": CorrectionRequest}.get(kind)
    if not model:
        abort(404)
    row = db.get_or_404(model, record_id)
    accessible_employee(row.employee_id)
    db.session.scalar(select(Employee).where(Employee.id == row.employee_id).with_for_update())
    db.session.refresh(row, with_for_update=True)
    if row.status != "Pending":
        abort(409, "Only pending requests can be cancelled.")
    row.status, row.review_reason = "Cancelled", text_value(payload(), "reason", 10, 1000)
    row.reviewed_by, row.reviewed_at = current_user.id, utcnow()
    audit(f"{kind.title()} cancelled", f"Request {row.id}", reason=row.review_reason)
    notify("Request cancelled", f"A {kind} request for {row.employee.name} was cancelled.", employee=row.employee, hr=True)
    db.session.commit()
    return jsonify(message="Pending request cancelled.")


@workflows.post("/api/schedules/<int:assignment_id>/<action>")
@hr_required
def change_schedule(assignment_id, action):
    if action not in {"edit", "cancel"}:
        abort(404)
    row = db.get_or_404(ShiftAssignment, assignment_id)
    db.session.scalar(select(Employee).where(Employee.id == row.employee_id).with_for_update())
    db.session.refresh(row, with_for_update=True)
    data = payload()
    if row.cancelled_at or row.starts_on <= local_date():
        abort(409, "Only assignments that have not started can be edited or cancelled.")
    reason = text_value(data, "reason", 10, 1000)
    start = read_date(data.get("starts_on")) if action == "edit" else row.starts_on
    end = read_date(data.get("ends_on")) if action == "edit" else row.ends_on
    if start <= local_date() or end < start or (end - start).days > 366:
        abort(400, "Choose a future assignment range of at most one year.")
    low, high = min(start, row.starts_on), max(end, row.ends_on)
    assert_unlocked(row.employee_id, low, high)
    if db.session.scalar(select(Attendance.id).where(Attendance.employee_id == row.employee_id, Attendance.shift_date.between(low, high))):
        abort(409, "Recorded attendance is protected. Choose dates without attendance.")
    if db.session.scalar(select(LeaveRequest.id).where(LeaveRequest.employee_id == row.employee_id,
            LeaveRequest.status.in_(["Pending", "Approved"]), LeaveRequest.starts_on <= high, LeaveRequest.ends_on >= low)):
        abort(409, "Resolve overlapping leave before changing its schedule and working-day count.")
    before = {"shift_id": row.shift_id, "start": str(row.starts_on), "end": str(row.ends_on)}
    if action == "cancel":
        row.cancelled_at = utcnow()
    else:
        if db.session.scalar(select(ShiftAssignment.id).where(ShiftAssignment.employee_id == row.employee_id,
                ShiftAssignment.id != row.id, ShiftAssignment.cancelled_at.is_(None),
                ShiftAssignment.starts_on <= end, ShiftAssignment.ends_on >= start)):
            abort(409, "This change overlaps another active assignment.")
        shift = db.get_or_404(Shift, integer(data.get("shift_id"), "shift"))
        row.shift_id, row.starts_on, row.ends_on = shift.id, start, end
    row.change_reason = reason
    audit("Schedule " + action, f"Assignment {row.id}", before=before,
          after={"shift_id": row.shift_id, "start": str(row.starts_on), "end": str(row.ends_on), "cancelled": bool(row.cancelled_at)}, reason=reason)
    notify("Schedule updated", f"HR {'cancelled' if action == 'cancel' else 'changed'} your future assignment: {reason[:140]}", employee=row.employee)
    db.session.commit()
    return jsonify(message="Future assignment updated. Previous values are retained in the audit trail.")


@workflows.post("/api/leave/<int:leave_id>/cancel")
@login_required
def cancel_leave(leave_id):
    row = db.get_or_404(LeaveRequest, leave_id)
    accessible_employee(row.employee_id)
    db.session.scalar(select(Employee).where(Employee.id == row.employee_id).with_for_update())
    db.session.refresh(row, with_for_update=True)
    if row.status not in {"Pending", "Approved"} or row.starts_on < local_date():
        abort(409, "Only pending or approved leave that has not started can be cancelled.")
    if row.status == "Approved" and row.starts_on == local_date():
        abort(409, "Leave has started. HR must review the attendance and leave record.")
    assert_unlocked(row.employee_id, row.starts_on, row.ends_on)
    reason = text_value(payload(), "reason", 10, 1000)
    before = row.status
    row.status, row.review_reason, row.cancelled_at = "Cancelled", reason, utcnow()
    row.reviewed_by, row.reviewed_at = current_user.id, utcnow()
    audit("Leave cancelled", f"Leave {row.id}", before={"status": before}, after={"status": row.status}, reason=reason)
    notify("Leave cancelled", f"Leave for {row.starts_on} to {row.ends_on} was cancelled: {reason[:130]}", employee=row.employee, hr=True)
    db.session.commit()
    return jsonify(message="Leave cancelled. Reserved or used allowance has been released.")
