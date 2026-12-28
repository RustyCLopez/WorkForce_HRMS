import base64
import csv
import io
import ipaddress
import re
import socket
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import unquote, urlparse

import qrcode
import qrcode.image.svg
from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf.csrf import generate_csrf
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import joinedload
from werkzeug.datastructures import MultiDict
from werkzeug.security import check_password_hash, generate_password_hash

from . import db
from .forms import EmployeeForm, LeaveForm, LoginForm
from .media import save_upload
from .names import NAME_FIELDS, employee_name_values
from .models import Attendance, AuditLog, CorrectionRequest, DefaultShiftHistory, Employee, LeaveRequest, Notification, OvertimeRequest, Payroll, QRToken, ScanLog, Setting, Shift, ShiftAssignment, User, utcnow
from .realtime import event_stream, live_response
from .services import DEFAULT_RATES, accessible_employee, attendance_day, audit, compute_payroll, hr_required, inspect_qr, issue_qr, local_date, local_now, local_time, money, notify, payroll_rates, phone_attendance_state, prime_shift_cache, read_date, record_scan, refresh_attendance, shift_for, shift_ranges, shift_window, super_required, to_utc

web = Blueprint("web", __name__)
PAGES = {
    "dashboard": ("HR Command Center", "A clear view of your people, all in one place."),
    "employees": ("Employees", "Your people. Their details. One organized directory."),
    "attendance": ("Attendance", "Follow every shift, from the first scan to Time Out."),
    "schedules": ("Shift Scheduling", "Plan your team's time and keep everyone in sync."),
    "leave": ("Leave Management", "Make time off simple for your team."),
    "payroll": ("Payroll", "From attendance to take-home pay, with clarity."),
    "reports": ("Reports & Analytics", "Turn your workforce records into useful insights."),
    "scan-history": ("QR Scan History", "A complete trail of attendance scans and outcomes."),
    "portal": ("My Workspace", "Your workday, schedule, and essentials."),
    "audit": ("Audit Trail", "See who changed what, when, and why."),
    "settings": ("Settings", "Manage access and configure payroll contribution tables."),
    "profile": ("My Profile", "Your account, your photo, your workspace."),
    "dtr": ("Daily Time Records", "Review every day in a cutoff, including leave and missing scans."),
    "requests": ("Work Requests", "Review overtime and attendance corrections with a clear decision history."),
}


def payload():
    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(data, dict):
        abort(400, "Send a valid form or JSON object.")
    return data


def text_value(data, field, minimum=1, maximum=160):
    value = data.get(field, "")
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        abort(400, f"Enter {field.replace('_', ' ')} between {minimum} and {maximum} characters.")
    return value.strip()


def integer(value, label, minimum=1, maximum=10000000):
    if isinstance(value, bool) or not (
        isinstance(value, int) or isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip())
    ):
        abort(400, f"Enter a valid {label} as a whole number.")
    try:
        result = int(value)
    except (ValueError, TypeError):
        abort(400, f"Enter a valid {label}.")
    if not minimum <= result <= maximum:
        abort(400, f"{label.capitalize()} is out of range.")
    return result


def validate_form(form_class, data):
    # Global Flask-WTF CSRFProtect has already validated the request token.
    form = form_class(MultiDict(data), meta={"csrf": False})
    if not form.validate():
        abort(400, " ".join(f"{name.replace('_', ' ').capitalize()}: {errors[0]}" for name, errors in form.errors.items()))
    return form


def employee_query():
    query = select(Employee).options(joinedload(Employee.shift))
    if not current_user.is_hr:
        query = query.where(Employee.user_id == current_user.id)
    return query.order_by(Employee.name)


def owned_query(model):
    query = select(model)
    if not current_user.is_hr:
        query = query.join(Employee, model.employee_id == Employee.id).where(Employee.user_id == current_user.id)
    return query


def employee_json(employee):
    history = db.session.scalars(select(DefaultShiftHistory).options(joinedload(DefaultShiftHistory.shift)).where(
        DefaultShiftHistory.employee_id==employee.id).order_by(DefaultShiftHistory.effective_from.desc()).limit(10)).all()
    return {"id": employee.id, "number": employee.number, "name": employee.name, "email": employee.email,
            **{field: getattr(employee, field) for field in NAME_FIELDS}, "full_name": employee.full_name,
            "has_structured_name": employee.has_structured_name,
            "department": employee.department, "position": employee.position, "status": employee.status,
            "salary": float(employee.salary), "hired_on": employee.hired_on.isoformat(),
            "employment_type": employee.employment_type, "shift_id": employee.shift_id,
            "public_id": employee.public_id, "photo": employee.photo_url, "contact_number": employee.contact_number,
            "default_shift_history": [{"effective_from": str(row.effective_from) if row.effective_from.year>1000 else "Original default",
                "shift":row.shift.name if row.shift else "No shift", "reason":row.reason} for row in history]}


@web.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("web.dashboard"))
    form = LoginForm()
    if form.validate_on_submit():
        user = db.session.scalar(select(User).where(User.email == form.email.data.lower()))
        if user and user.locked_until and user.locked_until > utcnow():
            flash("Too many attempts. Please try again after 15 minutes.", "danger")
        elif user and user.active and check_password_hash(user.password_hash, form.password.data):
            session.clear()
            login_user(user)
            session.permanent = True
            user.failed_logins = 0
            user.locked_until = None
            audit("Signed in", f"User {user.email}")
            db.session.commit()
            flash(f"Welcome back, {user.name.split()[0]}!", "success")
            return redirect(url_for("web.dashboard"))
        else:
            if user:
                user.failed_logins += 1
                if user.failed_logins >= 5:
                    user.locked_until = utcnow() + timedelta(minutes=15)
                    user.failed_logins = 0
                db.session.commit()
            flash("The email or password is incorrect, or the account is inactive.", "danger")
    return render_template("login.html", form=form)


@web.post("/logout")
@login_required
def logout():
    audit("Signed out", f"User {current_user.email}")
    db.session.commit()
    logout_user()
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("web.login"))


def pending_counts():
    def count(model):
        return select(func.count()).select_from(model).where(model.status == "Pending").scalar_subquery()
    row = db.session.execute(select(count(LeaveRequest), count(OvertimeRequest) + count(CorrectionRequest))).one()
    return {"pending": row[0], "pending_requests": row[1]}


def attendance_date_filter(day):
    """Include adjacent shift dates when their actual scans fall on this date."""
    midnight = to_utc(datetime.combine(day, datetime.min.time()))
    tomorrow = midnight + timedelta(days=1)
    scans = [Attendance.time_in.between(midnight, tomorrow - timedelta(seconds=1)),
             Attendance.time_out.between(midnight, tomorrow - timedelta(seconds=1))]
    if day == local_date():
        scans.append(and_(Attendance.time_out.is_(None), Attendance.time_in >= utcnow() - timedelta(hours=24),
                          Attendance.time_in < tomorrow))
    return or_(Attendance.shift_date == day, and_(
        Attendance.shift_date.in_((day - timedelta(days=1), day + timedelta(days=1))), or_(*scans)))


def dashboard_data():
    employees = db.session.scalars(employee_query()).all()
    active = [e for e in employees if e.status == "Active"]
    day = local_date()
    prime_shift_cache(active, day, day)
    records = db.session.scalars(owned_query(Attendance).where(attendance_date_filter(day))).all()
    leaves = db.session.scalars(owned_query(LeaveRequest).where(LeaveRequest.status == "Approved",
        LeaveRequest.starts_on <= day, LeaveRequest.ends_on >= day)).all()
    absent = 0
    recorded = {r.employee_id for r in records}
    on_leave = {leave.employee_id for leave in leaves}
    for employee in active:
        shift = shift_for(employee, day)
        if shift and str(day.weekday()) in shift.weekdays.split(",") and employee.id not in recorded | on_leave:
            start, _ = shift_window(shift, day)
            if local_now() > start + timedelta(minutes=shift.grace_minutes):
                absent += 1
    late_records = [r for r in records if r.presence_status == "Present" and r.punctuality_status == "Late"]
    counts = {"employees": len(employees), "active": len(active),
        "present": len({r.employee_id for r in records if r.presence_status == "Present"}),
        "late": len({r.employee_id for r in late_records}), "absent": absent, "leave": len(on_leave),
        "clocked_out": len({r.employee_id for r in records if r.time_out is not None})}
    if current_user.is_hr:
        counts.update(pending_counts())
    departments = Counter(e.department for e in active)
    latest_scans = db.session.scalars(owned_query(ScanLog).order_by(ScanLog.id.desc()).limit(6)).all()
    payrolls = db.session.scalars(owned_query(Payroll).where(Payroll.ends_on >= day.replace(day=1))).all()
    return {"counts": counts, "departments": departments, "recent_scans": latest_scans,
            "recent_leaves": db.session.scalars(owned_query(LeaveRequest).order_by(LeaveRequest.id.desc()).limit(4)).all(),
            "payroll_total": sum(p.figures["net"] for p in payrolls), "payroll_count": len(payrolls),
            "active_employees": active, "today_records": records,
            "late_records": sorted(late_records, key=lambda record: record.time_in, reverse=True)}


def attendance_context(day, q="", status=""):
    employees = db.session.scalars(employee_query()).all()
    prime_shift_cache(employees, day, day)
    records = db.session.scalars(owned_query(Attendance).where(attendance_date_filter(day)).order_by(Attendance.time_in.desc())).all()
    recorded = {r.employee_id for r in records}
    leave_ids = set(db.session.scalars(select(LeaveRequest.employee_id).where(LeaveRequest.status == "Approved",
        LeaveRequest.starts_on <= day, LeaveRequest.ends_on >= day)).all())
    missing = []
    for employee in employees:
        if employee.id in recorded or employee.status != "Active" or (q and q.lower() not in employee.name.lower()):
            continue
        shift = shift_for(employee, day)
        if not shift or str(day.weekday()) not in shift.weekdays.split(","):
            continue
        start, end = shift_window(shift, day)
        state = "On Leave" if employee.id in leave_ids else "Absent" if local_now() > start + timedelta(minutes=shift.grace_minutes) else "Scheduled"
        if not status or status == state:
            missing.append({"employee": employee, "shift": shift, "status": state})
    return {"records": [r for r in records if (not q or q.lower() in r.employee.name.lower()) and
        (not status or status == r.status or status == r.presence_status or status == r.punctuality_status)], "unrecorded": missing}


@web.get("/")
@web.get("/dashboard")
@login_required
def dashboard():
    if not current_user.is_hr:
        return redirect(url_for("web.page", page="portal"))
    return render_template("dashboard.html", page="dashboard", title=PAGES["dashboard"][0], subtitle=PAGES["dashboard"][1], **dashboard_data())


@web.get("/<page>")
@login_required
def page(page):
    return render_template("module.html", **module_context(page))


def module_context(page):
    from .payroll_periods import cutoff_bounds
    if page not in PAGES:
        abort(404)
    if not current_user.is_hr and page not in {"portal", "leave", "attendance", "schedules", "payroll", "profile", "dtr", "requests"}:
        abort(403, "This page is restricted to HR administrators.")
    if page in {"settings", "audit"} and current_user.role != "super_admin":
        abort(403, "Only a Super Admin can access this page.")
    employees = db.session.scalars(employee_query()).all()
    q = request.args.get("q", "").strip()[:120]
    department = request.args.get("department", "")[:80]
    status = request.args.get("status", "")[:32]
    selected_date = read_date(request.args.get("date", local_date().isoformat()))
    context = dict(page=page, title=PAGES[page][0], subtitle=PAGES[page][1], employees=employees,
        shifts=db.session.scalars(select(Shift).order_by(Shift.start)).all(), q=q, department=department,
        departments=sorted({e.department for e in employees}), selected_date=selected_date,
        status_filter=status, employee_form=EmployeeForm(), leave_form=LeaveForm(),
        payroll_cutoff_end=cutoff_bounds(local_date(),"monthly")[1], default_shift_min_date=local_date()+timedelta(days=1))
    if not current_user.is_hr:
        employee_titles = {
            "portal": ("My Workspace", "Your attendance, schedule, and payslips in one place."),
            "attendance": ("My Attendance", "Review your check-ins, check-outs, and recorded hours."),
            "schedules": ("My Schedule", "Know your assigned shift and plan your workweek."),
            "leave": ("My Leave", "Request time off and follow the status of your requests."),
            "payroll": ("My Payslips", "View and download your finalized payslips."),
            "profile": ("My Profile", "Manage your photo and review your account details."),
            "dtr": ("My DTR", "Review and download your complete daily time record."),
            "requests": ("My Work Requests", "Request overtime approval or an attendance correction."),
        }
        context["title"], context["subtitle"] = employee_titles[page]
    if page == "dashboard":
        context.update(dashboard_data())
    elif page == "employees":
        context["filtered_employees"] = [e for e in employees if (not q or q.lower() in f"{e.name} {e.number} {e.email} {e.position}".lower()) and (not department or department == e.department) and (not status or e.status == status)]
    elif page == "attendance":
        context.update(attendance_context(selected_date, q, status))
    elif page == "schedules":
        monday = selected_date - timedelta(days=selected_date.weekday())
        context["week_days"] = [monday + timedelta(days=i) for i in range(7)]
        prime_shift_cache(employees, monday, monday + timedelta(days=6))
        context["shift_for"] = shift_for
    elif page == "leave":
        year = integer(request.args.get("year", local_date().year), "leave year", 2000, 2200)
        from datetime import date
        context["leaves"] = db.session.scalars(owned_query(LeaveRequest).where(LeaveRequest.starts_on.between(date(year, 1, 1), date(year, 12, 31))).order_by(LeaveRequest.id.desc())).all()
        context["leaves"] = [l for l in context["leaves"] if not status or l.status == status]
    elif page == "payroll":
        context["payrolls"] = db.session.scalars(owned_query(Payroll).order_by(Payroll.id.desc())).all()
        context["rates"] = payroll_rates()
    elif page == "portal":
        employee = current_user.employee
        context["employee"] = employee
        if employee:
            context["personal_records"] = db.session.scalars(select(Attendance).where(Attendance.employee_id == employee.id).order_by(Attendance.shift_date.desc()).limit(7)).all()
            context["personal_payrolls"] = db.session.scalars(select(Payroll).where(Payroll.employee_id == employee.id, Payroll.status == "Finalized").order_by(Payroll.id.desc()).limit(4)).all()
            context["personal_shift"] = shift_for(employee, local_date())
            context["personal_attendance"] = phone_attendance_state(employee)
            from .workflow_services import leave_ledger
            ledger = leave_ledger(employee, local_date().year)
            context["leave_balance"], context["leave_reserved"] = ledger["available"], ledger["reserved"]
    elif page == "reports":
        from .reporting import reports_context
        context.update(reports_context())
    elif page == "settings":
        context["users"] = db.session.scalars(select(User).order_by(User.name)).all()
        context["rates"] = payroll_rates()
    from .workflows import workflow_context
    context.update(workflow_context(page, employees))
    return context


@web.get("/api/snapshot")
@login_required
def snapshot():
    return jsonify(snapshot_data())


def snapshot_data(summary=None, include_dashboard=True):
    notifications = db.session.scalars(select(Notification).where(Notification.user_id == current_user.id).order_by(Notification.id.desc()).limit(12)).all()
    result = {"notifications": [{"id": n.id, "title": n.title, "message": n.message, "read": n.read, "time": local_time(n.created_at)} for n in notifications],
              "unread": db.session.query(Notification).filter_by(user_id=current_user.id, read=False).count(), "updated_at": local_time(utcnow(), "%I:%M:%S %p")}
    if current_user.is_hr:
        data = summary if summary and "counts" in summary else dashboard_data() if include_dashboard else None
        result["counts"] = data["counts"] if data else pending_counts()
        if data:
            result["departments"] = list(data["departments"].items())
            result["scans"] = [{"name": s.employee.name if s.employee else "Unknown QR", "outcome": s.outcome, "time": local_time(s.created_at)} for s in data["recent_scans"]]
    return result


@web.get("/api/events")
@login_required
def live_events():
    user_id = current_user.id
    return event_stream(lambda: bool(db.session.scalar(select(User.active).where(User.id == user_id))))


@web.get("/api/live-view")
@login_required
def live_view():
    page_name = request.args.get("page", "dashboard")
    context = module_context(page_name)
    content_template = "partials/dashboard_content.html" if page_name == "dashboard" else f"modules/{page_name}.html"
    result = snapshot_data(context, include_dashboard=False)
    result.update(
        html=render_template("partials/live_content.html", content_template=content_template, **context),
        identity_html=render_template("partials/user_identity.html"),
        role=current_user.role,
        revision=current_app.extensions["workforce_realtime"].revision,
        date_label=local_date().strftime("%d %b %Y"), today=local_date().isoformat(), year=local_date().year,
        csrf_token=generate_csrf(),
        options={
            "employees": [{"id": e.id, "label": f"{e.name} · {e.number}", "name": e.name, "number": e.number, "department": e.department, **({"salary": float(e.salary)} if current_user.is_hr else {})}
                          for e in context["employees"] if e.status == "Active"],
            "employee_filters": [{"id": e.id, "label": f"{e.name} · {e.number}"} for e in context["employees"]],
            "departments": [{"id": value, "label": value} for value in context["departments"]],
            "shifts": [{"id": shift.id, "label": f"{shift.name} · {shift.start:%H:%M} – {shift.end:%H:%M}"} for shift in context["shifts"]],
        },
    )
    watched = request.args.get("watch_qr", "")[:2000]
    if watched:
        employee, qr, outcome, detail = inspect_qr(watched)
        if employee:
            accessible_employee(employee.id)
        result["qr_status"] = {"token": watched, "ready": not outcome, "outcome": outcome,
                               "message": detail, "consumed": bool(qr and qr.consumed_at)}
    return live_response(result)


@web.get("/api/attendance/live")
@login_required
def live_attendance():
    day = read_date(request.args.get("date", local_date().isoformat()))
    context = attendance_context(day, request.args.get("q", "")[:120], request.args.get("status", "")[:32])
    return jsonify(html=render_template("attendance_rows.html", **context))


@web.post("/api/notifications/read")
@login_required
def notifications_read():
    db.session.query(Notification).filter_by(user_id=current_user.id, read=False).update({"read": True})
    db.session.commit()
    return jsonify(message="Notifications marked as read.")


@web.get("/api/employees/<int:employee_id>")
@login_required
def get_employee(employee_id):
    return jsonify(employee_json(accessible_employee(employee_id)))


@web.post("/api/employees")
@web.post("/api/employees/<int:employee_id>")
@hr_required
def save_employee(employee_id=None):
    data = payload()
    employee = db.session.scalar(select(Employee).where(Employee.id==employee_id).with_for_update()
        .execution_options(populate_existing=True)) if employee_id else Employee()
    if employee is None:
        abort(404)
    if employee_id and employee.user and employee.user.role != "employee" and current_user.role != "super_admin":
        abort(403, "Only a Super Admin may edit an employee linked to an administrator account.")
    try:
        names = employee_name_values(data, employee if employee_id else None)
    except ValueError as error:
        abort(400, str(error))
    data.update({key: value if value is not None else "" for key, value in names.items()})
    form = validate_form(EmployeeForm, data)
    if employee_id and employee.user_id == current_user.id and form.status.data != "Active":
        abort(400, "You cannot deactivate your own account.")
    before = employee_json(employee) if employee_id else None
    chosen_shift = db.get_or_404(Shift, integer(data.get("shift_id"), "shift"))
    if employee_id and chosen_shift.id != employee.shift_id:
        from .workflow_services import change_default_shift
        change_default_shift(employee, chosen_shift, read_date(data.get("shift_effective_from"), "shift effective date"),
            text_value(data,"shift_change_reason",10,1000),current_user.id)
    elif not employee_id:
        employee.shift = chosen_shift
    email = form.email.data.lower()
    conflict = db.session.scalar(select(Employee).where(or_(Employee.email == email, Employee.number == form.number.data), Employee.id != employee_id))
    if conflict:
        abort(409, "The employee number or email is already in use.")
    for name in ("number", "name", "department", "position", "hired_on", "employment_type", "status"):
        setattr(employee, name, getattr(form, name).data)
    for name in NAME_FIELDS:
        setattr(employee, name, names[name])
    employee.email = email
    if "contact_number" in data:
        employee.contact_number = form.contact_number.data or None
    employee.salary = money(form.salary.data, "salary", minimum=1)
    if employee.user:
        conflict_user = db.session.scalar(select(User).where(User.email == email, User.id != employee.user_id))
        if conflict_user:
            abort(409, "That email belongs to another user account.")
        employee.user.name, employee.user.email = employee.name, email
        employee.user.active = employee.status == "Active"
        if form.password.data:
            employee.user.password_hash = generate_password_hash(form.password.data)
    else:
        account = db.session.scalar(select(User).where(User.email == email).with_for_update())
        if account:
            if account.role != "employee" or account.employee or not account.active:
                abort(409, "That email belongs to another user account.")
            employee.user = account
            account.name = employee.name
            account.active = employee.status == "Active"
            if form.password.data:
                account.password_hash = generate_password_hash(form.password.data)
        elif form.password.data:
            employee.user = User(name=employee.name, email=email, role="employee", active=employee.status == "Active", password_hash=generate_password_hash(form.password.data))
    upload = request.files.get("photo")
    remove_photo = data.get("remove_photo") in (True, "true", "on", "1")
    if upload and remove_photo:
        abort(400, "Choose a new photo or remove the current photo, then save.")
    if upload:
        employee.photo = save_upload(upload)
    elif remove_photo:
        employee.photo = None
    if employee.user:
        employee.user.photo = employee.photo
    db.session.add(employee)
    db.session.flush()
    if not employee_id:
        from datetime import date
        db.session.add(DefaultShiftHistory(employee_id=employee.id,shift_id=chosen_shift.id,
            effective_from=date(1000,1,1),reason="Initial default shift",created_by=current_user.id))
    audit("Employee updated" if employee_id else "Employee created", f"Employee {employee.number}", before=before, after=employee_json(employee))
    db.session.commit()
    return jsonify(message="Employee saved successfully.", id=employee.id)


@web.post("/api/employees/<int:employee_id>/deactivate")
@hr_required
def deactivate_employee(employee_id):
    employee = db.get_or_404(Employee, employee_id)
    if employee.user and employee.user.role != "employee" and current_user.role != "super_admin":
        abort(403, "Only a Super Admin may deactivate an employee linked to an administrator account.")
    if employee.user_id == current_user.id:
        abort(400, "You cannot deactivate your own account.")
    employee.status = "Inactive"
    if employee.user:
        employee.user.active = False
    db.session.query(QRToken).filter_by(employee_id=employee.id).update({"revoked": True})
    audit("Employee deactivated", f"Employee {employee.number}")
    db.session.commit()
    return jsonify(message="Employee deactivated. Historical records are preserved.")


@web.post("/api/employees/<int:employee_id>/photo")
@hr_required
def employee_photo(employee_id):
    employee = db.session.scalar(select(Employee).where(Employee.id == employee_id).with_for_update()
        .execution_options(populate_existing=True))
    if employee is None:
        abort(404)
    if employee.user and employee.user.role != "employee" and current_user.role != "super_admin":
        abort(403, "Only a Super Admin may update a photo linked to an administrator account.")
    upload = request.files.get("photo")
    remove = request.form.get("remove_photo") in {"on", "1", "true"}
    if remove and upload:
        abort(400, "Choose a new photo or remove the current photo, then save.")
    employee.photo = None if remove else save_upload(upload)
    if employee.user:
        employee.user.photo = employee.photo
    audit("Employee photo removed" if remove else "Employee photo updated", f"Employee {employee.number}")
    db.session.commit()
    return jsonify(message="Employee photo removed." if remove else "Employee photo updated.")


@web.post("/api/profile/photo")
@login_required
def own_profile_photo():
    lock_profile()
    current_user.photo = save_upload(request.files.get("photo"))
    if current_user.employee:
        current_user.employee.photo = current_user.photo
    audit("Profile photo updated", f"User {current_user.id}", after={"has_photo": True})
    db.session.commit()
    return jsonify(message="Your profile photo has been updated.")


@web.post("/api/profile/photo/remove")
@login_required
def remove_profile_photo():
    lock_profile()
    current_user.photo = None
    if current_user.employee:
        current_user.employee.photo = None
    audit("Profile photo removed", f"User {current_user.id}", after={"has_photo": False})
    db.session.commit()
    return jsonify(message="Your profile photo has been removed.")


def lock_profile():
    # Match employee-editor lock order so simultaneous HR/self-service updates
    # leave both references pointing to the same committed photo.
    employee_id = db.session.scalar(select(Employee.id).where(Employee.user_id == current_user.id))
    if employee_id:
        db.session.scalar(select(Employee).where(Employee.id == employee_id).with_for_update()
            .execution_options(populate_existing=True))
    db.session.scalar(select(User).where(User.id == current_user.id).with_for_update()
        .execution_options(populate_existing=True))


@web.post("/api/qr/<int:employee_id>")
@login_required
def qr_issue(employee_id):
    employee = accessible_employee(employee_id)
    base = (current_app.config["QR_BASE_URL"] or "").strip().rstrip("/")
    # Validate before issuing/revoking any token. A phone treats localhost as
    # itself, even when the QR was generated on the computer.
    try:
        parsed = urlparse(base or request.host_url)
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
        if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password or parsed.query or parsed.fragment or port == 0:
            raise ValueError("Invalid QR base URL")
    except ValueError:
        abort(400, "Configure QR_BASE_URL as your computer's HTTP or HTTPS address.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            # Browsers also accept short/hex IPv4 forms such as 127.1.
            # inet_aton parses addresses only; it performs no DNS lookup.
            address = ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            address = None
    if address is not None:
        address = getattr(address, "ipv4_mapped", None) or address
        phone_ready = not (address.is_loopback or address.is_unspecified or address.is_link_local or address.is_multicast)
    else:
        phone_ready = host != "localhost" and not host.endswith(".localhost")
    if not phone_ready:
        abort(409, "This QR address cannot be opened from a phone. Stop the WorkForce server, start START_PHONE.bat, then generate a fresh QR. Connect both devices to the same Wi-Fi.")
    token, expiry = issue_qr(employee)
    url = base + url_for("web.verify_qr", token=token) if base else url_for("web.verify_qr", token=token, _external=True)
    image = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathFillImage, box_size=10, border=4)
    output = io.BytesIO()
    image.save(output)
    online = parsed.scheme == "https" and (address is None or address.is_global)
    phone_hint = ("Scan with your phone camera to open your ID and Time In / Time Out. Keep your phone connected to the internet."
                  if online else "Connect to the same Wi-Fi, then scan with your phone camera to open your ID and Time In / Time Out.")
    return jsonify(token=token, url=url, image="data:image/svg+xml;base64," + base64.b64encode(output.getvalue()).decode(),
                   expires_in=current_app.config["QR_EXPIRY_SECONDS"], expires_at=expiry.isoformat() + "Z",
                   phone_ready=True,
                   phone_hint=phone_hint)


@web.post("/attendance/qr/<int:employee_id>/refresh")
@login_required
def refresh_attendance_qr(employee_id):
    # Reuse the same ownership, URL validation, expiry and revocation rules as
    # workspace QR issuance. Possession of an expired public link cannot renew it.
    issued = qr_issue(employee_id)
    return redirect(issued.get_json()["url"])


@web.post("/api/scan")
@hr_required
def scan():
    data = payload()
    token = text_value(data, "token", maximum=2000)
    if "/verify/" in token:
        token = unquote(urlparse(token).path.split("/verify/", 1)[-1])
    result = record_scan(token, include_receipt=True)
    return jsonify(result), 200 if result["success"] else 422


@web.get("/verify/<token>")
def verify_qr(token):
    employee, qr, outcome, detail, receipt = phone_qr_context(token)
    visible = not outcome or receipt
    refresh_employee = employee if employee and qr and employee.status == "Active" and current_user.is_authenticated and (
        current_user.is_hr or employee.user_id == current_user.id) else None
    state = phone_attendance_state(employee, qr_ready=not outcome,
        message="Attendance saved. Scan a fresh QR from the system for your next action." if receipt else None) if visible else None
    return render_template("digital_id.html", title="Employee ID & Attendance", employee=employee if visible else None,
        token=token, outcome=outcome, detail=detail, attendance_qr=True, attendance_state=state,
        qr_refresh_employee=refresh_employee), 200 if visible else 410


def phone_qr_context(token, receipt=None):
    employee, qr, outcome, detail = inspect_qr(token)
    if receipt is None:
        receipt = session.get("phone_qr_receipt", {})
    # A receipt only permits this browser to view its saved result. It never
    # authorizes another attendance action or bypasses deactivation/revocation.
    can_view_receipt = bool(employee and qr and employee.status == "Active" and not qr.revoked
        and outcome in {"Duplicate", "Expired"} and isinstance(receipt, dict)
        and receipt.get("digest") == qr.digest and receipt.get("until", "") > utcnow().isoformat())
    return employee, qr, outcome, detail, can_view_receipt


@web.get("/api/phone/events/<token>")
def phone_events(token):
    employee, qr, outcome, detail, receipt = phone_qr_context(token)
    if outcome and not receipt:
        return jsonify(error=detail), 410
    saved_receipt = session.get("phone_qr_receipt", {})

    def permitted():
        employee, qr, outcome, detail, receipt = phone_qr_context(token, saved_receipt)
        return not outcome or receipt

    return event_stream(permitted)


def phone_identity(employee):
    return render_template("partials/employee_card.html", employee=employee)


@web.route("/api/phone/attendance/<token>", methods=["GET", "POST"])
def phone_attendance(token):
    if request.method == "POST":
        action = payload().get("action")
        if action not in ("Time In", "Time Out"):
            abort(400, "Choose Time In or Time Out.")
        # The signed, short-lived, single-use QR grants only its own employee's
        # attendance action. It grants no account or directory access.
        result = record_scan(token, expected_action=action, source="Phone QR")
        employee, qr, outcome, detail = inspect_qr(token)
        if result["success"]:
            session["phone_qr_receipt"] = {"digest": qr.digest, "until": (utcnow() + timedelta(hours=1)).isoformat()}
        employee, qr, outcome, detail, receipt = phone_qr_context(token)
        if not outcome or receipt:
            result["identity_html"] = phone_identity(employee)
            result["state"] = phone_attendance_state(employee, qr_ready=not outcome,
                message="Attendance saved. Scan a fresh QR from the system for your next action." if receipt else None)
        return jsonify(result), 200 if result["success"] else 422
    employee, qr, outcome, detail, receipt = phone_qr_context(token)
    if outcome and not receipt:
        return jsonify(error=detail, outcome=outcome, qr_ready=False), 410
    return live_response(dict(identity_html=phone_identity(employee), csrf_token=generate_csrf(),
        state=phone_attendance_state(employee, qr_ready=not outcome,
        message="Attendance saved. Scan a fresh QR from the system for your next action." if receipt else None)))


@web.get("/id/<public_id>")
def digital_id(public_id):
    employee = db.session.scalar(select(Employee).where(Employee.public_id == public_id, Employee.status == "Active"))
    if not employee:
        abort(404)
    return render_template("digital_id.html", employee=employee, attendance_qr=False)


@web.get("/api/id/live/<public_id>")
def live_id(public_id):
    employee = db.session.scalar(select(Employee).where(Employee.public_id == public_id, Employee.status == "Active"))
    if not employee:
        abort(404)
    return live_response(dict(html=phone_identity(employee)))


@web.get("/api/id/events/<public_id>")
def id_events(public_id):
    employee_id = db.session.scalar(select(Employee.id).where(Employee.public_id == public_id, Employee.status == "Active"))
    if not employee_id:
        abort(404)
    return event_stream(lambda: db.session.scalar(select(Employee.status).where(Employee.id == employee_id)) == "Active")


@web.post("/api/attendance/override")
@hr_required
def override_attendance():
    from .workflow_services import apply_attendance_override
    apply_attendance_override(payload())
    db.session.commit()
    return jsonify(message="Attendance updated. The original values are retained in the audit trail.")


@web.post("/api/shifts")
@hr_required
def save_shift():
    data = payload()
    name = text_value(data, "name", 2, 80)
    try:
        start = datetime.strptime(data.get("start", ""), "%H:%M").time()
        end = datetime.strptime(data.get("end", ""), "%H:%M").time()
    except (ValueError, TypeError):
        abort(400, "Enter valid shift times.")
    break_minutes = integer(data.get("break_minutes", 60), "break minutes", 0, 180)
    grace = integer(data.get("grace_minutes", 15), "grace minutes", 0, 60)
    weekdays = data.get("weekdays", "0,1,2,3,4")
    if not isinstance(weekdays, str) or not re.fullmatch(r"[0-6](,[0-6])*", weekdays):
        abort(400, "Weekdays must be comma-separated numbers from 0 (Monday) to 6 (Sunday).")
    shift = Shift(name=name, start=start, end=end, break_minutes=break_minutes, grace_minutes=grace, weekdays=weekdays)
    window_start, window_end = shift_window(shift, local_date())
    if (window_end - window_start).total_seconds() / 60 <= break_minutes:
        abort(400, "Break duration must be shorter than the shift.")
    db.session.add(shift)
    audit("Shift created", name)
    db.session.commit()
    return jsonify(message="Shift created.")


@web.post("/api/schedules")
@hr_required
def assign_schedule():
    data = payload()
    employee = db.get_or_404(Employee, integer(data.get("employee_id"), "employee"))
    db.session.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    if employee.status != "Active":
        abort(409, "Only active employees can receive a shift assignment.")
    shift = db.get_or_404(Shift, integer(data.get("shift_id"), "shift"))
    start, end = read_date(data.get("starts_on")), read_date(data.get("ends_on"))
    if end < start or (end - start).days > 366:
        abort(400, "Use an assignment range of at most one year.")
    if start < local_date():
        abort(400, "New shift assignments must start today or later to preserve historical attendance.")
    if start < employee.hired_on:
        abort(400, "A shift assignment cannot start before the employee's hire date.")
    if db.session.scalar(select(Attendance).where(Attendance.employee_id == employee.id, Attendance.shift_date.between(start, end))):
        abort(409, "This range already has attendance records. Start the new assignment after recorded shifts.")
    from .workflow_services import assert_unlocked
    assert_unlocked(employee.id, start, end)
    if db.session.scalar(select(LeaveRequest.id).where(LeaveRequest.employee_id == employee.id,
            LeaveRequest.status.in_(["Pending", "Approved"]), LeaveRequest.starts_on <= end, LeaveRequest.ends_on >= start)):
        abort(409, "Resolve overlapping leave before assigning a schedule that changes its working-day count.")
    if db.session.scalar(select(ShiftAssignment).where(ShiftAssignment.employee_id == employee.id, ShiftAssignment.cancelled_at.is_(None), ShiftAssignment.starts_on <= end, ShiftAssignment.ends_on >= start)):
        abort(409, "This assignment overlaps an existing assignment. Choose a different date range.")
    db.session.add(ShiftAssignment(employee_id=employee.id, shift_id=shift.id, starts_on=start, ends_on=end))
    audit("Shift assigned", employee.number, after={"shift": shift.name, "start": str(start), "end": str(end)})
    notify("Schedule updated", f"{shift.name} assigned for {start} to {end}.", employee=employee)
    db.session.commit()
    return jsonify(message="Shift assignment saved.")


@web.post("/api/leave")
@login_required
def request_leave():
    data = payload()
    form = validate_form(LeaveForm, data)
    employee = accessible_employee(integer(data.get("employee_id"), "employee"))
    db.session.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    if employee.status != "Active":
        abort(409, "Only active employees can request leave.")
    start, end = form.starts_on.data, form.ends_on.data
    if start < local_date() or end < start or (end - start).days > 365 or start.year != end.year:
        abort(400, "Choose a current or future leave period within one calendar year.")
    if start < employee.hired_on:
        abort(400, "Leave cannot start before the employee's hire date.")
    from .workflow_services import assert_unlocked
    assert_unlocked(employee.id, start, end)
    existing = db.session.scalar(select(LeaveRequest).where(LeaveRequest.employee_id == employee.id,
        LeaveRequest.status.in_(["Pending", "Approved"]), LeaveRequest.starts_on <= end, LeaveRequest.ends_on >= start))
    if existing:
        abort(409, "This leave overlaps an existing pending or approved request.")
    shifts = shift_ranges([employee], start, end)
    days = sum(1 for (_, day), shift in shifts.items() if shift and str(day.weekday()) in shift.weekdays.split(","))
    if not days:
        abort(400, "This date range has no scheduled working days.")
    used = db.session.scalars(select(LeaveRequest).where(LeaveRequest.employee_id == employee.id,
        LeaveRequest.status.in_(["Pending", "Approved"]), LeaveRequest.kind != "Unpaid",
        LeaveRequest.starts_on.between(start.replace(month=1, day=1), start.replace(month=12, day=31)))).all()
    if form.kind.data != "Unpaid" and sum(l.days for l in used) + days > employee.leave_allowance:
        abort(400, "This request exceeds the remaining annual leave allowance.")
    leave = LeaveRequest(employee_id=employee.id, kind=form.kind.data, starts_on=start, ends_on=end, days=days, reason=form.reason.data)
    db.session.add(leave)
    notify("New leave request", f"{employee.name} requested {days} day(s) of {leave.kind.lower()} leave.", hr=True)
    audit("Leave requested", employee.number, after={"start": str(start), "end": str(end), "days": days})
    db.session.commit()
    return jsonify(message="Leave request submitted for HR review.")


@web.post("/api/leave/<int:leave_id>/decision")
@hr_required
def leave_decision(leave_id):
    reference = db.get_or_404(LeaveRequest, leave_id)
    db.session.scalar(select(Employee).where(Employee.id == reference.employee_id).with_for_update())
    leave = db.session.scalar(select(LeaveRequest).where(LeaveRequest.id == leave_id).with_for_update().execution_options(populate_existing=True))
    if not leave:
        abort(404)
    data = payload()
    decision = data.get("decision")
    if decision not in {"Approved", "Rejected"} or leave.status != "Pending":
        abort(409, "Only pending requests can be approved or rejected.")
    if leave.employee.user_id == current_user.id:
        abort(403, "Another HR administrator must review your own leave.")
    reason = text_value(data, "reason", 10, 1000)
    from .workflow_services import assert_unlocked
    assert_unlocked(leave.employee_id, leave.starts_on, leave.ends_on)
    if decision == "Approved" and (leave.employee.status != "Active" or leave.starts_on < leave.employee.hired_on):
        abort(409, "Approve leave only for an active employee and dates on or after their hire date.")
    if decision == "Approved" and db.session.scalar(select(Attendance).where(Attendance.employee_id == leave.employee_id, Attendance.shift_date.between(leave.starts_on, leave.ends_on))):
        abort(409, "Attendance exists during this leave period. Review the request before approving.")
    leave.status, leave.reviewed_by = decision, current_user.id
    leave.review_reason, leave.reviewed_at = reason, utcnow()
    audit("Leave " + decision.lower(), f"Leave {leave.id}", after={"status": decision}, reason=reason)
    notify("Leave " + decision.lower(), f"Your leave for {leave.starts_on} to {leave.ends_on} was {decision.lower()}: {reason[:120]}", employee=leave.employee)
    db.session.commit()
    return jsonify(message=f"Leave request {decision.lower()}.")


@web.post("/api/payroll/preview")
@hr_required
def payroll_preview():
    data = payload()
    employee = db.get_or_404(Employee, integer(data.get("employee_id"), "employee"))
    return jsonify(compute_payroll(employee, data))


@web.post("/api/payroll")
@hr_required
def save_payroll():
    data = payload()
    employee = db.get_or_404(Employee, integer(data.get("employee_id"), "employee"))
    employee = db.session.scalar(select(Employee).where(Employee.id == employee.id).with_for_update()
        .execution_options(populate_existing=True))
    figures = compute_payroll(employee, data)
    start, end = read_date(figures["starts_on"]), read_date(figures["ends_on"])
    overlaps = db.session.scalars(select(Payroll).where(Payroll.employee_id == employee.id,
        Payroll.starts_on <= end, Payroll.ends_on >= start).with_for_update()).all()
    if any(row.status == "Finalized" or row.starts_on != start or row.ends_on != end for row in overlaps):
        abort(409, "This overlaps an existing payroll period or finalized payroll. Review the payroll history.")
    payroll = overlaps[0] if overlaps else None
    status = data.get("status", "Draft")
    if status not in {"Draft", "Finalized"}:
        abort(400, "Select Draft or Finalized.")
    if status == "Finalized":
        if figures["review_issues"]:
            abort(409, "Resolve payroll review items first: " + "; ".join(figures["review_issues"]))
        if data.get("review_confirmed") is not True:
            abort(400, "Confirm that you reviewed attendance, absence policy, unpaid leave and approved overtime before finalizing.")
        figures["reviewed_by"] = current_user.id
        figures["reviewed_at"] = utcnow().isoformat()
    already_exempt = db.session.scalars(select(Payroll).where(Payroll.employee_id == employee.id,
        Payroll.status == "Finalized", Payroll.starts_on >= start.replace(month=1, day=1),
        Payroll.ends_on <= start.replace(month=12, day=31), Payroll.id != (payroll.id if payroll else 0))).all()
    if sum(p.figures.get("non_taxable", 0) for p in already_exempt) + figures["non_taxable"] > 90000:
        abort(400, "These non-taxable earnings exceed the tracked PHP 90,000 annual benefits exemption. Review the taxable classification.")
    if not payroll:
        payroll = Payroll(employee_id=employee.id, starts_on=start, ends_on=end, created_by=current_user.id)
        db.session.add(payroll)
    before = payroll.figures
    payroll.frequency, payroll.figures, payroll.status = figures["frequency"], figures, status
    audit("Payroll " + status.lower(), f"{employee.number} / {start} to {end}", before=before, after=figures)
    if status == "Finalized":
        notify("Your payslip is ready", f"View your payslip for {start} to {end} in My Workspace.", employee=employee)
    db.session.commit()
    return jsonify(message=f"Payroll {status.lower()} saved after server validation.", id=payroll.id)


@web.post("/api/payroll/<int:payroll_id>/reopen")
@super_required
def reopen_payroll(payroll_id):
    payroll = db.get_or_404(Payroll, payroll_id)
    reason = text_value(payload(), "reason", 10, 1000)
    payroll.status = "Draft"
    audit("Finalized payroll reopened", f"Payroll {payroll.id}", before=payroll.figures, reason=reason)
    db.session.commit()
    return jsonify(message="Payroll reopened as a draft. Recalculate and finalize after corrections.")


@web.get("/payslips/<int:payroll_id>.pdf")
@login_required
def payslip(payroll_id):
    payroll = db.get_or_404(Payroll, payroll_id)
    accessible_employee(payroll.employee_id)
    if not current_user.is_hr and payroll.status != "Finalized":
        abort(403, "Your payslip becomes available after payroll is finalized.")
    from .reports import payslip_pdf
    audit("Payslip downloaded", f"Payroll {payroll.id}")
    db.session.commit()
    return send_file(payslip_pdf(payroll), mimetype="application/pdf", as_attachment=True,
        download_name=f"WorkForce-{payroll.employee.number}-{payroll.ends_on}.pdf")


def report_records(kind):
    from .reporting import report_rows
    return report_rows(kind)


@web.get("/reports/<kind>.<format>")
@hr_required
def export_report(kind, format):
    if format not in {"csv", "pdf"}:
        abort(404)
    headers, rows = report_records(kind)
    from .reporting import report_filters
    filters = report_filters()
    audit("Report exported", kind, after={"format": format, "rows": len(rows), **filters.arguments()})
    db.session.commit()
    if format == "csv":
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(headers)
        # Guard spreadsheet formula injection from user-entered fields.
        writer.writerows([["'" + str(cell) if str(cell).startswith(("=", "+", "-", "@", "\t", "\r")) else cell for cell in row] for row in rows])
        return send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv", as_attachment=True, download_name=f"WorkForce-{kind}-{filters.start}-{filters.end}.csv")
    if format == "pdf":
        from .reports import report_pdf
        scope = f"Period: {filters.start} to {filters.end}. Department: {filters.department or 'All'}. Employee search: {filters.term or 'All'}."
        if kind in {"leave", "payroll"}:
            scope += " Includes full saved records overlapping this period."
        if kind == "employees":
            scope += " Current employee profiles."
        return send_file(report_pdf(kind, headers, rows, scope=scope), mimetype="application/pdf", as_attachment=True, download_name=f"WorkForce-{kind}-{filters.start}-{filters.end}.pdf")
    abort(404)


@web.post("/api/settings/rates")
@super_required
def save_rates():
    data = payload()
    rates = data.get("rates")
    if not isinstance(rates, dict) or set(rates) != set(DEFAULT_RATES):
        abort(400, "Provide all existing rate table keys without adding new keys.")
    text_value(rates, "version", 5, 180)
    for key in DEFAULT_RATES:
        if key == "version" or key.endswith("_tax"):
            continue
        money(rates[key], key, minimum=0.0001 if "rate" in key else 1, maximum=1 if "rate" in key else 1000000)
    for key in ["sss", "philhealth"]:
        if float(rates[key + "_min"]) > float(rates[key + "_max"]):
            abort(400, "Contribution floors must be below contribution ceilings.")
    for key in ("monthly_tax", "semi_monthly_tax"):
        rows = rates[key]
        if not isinstance(rows, list) or len(rows) != 6:
            abort(400, "Each withholding table must contain six bracket rows.")
        previous = -1
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                abort(400, "A tax row needs threshold, fixed tax, and rate.")
            threshold, fixed = [money(v, "tax bracket", maximum=10000000) for v in row[:2]]
            rate = money(row[2], "tax bracket rate", maximum=1)
            if threshold <= previous or rate > 1:
                abort(400, "Tax thresholds must increase and rates must be between 0 and 1.")
            previous = threshold
        if rows[0] != [0, 0, 0]:
            abort(400, "The first bracket must be [0, 0, 0].")
    from datetime import date
    from .models import PayrollRateVersion
    from .workflow_services import DEFAULT_POLICY, rate_configuration
    effective = read_date(data.get("effective_from"), "effective date")
    reason = text_value(data, "reason", 10, 1000)
    policy = data.get("policy")
    if not isinstance(policy, dict) or set(policy) != set(DEFAULT_POLICY):
        abort(400, "Provide all payroll policy fields.")
    money(policy["workdays_per_month"], "workdays per month", minimum=1, maximum=31)
    money(policy["hours_per_day"], "hours per workday", minimum=1, maximum=24)
    money(policy["ordinary_ot_multiplier"], "ordinary overtime multiplier", minimum=1, maximum=5)
    for key in ["deduct_lateness", "deduct_undertime", "deduct_absences", "deduct_unpaid_leave"]:
        if not isinstance(policy[key], bool):
            abort(400, "Deduction policies must be true or false.")
    if not isinstance(policy["late_deduction_mode"], str) or policy["late_deduction_mode"] not in {"scheduled_start", "after_grace"}:
        abort(400, "Choose a valid lateness deduction basis.")
    basis = policy["attendance_deduction_basis"]
    if not isinstance(basis, str) or len(basis.strip()) > 1000:
        abort(400, "Enter an attendance deduction policy basis of up to 1,000 characters.")
    if (policy["deduct_lateness"] or policy["deduct_undertime"]) and len(basis.strip()) < 10:
        abort(400, "Record the applicable company policy, agreement or legal basis reviewed by HR before authorizing lateness or undertime deductions.")
    policy["attendance_deduction_basis"] = basis.strip()
    if effective <= date(1900, 1, 1):
        abort(400, "Choose an effective date after 1900-01-01.")
    if db.session.scalar(select(PayrollRateVersion.id).where(PayrollRateVersion.effective_from == effective)):
        abort(409, "A configuration already exists for that effective date. Choose a new effective date.")
    if db.session.scalar(select(Payroll.id).where(Payroll.status == "Finalized", Payroll.ends_on >= effective)):
        abort(409, "This effective date reaches finalized payroll. Choose a later date or arrange controlled reprocessing.")
    if not db.session.scalar(select(PayrollRateVersion.id).limit(1)):
        baseline = rate_configuration(date(1900, 1, 1))
        db.session.add(PayrollRateVersion(effective_from=date(1900, 1, 1), rates=baseline["rates"],
            policy=baseline["policy"], reason="Preserved configuration before effective-date history.", created_by=current_user.id))
    row = PayrollRateVersion(effective_from=effective, rates=rates, policy=policy, reason=reason, created_by=current_user.id)
    db.session.add(row)
    audit("Payroll configuration scheduled", str(effective), after={"rates": rates, "policy": policy}, reason=reason)
    db.session.commit()
    return jsonify(message="Effective payroll configuration saved. Existing payslip snapshots are preserved.")


@web.post("/api/users")
@super_required
def save_user():
    data = payload()
    name = text_value(data, "name", 2, 120)
    email = text_value(data, "email", 5, 160).lower()
    from email_validator import EmailNotValidError, validate_email
    try:
        validate_email(email, check_deliverability=False)
    except EmailNotValidError:
        abort(400, "Enter a valid email address.")
    password = text_value(data, "password", 12, 200)
    role = data.get("role")
    if role not in {"super_admin", "hr_admin"}:
        abort(400, "Create employee portal accounts through the employee directory.")
    if db.session.scalar(select(User).where(User.email == email)):
        abort(409, "A user with this email already exists.")
    db.session.add(User(name=name, email=email, role=role, password_hash=generate_password_hash(password)))
    audit("Administrator created", email, after={"role": role})
    db.session.commit()
    return jsonify(message="Administrator account created.")


@web.post("/api/users/<int:user_id>/access")
@super_required
def update_user_access(user_id):
    user = db.get_or_404(User, user_id)
    data = payload()
    if user.id == current_user.id:
        abort(400, "You cannot change your own access from this form.")
    role = data.get("role")
    if role not in {"super_admin", "hr_admin", "employee"}:
        abort(400, "Select a valid role.")
    if role == "employee" and not user.employee:
        abort(400, "This account needs a linked employee record before it can use the employee role.")
    before = {"role": user.role, "active": user.active}
    user.role = role
    user.active = data.get("active") is True
    audit("User permissions updated", user.email, before=before, after={"role": role, "active": user.active})
    db.session.commit()
    return jsonify(message="User access updated.")


@web.post("/api/password")
@login_required
def change_password():
    data = payload()
    if not check_password_hash(current_user.password_hash, data.get("current_password", "")):
        abort(400, "Your current password is incorrect.")
    current_user.password_hash = generate_password_hash(text_value(data, "new_password", 12, 200))
    audit("Password changed", current_user.email)
    db.session.commit()
    return jsonify(message="Your password has been updated.")
