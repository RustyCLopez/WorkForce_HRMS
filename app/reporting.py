"""Shared, bounded report filters, previews and export data."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from math import ceil

from flask import abort, request, url_for
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import joinedload

from . import db
from .models import Attendance, Employee, LeaveRequest, Payroll
from .services import local_date, local_time, read_date


REPORTS = {
    "employees": ("Employee Directory", "users"),
    "attendance": ("Attendance Summary", "clock"),
    "leave": ("Leave Summary", "leaf"),
    "payroll": ("Payroll Summary", "wallet"),
}


@dataclass(frozen=True)
class ReportFilters:
    start: date
    end: date
    term: str = ""
    department: str = ""

    def arguments(self):
        return {"start": str(self.start), "end": str(self.end),
                "q": self.term, "department": self.department}

    def employee_conditions(self):
        conditions = []
        if self.term:
            # Search literal user text; '%' and '_' are not wildcard controls.
            pattern = "%" + self.term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            conditions.append(or_(*(column.ilike(pattern, escape="\\") for column in
                (Employee.name, Employee.number, Employee.email, Employee.position))))
        if self.department:
            conditions.append(Employee.department == self.department)
        return conditions


def report_filters():
    start = read_date(request.args.get("start", str(local_date().replace(day=1))))
    end = read_date(request.args.get("end", str(local_date())))
    if end < start or (end - start).days >= 366:
        abort(400, "Choose a report period of up to 366 days, with the end on or after the start.")
    return ReportFilters(start, end, request.args.get("q", "").strip()[:120],
                         request.args.get("department", "").strip()[:80])


def report_query(kind, filters):
    if kind not in REPORTS:
        abort(404)
    if kind == "employees":
        return select(Employee).where(*filters.employee_conditions()).order_by(Employee.name, Employee.id)
    model = {"attendance": Attendance, "leave": LeaveRequest, "payroll": Payroll}[kind]
    query = select(model).join(Employee, model.employee_id == Employee.id).options(joinedload(model.employee))
    if kind == "attendance":
        query = query.where(model.shift_date.between(filters.start, filters.end)).order_by(model.shift_date.desc(), model.id.desc())
    else:
        query = query.where(model.starts_on <= filters.end, model.ends_on >= filters.start).order_by(model.starts_on.desc(), model.id.desc())
    return query.where(*filters.employee_conditions())


def format_report(kind, records):
    if kind == "employees":
        return ["Employee ID", "Name", "Department", "Position", "Status", "Hired"], [
            [e.number, e.name, e.department, e.position, e.status, str(e.hired_on)] for e in records]
    if kind == "attendance":
        return ["Employee ID", "Employee", "Department", "Shift date", "Time In (PHT)", "Time Out (PHT)",
                "Status", "Presence", "Punctuality", "Late min", "Worked hours"], [
            [r.employee.number, r.employee.name, r.employee.department, str(r.shift_date),
             local_time(r.time_in, "%d %b %I:%M:%S %p"), local_time(r.time_out, "%d %b %I:%M:%S %p"),
             r.status, r.presence_status, r.punctuality_status, str(r.late_minutes), f"{r.worked_minutes / 60:.2f}"] for r in records]
    if kind == "leave":
        return ["Employee ID", "Employee", "Department", "Type", "Start", "End", "Working days", "Status"], [
            [r.employee.number, r.employee.name, r.employee.department, r.kind, str(r.starts_on),
             str(r.ends_on), r.days, r.status] for r in records]
    if kind == "payroll":
        return ["Employee ID", "Employee", "Department", "Start", "End", "Gross (PHP)",
                "Deductions (PHP)", "Net (PHP)", "Status"], [
            [r.employee.number, r.employee.name, r.employee.department, str(r.starts_on), str(r.ends_on),
             f"{r.figures['gross']:.2f}", f"{r.figures['total_deductions']:.2f}", f"{r.figures['net']:.2f}", r.status] for r in records]
    abort(404)


def report_rows(kind, filters=None):
    filters = filters or report_filters()
    return format_report(kind, db.session.scalars(report_query(kind, filters)).all())


def analytics(filters):
    conditions = filters.employee_conditions()
    attendance = db.session.execute(select(Attendance.shift_date, func.count(Attendance.id),
        func.sum(case((Attendance.presence_status == "Present", 1), else_=0)),
        func.sum(case(((Attendance.presence_status == "Present") & (Attendance.punctuality_status == "Late"), 1), else_=0)),
        func.sum(Attendance.late_seconds), func.sum(Attendance.worked_minutes))
        .join(Employee, Attendance.employee_id == Employee.id)
        .where(Attendance.shift_date.between(filters.start, filters.end), *conditions)
        .group_by(Attendance.shift_date).order_by(Attendance.shift_date)).all()
    totals = {"records": 0, "present": 0, "late": 0, "late_seconds": 0, "worked_minutes": 0}
    span = (filters.end - filters.start).days + 1
    bucket_days = max(1, ceil(span / 12))
    buckets = [{"start": filters.start + timedelta(days=i),
                "end": min(filters.end, filters.start + timedelta(days=i + bucket_days - 1)),
                "present": 0, "late": 0} for i in range(0, span, bucket_days)]
    for day, recorded, present, late, seconds, worked in attendance:
        for key, value in zip(totals, (recorded, present, late, seconds, worked)):
            totals[key] += value or 0
        bucket = buckets[(day - filters.start).days // bucket_days]
        bucket["present"] += present or 0
        bucket["late"] += late or 0
    maximum = max((b["present"] for b in buckets), default=0) or 1
    for bucket in buckets:
        bucket["height"] = round(bucket["present"] / maximum * 100, 2)
        bucket["late_height"] = round(bucket["late"] / maximum * 100, 2)
    leaves = dict(db.session.execute(select(LeaveRequest.status, func.count(LeaveRequest.id))
        .join(Employee, LeaveRequest.employee_id == Employee.id)
        .where(LeaveRequest.starts_on <= filters.end, LeaveRequest.ends_on >= filters.start, *conditions)
        .group_by(LeaveRequest.status)).all())
    payroll = {"Finalized": {"count": 0, "net": Decimal("0")}, "Draft": {"count": 0, "net": Decimal("0")}}
    # Read saved snapshots; a report never recomputes or changes a payslip.
    for status, count, net in db.session.execute(select(Payroll.status, func.count(Payroll.id),
            func.sum(Payroll.figures["net"].as_numeric(18, 2)))
            .join(Employee, Payroll.employee_id == Employee.id)
            .where(Payroll.starts_on <= filters.end, Payroll.ends_on >= filters.start, *conditions)
            .group_by(Payroll.status)):
        if status in payroll:
            payroll[status]["count"] = count
            payroll[status]["net"] = net or Decimal("0")
    return {"totals": totals, "buckets": buckets, "bucket_days": bucket_days,
            "leaves": leaves, "payroll": payroll}


def reports_context():
    filters = report_filters()
    kind = request.args.get("kind", "attendance")
    query = report_query(kind, filters)
    try:
        number = int(request.args.get("p", 1))
        if not 1 <= number <= 1000000:
            raise ValueError
    except (ValueError, TypeError):
        abort(400, "Choose a valid report page.")
    total = db.session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    pages = max(1, ceil(total / 25))
    number = min(number, pages)
    headers, rows = format_report(kind, db.session.scalars(query.offset((number - 1) * 25).limit(25)).all())
    def page_link(value):
        return url_for("web.page", page="reports", kind=kind, p=value, **filters.arguments())
    return {"report_filters": filters, "report_kind": kind, "report_types": REPORTS,
            "report_headers": headers, "report_rows": rows, "report_analytics": analytics(filters),
            "pagination": {"total": total, "number": number, "pages": pages,
                "previous": page_link(number - 1) if number > 1 else None,
                "next": page_link(number + 1) if number < pages else None}}
