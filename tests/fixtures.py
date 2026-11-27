"""Synthetic fixtures restricted to isolated automated test databases."""
from datetime import datetime, time, timedelta

from flask import current_app
from sqlalchemy import select
from werkzeug.security import generate_password_hash

from app import db
from app.models import Attendance, Employee, LeaveRequest, Notification, Payroll, ScanLog, Shift, User
from app.services import compute_payroll, local_date, local_now, refresh_attendance, to_utc

TEST_PASSWORD = "WorkForceTest!2026"


def seed_test_records():
    if not current_app.testing or db.engine.dialect.name != "sqlite":
        raise RuntimeError("Fixtures may only be loaded into an isolated SQLite test database.")
    db.create_all()
    if db.session.scalar(select(User).limit(1)):
        return
    admin = User(name="Andrea Santos", email="admin@workforce.com", role="super_admin", password_hash=generate_password_hash(TEST_PASSWORD))
    hr = User(name="Miguel Navarro", email="hr@workforce.com", role="hr_admin", password_hash=generate_password_hash(TEST_PASSWORD))
    user = User(name="Isabella Reyes", email="employee@workforce.com", role="employee", password_hash=generate_password_hash(TEST_PASSWORD))
    db.session.add_all([admin, hr, user])
    morning = Shift(name="Morning", start=time(8), end=time(17), break_minutes=60, grace_minutes=15, weekdays="0,1,2,3,4")
    afternoon = Shift(name="Afternoon", start=time(13), end=time(22), break_minutes=60, grace_minutes=15, weekdays="0,1,2,3,4")
    night = Shift(name="Night", start=time(22), end=time(7), break_minutes=60, grace_minutes=15, weekdays="0,1,2,3,4")
    db.session.add_all([morning, afternoon, night])
    db.session.flush()
    names = ["Isabella Reyes", "Gabriel Cruz", "Sofia Garcia", "Ethan Mendoza", "Olivia Ramos", "Liam Torres", "Amelia Flores", "Noah Villanueva", "Mia Castillo", "Lucas Aquino", "Chloe Bautista", "Elijah Navarro", "Ava Fernandez", "James Santiago", "Emma Dela Cruz", "Daniel Mercado", "Charlotte Lim", "Sebastian Tan", "Harper Gonzales", "Mateo Diaz", "Aria Lopez", "Benjamin Soriano", "Ella Pascual", "Nathan Rivera"]
    departments = ["Engineering"] * 7 + ["Design"] * 4 + ["Marketing"] * 4 + ["Operations"] * 4 + ["Human Resources"] * 3 + ["Finance"] * 2
    positions = {"Engineering": "Software Engineer", "Design": "Product Designer", "Marketing": "Marketing Specialist", "Operations": "Operations Associate", "Human Resources": "HR Specialist", "Finance": "Finance Analyst"}
    day = local_date()
    employees = []
    for index, name in enumerate(names):
        employee = Employee(number=f"WF-{index + 1:04}", name=name,
            email="employee@workforce.com" if not index else name.lower().replace(" ", ".") + "@workforce.com",
            department=departments[index], position=positions[departments[index]], salary=30000 + index * 1250,
            hired_on=day - timedelta(days=120 + index * 35), employment_type="Probationary" if index > 21 else "Full-time",
            status="Active", shift=morning)
        if not index:
            employee.user = user
        db.session.add(employee)
        employees.append(employee)
    db.session.flush()
    for offset in range(7):
        record_day = day - timedelta(days=offset)
        if record_day.weekday() >= 5:
            continue
        for index, employee in enumerate(employees[:19]):
            start = datetime.combine(record_day, time(8)) + timedelta(minutes=(24 if index % 7 == 0 else index % 9))
            if start > local_now():
                continue
            record = Attendance(employee_id=employee.id, shift_id=morning.id, shift_date=record_day,
                time_in=to_utc(start), source="QR Scan")
            record.shift = morning
            end = datetime.combine(record_day, time(17)) + timedelta(minutes=index % 4 * 10)
            if offset > 0 or index < 5:
                if end <= local_now():
                    record.time_out = to_utc(end)
            refresh_attendance(record)
            db.session.add(record)
            if offset == 0:
                db.session.add(ScanLog(employee_id=employee.id, actor_id=hr.id, outcome="Time In", detail=f"{employee.name} successfully clocked in.", created_at=record.time_in, device="Automated test fixture"))
    for index in [19, 20]:
        db.session.add(LeaveRequest(employee_id=employees[index].id, kind="Vacation" if index == 19 else "Sick",
            starts_on=day, ends_on=day, days=1, reason="Synthetic approved leave for local testing.", status="Approved", reviewed_by=hr.id))
    future = day + timedelta(days=4)
    while future.weekday() >= 5:
        future += timedelta(days=1)
    for index in [2, 5, 9, 12]:
        db.session.add(LeaveRequest(employee_id=employees[index].id, kind="Vacation", starts_on=future,
            ends_on=future + timedelta(days=1), days=1 if future.weekday() == 4 else 2,
            reason="Family commitment. Requesting time off in advance.", status="Pending"))
    prior = day.replace(day=1) - timedelta(days=1)
    for employee in employees[:8]:
        data = {"starts_on": prior.replace(day=1).isoformat(), "ends_on": prior.isoformat(), "frequency": "monthly", "salary": str(employee.salary)}
        figures = compute_payroll(employee, data)
        db.session.add(Payroll(employee_id=employee.id, starts_on=prior.replace(day=1), ends_on=prior,
            frequency="monthly", status="Finalized", figures=figures, created_by=admin.id))
    db.session.add_all([
        Notification(user_id=admin.id, title="Your workspace is ready", message="Welcome to WorkForce. These are synthetic records for your local test run."),
        Notification(user_id=admin.id, title="4 leave requests need review", message="Open Leave Management to review upcoming time off."),
        Notification(user_id=user.id, title="Your payslip is ready", message="Your sample payslip is available in My Workspace."),
    ])
    db.session.commit()
