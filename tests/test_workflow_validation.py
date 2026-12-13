"""Regressions for request recovery and historical schedule protection."""
import unittest
from copy import deepcopy
from datetime import timedelta

from sqlalchemy import event, func, select

from app import db
from app.models import AuditLog, Employee, LeaveRequest, Notification, OvertimeRequest, Payroll, PayrollRateVersion, Shift, ShiftAssignment, User
from app.services import DEFAULT_RATES, local_date, notify
from app.workflow_services import DEFAULT_POLICY, dtr
from tests import test_workforce as baseline
from tests import test_workflows as workflow_baseline
from tests.fixtures import TEST_PASSWORD


class WorkflowValidationTests(unittest.TestCase):
    setUp = baseline.WorkForceTests.setUp
    tearDown = baseline.WorkForceTests.tearDown
    csrf = baseline.WorkForceTests.csrf
    login = baseline.WorkForceTests.login
    post = baseline.WorkForceTests.post
    as_role = baseline.WorkForceTests.as_role
    payroll_data = baseline.WorkForceTests.payroll_data
    recorded_shift = workflow_baseline.WorkflowTests.recorded_shift

    def test_cancelled_overtime_can_be_resubmitted_without_losing_previous_reason(self):
        employee = self.employee
        employee.user = User(name=employee.name, email=employee.email, role="employee", password_hash=db.session.scalar(
            select(User.password_hash).where(User.email == "employee@workforce.com")))
        db.session.commit()
        record = self.recorded_shift(employee=employee, day=local_date() - timedelta(days=1), overtime=90)
        self.as_role(employee.email)
        data = {"attendance_id": record.id, "requested_minutes": 60, "reason": "Completed the initial client support assignment."}
        self.assertEqual(self.post("/api/overtime", data).status_code, 200)
        row = db.session.scalar(select(OvertimeRequest).where(OvertimeRequest.attendance_id == record.id))
        request_id, old_reason = row.id, row.reason
        cancel_reason = "I need to correct the number of minutes requested."
        self.assertEqual(self.post(f"/api/requests/overtime/{request_id}/cancel", {"reason": cancel_reason}).status_code, 200)
        result = self.post("/api/overtime", dict(data, requested_minutes=45, reason="Corrected the request to the verified client support time."))
        self.assertEqual(result.status_code, 200, result.json)
        row = db.session.get(OvertimeRequest, request_id)
        self.assertEqual((row.status, row.requested_minutes, row.approved_minutes), ("Pending", 45, 0))
        self.assertIsNone(row.reviewed_by)
        self.assertIsNone(row.reviewed_at)
        self.assertIsNone(row.review_reason)
        self.assertEqual(db.session.scalar(select(func.count()).select_from(OvertimeRequest).where(
            OvertimeRequest.attendance_id == record.id)), 1)
        log = db.session.scalar(select(AuditLog).where(AuditLog.action == "Overtime resubmitted"))
        self.assertEqual(log.before["reason"], old_reason)
        self.assertEqual(log.before["review_reason"], cancel_reason)
        self.assertEqual(log.before["status"], "Cancelled")
        self.assertEqual(self.post("/api/overtime", data).status_code, 409)
        self.as_role("hr@workforce.com")
        self.assertEqual(self.post(f"/api/requests/overtime/{request_id}/decision", {
            "decision": "Approved", "approved_minutes": 45, "reason": "Confirmed the corrected time with the employee's supervisor."}).status_code, 200)
        preview = self.post("/api/payroll/preview", self.payroll_data(employee_id=employee.id,
            starts_on=str(record.shift_date), ends_on=str(record.shift_date), use_all_approved_ot=True))
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual(preview.json["approved_overtime_available"], .75)

    def test_resubmission_preserves_rejected_decisions_and_checks_current_attendance(self):
        record = self.recorded_shift(overtime=60)
        data = {"attendance_id": record.id, "requested_minutes": 30, "reason": "Client support needed overtime for this recorded shift."}
        self.assertEqual(self.post("/api/overtime", data).status_code, 200)
        row = db.session.scalar(select(OvertimeRequest).where(OvertimeRequest.attendance_id == record.id))
        self.assertEqual(self.post(f"/api/requests/overtime/{row.id}/decision", {
            "decision": "Rejected", "reason": "The supervisor did not authorize this overtime request."}).status_code, 200)
        self.assertEqual(self.post("/api/overtime", data).status_code, 409)
        row.status = "Cancelled"
        record.time_out = None
        db.session.commit()
        self.assertEqual(self.post("/api/overtime", data).status_code, 400)
        self.assertEqual(db.session.get(OvertimeRequest, row.id).status, "Cancelled")
        actor_id = db.session.scalar(select(User.id).where(User.email == "admin@workforce.com"))
        db.session.add(Payroll(employee_id=self.employee_id, starts_on=record.shift_date, ends_on=record.shift_date,
            frequency="monthly", figures={}, status="Finalized", created_by=actor_id))
        db.session.commit()
        self.assertEqual(self.post("/api/overtime", data).status_code, 409)

    def test_notifications_reach_only_active_recipients_without_loading_directory(self):
        employee = db.session.scalar(select(Employee).where(Employee.email == "employee@workforce.com"))
        expected = set(db.session.scalars(select(User.id)))
        for index in range(500):
            db.session.add(User(name=f"Unrelated account {index}", email=f"unrelated-{index}@example.com",
                password_hash="unused-test-hash", role="employee", active=True))
        db.session.add(User(name="Inactive HR", email="inactive-hr@example.com", password_hash="unused-test-hash",
            role="hr_admin", active=False))
        db.session.commit()
        # Expunging makes unintended loading of the 500 unrelated accounts visible.
        employee.user_id  # Keep the recipient identifier available after detach.
        db.session.expunge_all()
        loaded = []
        def remember_load(user, context):
            loaded.append(user.id)
        event.listen(User, "load", remember_load)
        try:
            notify("Targeted attendance update", "Attendance was recorded.", employee=employee, hr=True)
            db.session.commit()
        finally:
            event.remove(User, "load", remember_load)
        recipients = set(db.session.scalars(select(Notification.user_id).where(
            Notification.title == "Targeted attendance update")))
        self.assertEqual(recipients, expected)
        self.assertLessEqual(len(loaded), len(expected))
        self.assertTrue(set(loaded).issubset(expected))
        notify("No target", "No employee or HR recipients were supplied.")
        db.session.commit()
        self.assertEqual(db.session.scalar(select(func.count()).select_from(Notification).where(Notification.title == "No target")), 0)

    def test_backdated_schedule_cannot_change_historical_absence_to_rest_day(self):
        day = local_date() - timedelta(days=1)
        self.employee.hired_on = day - timedelta(days=30)
        db.session.commit()
        before = dtr(self.employee, day, day)["rows"][0]["status"]
        self.assertEqual(before, "Absent")
        response = self.post("/api/schedules", {"employee_id": self.employee_id, "shift_id": self.shift.id,
            "starts_on": str(day), "ends_on": str(day)})
        self.assertEqual(response.status_code, 400, response.json)
        self.assertEqual(dtr(self.employee, day, day)["rows"][0]["status"], before)

    def test_current_schedule_is_allowed_but_inactive_and_pre_hire_are_blocked(self):
        today = local_date()
        data = {"employee_id": self.employee_id, "shift_id": self.shift.id,
            "starts_on": str(today), "ends_on": str(today)}
        self.employee.hired_on = today + timedelta(days=2)
        db.session.commit()
        self.assertEqual(self.post("/api/schedules", data).status_code, 400)
        self.employee.hired_on, self.employee.status = today, "Inactive"
        db.session.commit()
        self.assertEqual(self.post("/api/schedules", data).status_code, 409)
        self.employee.status = "Active"
        db.session.commit()
        self.assertEqual(self.post("/api/schedules", data).status_code, 200)

    def test_leave_checks_employment_before_request_and_again_before_approval(self):
        day = local_date() + timedelta(days=1)
        data = {"employee_id": self.employee_id, "kind": "Vacation", "starts_on": str(day),
            "ends_on": str(day), "reason": "Requesting leave for an upcoming personal appointment."}
        self.employee.hired_on = day + timedelta(days=1)
        db.session.commit()
        self.assertEqual(self.post("/api/leave", data).status_code, 400)
        self.employee.hired_on, self.employee.status = local_date(), "Inactive"
        db.session.commit()
        self.assertEqual(self.post("/api/leave", data).status_code, 409)
        self.employee.status = "Active"
        db.session.commit()
        self.assertEqual(self.post("/api/leave", data).status_code, 200)
        row = db.session.scalar(select(LeaveRequest).where(LeaveRequest.employee_id == self.employee_id))
        decision = {"decision": "Approved", "reason": "Confirmed coverage and annual leave availability."}
        self.employee.status = "Inactive"
        db.session.commit()
        self.assertEqual(self.post(f"/api/leave/{row.id}/decision", decision).status_code, 409)
        self.employee.status, self.employee.hired_on = "Active", day + timedelta(days=1)
        db.session.commit()
        self.assertEqual(self.post(f"/api/leave/{row.id}/decision", decision).status_code, 409)
        self.assertEqual(db.session.get(LeaveRequest, row.id).status, "Pending")
        self.assertEqual(self.post(f"/api/leave/{row.id}/decision", dict(decision, decision="Rejected")).status_code, 200)

    def test_invalid_integer_grace_is_rejected_without_creating_shifts_or_audit(self):
        shifts_before = db.session.scalar(select(func.count()).select_from(Shift))
        logs_before = db.session.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "Shift created"))
        data = {"name": "Validated shift", "start": "08:00", "end": "17:00", "break_minutes": 60,
            "weekdays": "0,1,2,3,4"}
        for value in [True, False, 15.9, 15.0, "1e1", "15.0", "1_5", [], {}, None, ""]:
            with self.subTest(grace=value):
                response = self.post("/api/shifts", dict(data, grace_minutes=value))
                self.assertEqual(response.status_code, 400, response.json)
        self.assertEqual(db.session.scalar(select(func.count()).select_from(Shift)), shifts_before)
        self.assertEqual(db.session.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "Shift created")), logs_before)
        # Form submissions arrive as strings; whitespace and explicit signs work.
        response = self.post("/api/shifts", dict(data, grace_minutes=" +15 ", break_minutes="+60"))
        self.assertEqual(response.status_code, 200, response.json)
        saved = db.session.scalar(select(Shift).where(Shift.name == "Validated shift"))
        self.assertEqual((saved.grace_minutes, saved.break_minutes), (15, 60))
        self.assertEqual(self.post("/api/shifts", dict(data, grace_minutes="-1")).status_code, 400)

    def test_invalid_employee_identifiers_cannot_silently_target_another_record(self):
        assignments_before = db.session.scalar(select(func.count()).select_from(ShiftAssignment))
        logs_before = db.session.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "Shift assigned"))
        day = local_date() + timedelta(days=1)
        data = {"shift_id": self.shift.id, "starts_on": str(day), "ends_on": str(day)}
        for value in [True, False, self.employee_id + .9, float(self.employee_id), f"{self.employee_id}.0",
                      f"{self.employee_id}e0", [], {}, None]:
            with self.subTest(employee_id=value):
                response = self.post("/api/schedules", dict(data, employee_id=value))
                self.assertEqual(response.status_code, 400, response.json)
        self.assertEqual(db.session.scalar(select(func.count()).select_from(ShiftAssignment)), assignments_before)
        self.assertEqual(db.session.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "Shift assigned")), logs_before)
        response = self.post("/api/schedules", dict(data, employee_id=f" +{self.employee_id} "))
        self.assertEqual(response.status_code, 200, response.json)
        assignment = db.session.scalar(select(ShiftAssignment).where(ShiftAssignment.employee_id == self.employee_id))
        self.assertEqual(assignment.starts_on, day)

    def test_long_valid_email_can_be_created_and_log_in_without_truncated_audit(self):
        email = "employee.records." + "a" * 40 + "@" + "b" * 40 + ".example.com"
        self.assertGreater(len(email), 80)
        self.assertLess(len(email), 160)
        # SQLite does not enforce VARCHAR lengths. Require the MySQL-compatible
        # width so this workflow cannot pass SQLite then fail on MySQL commit.
        self.assertEqual(AuditLog.__table__.c.entity.type.length, 255)
        response = self.post("/api/users", {"name": "Long email administrator", "email": email,
            "password": TEST_PASSWORD, "role": "hr_admin"})
        self.assertEqual(response.status_code, 200, response.json)
        user = db.session.scalar(select(User).where(User.email == email))
        user_id = user.id
        created = db.session.scalar(select(AuditLog).where(AuditLog.action == "Administrator created", AuditLog.entity == email))
        self.assertIsNotNone(created)
        self.as_role(email)
        self.assertEqual(self.post("/logout").status_code, 302)
        logs = db.session.scalars(select(AuditLog).where(AuditLog.actor_id == user_id,
            AuditLog.action.in_(["Signed in", "Signed out"])).order_by(AuditLog.id)).all()
        self.assertEqual([(row.action, row.entity) for row in logs], [
            ("Signed in", "User " + email), ("Signed out", "User " + email)])

    def test_tax_rate_above_one_is_rejected_before_saving_and_small_rate_is_preserved(self):
        versions_before = db.session.scalar(select(func.count()).select_from(PayrollRateVersion))
        audits_before = db.session.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "Payroll configuration scheduled"))
        effective = local_date() + timedelta(days=1)
        data = {"effective_from": str(effective), "policy": deepcopy(DEFAULT_POLICY),
            "reason": "Verified the applicable tax schedules before changing the configuration."}
        for table in ("monthly_tax", "semi_monthly_tax"):
            for invalid_rate in (1.004, "1.004"):
                with self.subTest(table=table, rate=invalid_rate):
                    rates = deepcopy(DEFAULT_RATES)
                    rates[table][1][2] = invalid_rate
                    response = self.post("/api/settings/rates", dict(data, rates=rates))
                    self.assertEqual(response.status_code, 400, response.json)
        self.assertEqual(db.session.scalar(select(func.count()).select_from(PayrollRateVersion)), versions_before)
        self.assertEqual(db.session.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "Payroll configuration scheduled")), audits_before)
        rates = deepcopy(DEFAULT_RATES)
        rates["monthly_tax"][1][2] = .002675
        response = self.post("/api/settings/rates", dict(data, rates=rates))
        self.assertEqual(response.status_code, 200, response.json)
        saved = db.session.scalar(select(PayrollRateVersion).where(PayrollRateVersion.effective_from == effective))
        self.assertEqual(saved.rates["monthly_tax"][1][2], .002675)
        self.assertEqual(saved.rates["semi_monthly_tax"], rates["semi_monthly_tax"])
