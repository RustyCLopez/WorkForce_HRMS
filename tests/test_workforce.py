import io
import re
import unittest
from tempfile import TemporaryDirectory
from calendar import monthrange
from datetime import datetime, time, timedelta
from unittest.mock import patch

from flask.testing import FlaskClient
from flask import has_request_context
from PIL import Image

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, TimeoutError as DatabaseTimeoutError
from werkzeug.security import generate_password_hash

from app import create_app, db
from app.models import Attendance, AuditLog, Employee, LeaveRequest, Payroll, QRToken, ScanLog, Shift, User
from tests.fixtures import TEST_PASSWORD, seed_test_records
from tests.clock import frozen_time
from app.services import local_date, to_utc


class IsolatedRequestClient(FlaskClient):
    def open(self, *args, **kwargs):
        # A distinct app context per HTTP request matches the real server lifecycle.
        # The test's outer context is used only for database fixture inspection.
        with self.application.app_context():
            response = super().open(*args, **kwargs)
        db.session.expire_all()
        return response


class WorkForceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(frozen_time())
        media_directory = self.enterContext(TemporaryDirectory(prefix="workforce-photos-"))
        self.app = create_app({"TESTING": True, "MEDIA_ROOT": media_directory, "SECRET_KEY": "testing-key-with-at-least-32-characters",
            "SQLALCHEMY_DATABASE_URI": "sqlite://", "QR_BASE_URL": "http://192.168.1.20:5000"})
        self.context = self.app.app_context()
        self.context.push()
        self.app.test_client_class = IsolatedRequestClient
        seed_test_records()
        self.client = self.app.test_client()
        self.login("admin@workforce.com")
        self.shift = db.session.scalar(select(Shift).where(Shift.name == "Morning"))
        self.shift.weekdays = "0,1,2,3,4,5,6"
        self.employee = Employee(number="WF-TEST", name="Test Person", email="test.person@example.com",
            department="Testing", position="QA Engineer", salary=30000, hired_on=local_date().replace(day=1), shift=self.shift)
        db.session.add(self.employee)
        db.session.commit()
        self.employee_id = self.employee.id

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        self.context.pop()

    def csrf(self):
        html = self.client.get("/login" if not self.signed_in else "/dashboard", follow_redirects=True).get_data(as_text=True)
        return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)

    def login(self, email):
        self.signed_in = False
        token = self.csrf()
        result = self.client.post("/login", data={"email": email, "password": TEST_PASSWORD, "csrf_token": token})
        self.assertEqual(result.status_code, 302, result.get_data(as_text=True)[:300])
        self.signed_in = True

    def post(self, url, data=None, client=None):
        client = client or self.client
        return client.post(url, json=data or {}, headers={"X-CSRFToken": self.csrf()})

    def as_role(self, email):
        self.post("/logout")
        self.login(email)

    def payroll_data(self, **kwargs):
        start = local_date().replace(day=1)
        data = {"employee_id": self.employee_id, "salary": 30000, "frequency": "monthly",
                "starts_on": str(start), "ends_on": str(start.replace(day=monthrange(start.year,start.month)[1])), "status": "Draft"}
        data.update(kwargs)
        return data

    def test_all_admin_screens_render(self):
        for page in ["/dashboard", "/employees", "/attendance", "/schedules", "/leave", "/payroll", "/reports", "/scan-history", "/audit", "/settings"]:
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertEqual(response.status_code, 200, response.get_data(as_text=True)[:500])
        self.assertEqual(self.client.get("/not-a-module").status_code, 404)

    def test_workspace_navigation_shortcuts_and_titles_match_each_role(self):
        for email, role in [("admin@workforce.com", "super_admin"), ("hr@workforce.com", "hr_admin"), ("employee@workforce.com", "employee")]:
            with self.subTest(role=role):
                self.as_role(email)
                path = "/portal" if role == "employee" else "/dashboard"
                html = self.client.get(path).get_data(as_text=True)
                nav = re.search(r'<aside.*?</aside>', html, re.S).group(0)
                self.assertIn('href="/profile"', nav)
                self.assertEqual('href="/settings"' in nav, role == "super_admin")
                self.assertEqual('href="/audit"' in nav, role == "super_admin")
                self.assertIn("workspace.css", html)
                self.assertIn("workspace.js", html)
                if role == "employee":
                    self.assertIn('aria-label="Employee shortcuts"', html)
                    self.assertIn("Your attendance", html)
                    self.assertNotIn("Test Person", html)
                    for page, title in [("attendance", "My Attendance"), ("schedules", "My Schedule"), ("leave", "My Leave"), ("payroll", "My Payslips")]:
                        response = self.client.get('/' + page)
                        self.assertIn(f"<h1>{title}</h1>", response.get_data(as_text=True))
                elif role == "hr_admin":
                    self.assertIn("Plan team schedules", html)
                    self.assertNotIn("Manage user access", html)
                else:
                    self.assertIn("Manage user access", html)

    def test_csrf_and_logged_out_api_protection(self):
        self.assertEqual(self.client.post("/api/employees", json={}).status_code, 400)
        outsider = self.app.test_client()
        response = outsider.get("/api/snapshot")
        self.assertEqual(response.status_code, 401)
        self.assertIn("error", response.json)

    def test_database_outage_during_login_recovers_without_losing_session(self):
        visitor = self.app.test_client()
        page = visitor.get("/login").get_data(as_text=True)
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)
        credentials = {"email": "admin@workforce.com", "password": TEST_PASSWORD, "csrf_token": csrf}
        outage = OperationalError("private query", None, Exception(2003, "connection refused"))
        with patch.object(db.session, "scalar", side_effect=outage):
            response = visitor.post("/login", data=credentials)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["Retry-After"], "15")
        html = response.get_data(as_text=True)
        self.assertIn("Database connection unavailable", html)
        self.assertIn("Start MySQL in XAMPP", html)
        self.assertNotIn("private query", html)
        self.assertNotIn("overloaded", html)
        self.assertEqual(visitor.post("/login", data=credentials).status_code, 302)

    def test_signed_in_database_outage_preserves_assets_and_recovers(self):
        outage = OperationalError("private query", None, Exception(2003, "connection refused"))
        with patch.object(db.session, "get", side_effect=outage) as lookup:
            response = self.client.get("/dashboard")
            self.assertEqual(response.status_code, 503)
            self.assertIn("Database connection unavailable", response.get_data(as_text=True))
            self.assertEqual(lookup.call_count, 1)
            asset = self.client.get("/static/style.css")
            self.assertEqual(asset.status_code, 200)
            asset.close()
            self.assertEqual(lookup.call_count, 1)
            response = self.client.get("/api/snapshot")
            self.assertEqual(response.status_code, 503)
            self.assertTrue(response.json["retryable"])
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/api/snapshot").status_code, 200)

    def test_database_pool_timeout_uses_retry_page(self):
        with patch("app.routes.dashboard_data", side_effect=DatabaseTimeoutError("pool unavailable")):
            response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 503)
        self.assertIn("Try again", response.get_data(as_text=True))

    def test_error_pages_do_not_query_an_unavailable_database(self):
        outage = OperationalError("private query", None, Exception(2003, "connection refused"))
        with patch.object(db.session, "get", side_effect=outage) as lookup:
            expired_form = self.client.post("/logout", data={})
            self.assertEqual(expired_form.status_code, 400)
            self.assertIn('data-authenticated="false"', expired_form.get_data(as_text=True))
            missing_page = self.client.get("/missing/page")
            self.assertEqual(missing_page.status_code, 404)
            self.assertEqual(missing_page.headers["Cache-Control"], "no-store")
            self.assertEqual(lookup.call_count, 0)

    def test_startup_database_check_handles_unavailable_database(self):
        runner = self.app.test_cli_runner()
        outage = OperationalError("private query", None, Exception(2003, "private driver details"))
        with patch.object(db.session, "execute", side_effect=outage):
            result = runner.invoke(args=["check-db"])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Start MySQL in XAMPP", result.output)
        self.assertNotIn("private driver details", result.output)
        self.assertNotIn("private query", result.output)
        self.assertEqual(runner.invoke(args=["check-db"]).exit_code, 0)

    def test_role_access_and_personal_data_isolation(self):
        self.as_role("employee@workforce.com")
        for page in ["/portal", "/attendance", "/schedules", "/leave", "/payroll"]:
            self.assertEqual(self.client.get(page).status_code, 200, page)
        self.assertEqual(self.client.get("/employees").status_code, 403)
        self.assertEqual(self.client.get(f"/api/employees/{self.employee_id}").status_code, 403)
        self.assertEqual(self.post("/api/payroll/preview", self.payroll_data()).status_code, 403)
        self.assertEqual(self.post("/api/scan", {"token": "bad"}).status_code, 403)
        self.assertEqual(self.client.get("/reports/payroll.csv").status_code, 403)
        body = self.client.get("/api/snapshot").json
        self.assertNotIn("counts", body)
        own = db.session.scalar(select(Employee).where(Employee.email == "employee@workforce.com"))
        self.assertEqual(self.client.get(f"/api/employees/{own.id}").status_code, 200)
        self.assertEqual(self.client.get("/id/" + own.public_id).status_code, 200)
        public_body = self.client.get("/id/" + own.public_id).get_data(as_text=True)
        self.assertNotIn(own.email, public_body)
        self.assertNotIn("salary", public_body.lower())

    def test_hr_cannot_change_system_permissions(self):
        self.as_role("hr@workforce.com")
        self.assertEqual(self.client.get("/settings").status_code, 403)
        self.assertEqual(self.client.get("/audit").status_code, 403)
        self.assertEqual(self.post("/api/users", {}).status_code, 403)
        self.assertEqual(self.post("/api/settings/rates", {}).status_code, 403)

    def test_employee_validation_create_update_and_deactivate(self):
        data = {"number": "WF-NEW", "name": " New Employee ", "email": "new.person@example.com",
            "department": "Engineering", "position": "Developer", "hired_on": str(local_date()),
            "salary": "32000", "shift_id": str(self.shift.id), "employment_type": "Full-time", "status": "Active", "password": "SafeInitialPassword!"}
        bad = dict(data, email="broken-email")
        self.assertEqual(self.post("/api/employees", bad).status_code, 400)
        response = self.post("/api/employees", data)
        self.assertEqual(response.status_code, 200, response.json)
        employee_id = response.json["id"]
        created = db.session.get(Employee, employee_id)
        self.assertEqual(created.name, "New Employee")
        self.assertNotEqual(created.user.password_hash, data["password"])
        self.assertEqual(self.post("/api/employees", data).status_code, 409)
        data["name"] = "Updated Employee"
        self.assertEqual(self.post(f"/api/employees/{employee_id}", data).status_code, 200)
        self.assertEqual(self.post(f"/api/employees/{employee_id}/deactivate").status_code, 200)
        self.assertFalse(db.session.get(Employee, employee_id).user.active)

    def test_qr_in_out_replay_cooldown_expiry_and_completed_shift(self):
        now = datetime(2026, 11, 26, 8, 1)
        with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
            issued = self.post(f"/api/qr/{self.employee_id}").json
            self.assertTrue(issued["image"].startswith("data:image/svg+xml;base64,"))
            first = self.post("/api/scan", {"token": issued["token"]})
            self.assertEqual(first.json["outcome"], "Time In", first.json)
            replay = self.post("/api/scan", {"token": issued["token"]})
            self.assertEqual(replay.json["outcome"], "Duplicate")
            refreshed = self.post(f"/api/qr/{self.employee_id}").json
            cooldown = self.post("/api/scan", {"token": refreshed["token"]})
            self.assertEqual(cooldown.json["outcome"], "Cooldown")
        later = now + timedelta(seconds=65)
        with patch("app.services.local_now", return_value=later), patch("app.services.utcnow", return_value=to_utc(later)):
            second = self.post("/api/scan", {"token": refreshed["token"]})
            self.assertEqual(second.json["outcome"], "Time Out", second.json)
            third_qr = self.post(f"/api/qr/{self.employee_id}").json
            third = self.post("/api/scan", {"token": third_qr["token"]})
            self.assertEqual(third.json["outcome"], "Duplicate")
            qr_record = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id, QRToken.revoked.is_(False)))
            qr_record.expires_at = to_utc(later) - timedelta(seconds=1)
            db.session.commit()
            self.assertEqual(self.post("/api/scan", {"token": third_qr["token"]}).json["outcome"], "Expired")
        self.assertEqual(db.session.query(Attendance).filter_by(employee_id=self.employee_id).count(), 1)
        self.assertEqual(db.session.query(ScanLog).filter_by(employee_id=self.employee_id).count(), 6)

    def test_employee_profile_links_existing_login_without_resetting_password(self):
        account = User(name="Employee", email="new.login@example.com", role="employee",
            password_hash=generate_password_hash("ExistingAccountPassword!"), active=True)
        db.session.add(account)
        db.session.commit()
        account_id, original_hash = account.id, account.password_hash
        data = {"number": "WF-LINKED", "name": "Linked Employee", "email": account.email,
            "department": "Engineering", "position": "Developer", "hired_on": str(local_date()),
            "salary": "32000", "shift_id": self.shift.id, "employment_type": "Full-time", "status": "Active", "password": ""}
        response = self.post("/api/employees", data)
        self.assertEqual(response.status_code, 200, response.json)
        employee = db.session.get(Employee, response.json["id"])
        self.assertEqual(employee.user_id, account_id)
        self.assertEqual(employee.user.password_hash, original_hash)
        self.assertEqual(employee.user.name, "Linked Employee")
        self.assertEqual(employee.user.role, "employee")
        self.assertEqual(db.session.query(User).filter_by(email=data["email"]).count(), 1)

    def test_employee_profile_cannot_claim_administrator_login(self):
        data = {"number": "WF-CLAIM", "name": "Employee", "email": "hr@workforce.com",
            "department": "Engineering", "position": "Developer", "hired_on": str(local_date()),
            "salary": "32000", "shift_id": self.shift.id, "employment_type": "Full-time", "status": "Active", "password": ""}
        self.assertEqual(self.post("/api/employees", data).status_code, 409)
        self.assertEqual(db.session.query(Employee).filter_by(number="WF-CLAIM").count(), 0)

    def test_invalid_and_regenerated_qr_rejected_and_logged(self):
        self.assertEqual(self.post("/api/scan", {"token": "invalid-data"}).status_code, 422)
        old = self.post(f"/api/qr/{self.employee_id}").json
        self.post(f"/api/qr/{self.employee_id}")
        self.assertEqual(self.post("/api/scan", {"token": old["token"]}).json["outcome"], "Invalid")

    def test_overnight_shift_uses_original_shift_date(self):
        night = db.session.scalar(select(Shift).where(Shift.name == "Night"))
        night.weekdays = "0,1,2,3,4,5,6"
        self.employee.shift = night
        db.session.commit()
        now = datetime(2026, 11, 25, 22, 1)
        with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            self.assertEqual(self.post("/api/scan", {"token": token}).json["outcome"], "Time In")
        later = datetime(2026, 11, 26, 7)
        with patch("app.services.local_now", return_value=later), patch("app.services.utcnow", return_value=to_utc(later)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            self.assertEqual(self.post("/api/scan", {"token": token}).json["outcome"], "Time Out")
        record = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
        self.assertEqual(str(record.shift_date), "2026-11-25")
        self.assertGreater(record.worked_minutes, 400)

    def phone_card(self, token, visitor=None):
        visitor = visitor or self.app.test_client()
        response = visitor.get(f"/verify/{token}")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
        return visitor, csrf, html

    def test_phone_id_time_in_out_and_system_roster_without_hr_login(self):
        now = datetime(2026, 11, 26, 8, 5)
        with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            endpoint = f"/api/phone/attendance/{token}"
            visitor, csrf, html = self.phone_card(token)
            self.assertIn("Test Person", html)
            self.assertIn("WF-TEST", html)
            self.assertNotIn("test.person@example.com", html)
            self.assertNotIn("HR sign in", html)
            self.assertIn("phone.js", html)
            self.assertEqual(db.session.query(Attendance).filter_by(employee_id=self.employee_id).count(), 0)
            state = visitor.get(endpoint).json["state"]
            self.assertTrue(state["can_time_in"])
            self.assertFalse(state["can_time_out"])
            self.assertEqual(visitor.post(endpoint, json={"action": "Time In"}).status_code, 400)
            result = visitor.post(endpoint, json={"action": "Time In", "employee_id": 1, "time_in": "2000-01-01T00:00:00"}, headers={"X-CSRFToken": csrf})
            self.assertEqual(result.status_code, 200, result.json)
            self.assertEqual(result.json["outcome"], "Time In")
            self.assertEqual(result.json["state"]["time_in"], to_utc(now).isoformat() + "Z")
            self.assertFalse(result.json["state"]["qr_ready"])
            record = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
            self.assertEqual(record.source, "Phone QR")
            self.assertIsNone(record.time_out)
            log = db.session.scalar(select(ScanLog).where(ScanLog.employee_id == self.employee_id))
            self.assertIsNone(log.actor_id)
            self.assertEqual(visitor.post(endpoint, json={"action": "Time Out"}, headers={"X-CSRFToken": csrf}).status_code, 422)
            self.assertEqual(visitor.get(f"/verify/{token}").status_code, 200)
            other_phone = self.app.test_client()
            self.assertEqual(other_phone.get(f"/verify/{token}").status_code, 410)
            self.assertEqual(other_phone.get(endpoint).status_code, 410)
            self.assertEqual(visitor.get("/api/snapshot").status_code, 401)
            roster = self.client.get("/api/attendance/live?date=2026-11-26").json["html"]
            self.assertIn("Test Person", roster)
            self.assertIn("08:05:00 AM", roster)
        during_cooldown = now + timedelta(seconds=30)
        with patch("app.services.local_now", return_value=during_cooldown), patch("app.services.utcnow", return_value=to_utc(during_cooldown)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            endpoint = f"/api/phone/attendance/{token}"
            visitor, csrf, _ = self.phone_card(token, visitor)
            state = visitor.get(endpoint).json["state"]
            self.assertFalse(state["can_time_out"])
            self.assertEqual(state["cooldown_seconds"], 30)
            response = visitor.post(endpoint, json={"action": "Time Out"}, headers={"X-CSRFToken": csrf})
            self.assertEqual(response.json["outcome"], "Cooldown")
        later = now + timedelta(seconds=65)
        with patch("app.services.local_now", return_value=later), patch("app.services.utcnow", return_value=to_utc(later)):
            self.assertTrue(visitor.get(endpoint).json["state"]["can_time_out"])
            wrong_action = visitor.post(endpoint, json={"action": "Time In"}, headers={"X-CSRFToken": csrf})
            self.assertEqual(wrong_action.status_code, 422)
            self.assertEqual(wrong_action.json["outcome"], "Conflict")
            response = visitor.post(endpoint, json={"action": "Time Out"}, headers={"X-CSRFToken": csrf})
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json["state"]["time_out"], to_utc(later).isoformat() + "Z")
            self.assertEqual(response.json["state"]["status"], "Shift completed")
            self.assertEqual(db.session.query(Attendance).filter_by(employee_id=self.employee_id).count(), 1)
            roster = self.client.get("/api/attendance/live?date=2026-11-26").json["html"]
        self.assertIn("08:06:05 AM", roster)

    def test_phone_qr_expiry_revocation_and_input_validation(self):
        token = self.post(f"/api/qr/{self.employee_id}").json["token"]
        visitor, csrf, _ = self.phone_card(token)
        endpoint = f"/api/phone/attendance/{token}"
        for action in [None, [], {}, "other"]:
            response = visitor.post(endpoint, json={"action": action}, headers={"X-CSRFToken": csrf})
            self.assertEqual(response.status_code, 400)
        self.post(f"/api/qr/{self.employee_id}")
        self.assertEqual(visitor.get(endpoint).status_code, 410)
        self.assertNotIn("WF-TEST", visitor.get(f"/verify/{token}").get_data(as_text=True))
        fresh = self.post(f"/api/qr/{self.employee_id}").json["token"]
        visitor, csrf, _ = self.phone_card(fresh, visitor)
        qr = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id, QRToken.revoked.is_(False)))
        qr.expires_at = datetime(2000, 1, 1)
        db.session.commit()
        response = visitor.post(f"/api/phone/attendance/{fresh}", json={"action": "Time In"}, headers={"X-CSRFToken": csrf})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json["outcome"], "Expired")
        self.assertNotIn("state", response.json)
        self.assertEqual(visitor.get("/api/phone/attendance/invalid-token").status_code, 410)
        self.assertEqual(db.session.query(Attendance).filter_by(employee_id=self.employee_id).count(), 0)

    def test_phone_overnight_attendance_retains_both_calendar_dates(self):
        self.employee.shift = db.session.scalar(select(Shift).where(Shift.name == "Night"))
        db.session.commit()
        visitor = self.app.test_client()
        for now, action in [(datetime(2026, 11, 25, 22, 1), "Time In"), (datetime(2026, 11, 26, 7), "Time Out")]:
            with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
                token = self.post(f"/api/qr/{self.employee_id}").json["token"]
                visitor, csrf, _ = self.phone_card(token, visitor)
                response = visitor.post(f"/api/phone/attendance/{token}", json={"action": action}, headers={"X-CSRFToken": csrf})
                self.assertEqual(response.status_code, 200, response.json)
        state = response.json["state"]
        self.assertEqual(state["shift_date"], "2026-11-25")
        self.assertEqual(state["time_in_date"], "25 Nov 2026")
        self.assertEqual(state["time_out_date"], "26 Nov 2026")

    def test_phone_cannot_bypass_leave_or_shift_window(self):
        now = datetime(2026, 11, 26, 8, 5)
        with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
            admin = db.session.scalar(select(User).where(User.role == "super_admin"))
            leave = LeaveRequest(employee_id=self.employee_id, kind="Vacation", starts_on=now.date(), ends_on=now.date(), days=1, reason="Approved leave", status="Approved", reviewed_by=admin.id)
            db.session.add(leave)
            db.session.commit()
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            visitor, csrf, _ = self.phone_card(token)
            endpoint = f"/api/phone/attendance/{token}"
            self.assertFalse(visitor.get(endpoint).json["state"]["can_time_in"])
            response = visitor.post(endpoint, json={"action": "Time In"}, headers={"X-CSRFToken": csrf})
            self.assertEqual(response.status_code, 422)
            self.assertIn("approved leave", response.json["message"])
            leave.status = "Rejected"
            db.session.commit()
        before_shift = now.replace(hour=5)
        with patch("app.services.local_now", return_value=before_shift), patch("app.services.utcnow", return_value=to_utc(before_shift)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            visitor, csrf, _ = self.phone_card(token, visitor)
            response = visitor.post(f"/api/phone/attendance/{token}", json={"action": "Time In"}, headers={"X-CSRFToken": csrf})
            self.assertEqual(response.status_code, 422)
            self.assertIn("assigned shift", response.json["message"])
        self.assertEqual(db.session.query(Attendance).filter_by(employee_id=self.employee_id).count(), 0)

    def test_phone_allows_late_time_in_and_uses_dated_assignment(self):
        now = datetime.combine(local_date(), time(19, 27))
        with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            visitor, _, html = self.phone_card(token)
            endpoint = f"/api/phone/attendance/{token}"
            state = visitor.get(endpoint).json["state"]
            self.assertEqual(state["status"], "Awaiting Time In")
            self.assertEqual(state["shift_window_label"], "08:00 AM - 05:00 PM PHT")
            self.assertIn('id="phone-shift-window"', html)
            self.assertTrue(state["can_time_in"])
            afternoon = db.session.scalar(select(Shift).where(Shift.name == "Afternoon"))
            assigned = self.post("/api/schedules", {"employee_id": self.employee_id, "shift_id": afternoon.id,
                "starts_on": str(now.date()), "ends_on": str(now.date())})
            self.assertEqual(assigned.status_code, 200)
            state = visitor.get(endpoint).json["state"]
            self.assertEqual(state["shift_name"], "Afternoon")
            self.assertEqual(state["shift_window_label"], "01:00 PM - 10:00 PM PHT")
            self.assertTrue(state["can_time_in"])
            self.assertFalse(state["can_time_out"])
            self.assertIn("Record Time In first", state["action_help"])
            self.assertEqual(self.employee.shift.name, "Morning")
            self.assertEqual(db.session.query(Attendance).filter_by(employee_id=self.employee_id).count(), 0)

    def test_phone_window_boundary_and_overnight_hours_are_explicit(self):
        for now, allowed, phrase in [(datetime(2026, 11, 26, 5, 59), False, "Time In opens"),
                                     (datetime(2026, 11, 26, 6), True, "Confirm your identity"),
                                     (datetime(2026, 11, 26, 17), True, "Confirm your identity"),
                                     (datetime(2026, 11, 26, 17, 0, 1), True, "Confirm your identity")]:
            with self.subTest(now=now), patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
                token = self.post(f"/api/qr/{self.employee_id}").json["token"]
                visitor, _, _ = self.phone_card(token)
                state = visitor.get(f"/api/phone/attendance/{token}").json["state"]
                self.assertEqual(state["can_time_in"], allowed)
                self.assertIn(phrase, state["message"])
        self.employee.shift = db.session.scalar(select(Shift).where(Shift.name == "Night"))
        db.session.commit()
        now = datetime(2026, 11, 26, 22)
        with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            visitor, _, _ = self.phone_card(token)
            state = visitor.get(f"/api/phone/attendance/{token}").json["state"]
            self.assertEqual(state["shift_window_label"], "10:00 PM - 07:00 AM PHT (ends 27 Nov 2026)")
            self.assertTrue(state["can_time_in"])

    def test_phone_qr_uses_configured_lan_address(self):
        lan = self.post(f"/api/qr/{self.employee_id}").json
        self.assertTrue(lan["phone_ready"])
        self.assertTrue(lan["url"].startswith("http://192.168.1.20:5000/verify/"))

    def test_phone_qr_rejects_local_addresses_without_revoking_existing_code(self):
        self.post(f"/api/qr/{self.employee_id}")
        issued = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id))
        for base in ["", "http://127.0.0.1:5000", "http://127.5.6.7:5000", "http://127.1:5000",
                     "http://2130706433:5000", "http://0x7f000001:5000", "http://LOCALHOST.:5000",
                     "http://test.localhost:5000", "http://0.0.0.0:5000", "http://[::1]:5000",
                     "http://[::ffff:127.0.0.1]:5000", "http://169.254.1.2:5000"]:
            with self.subTest(base=base):
                self.app.config["QR_BASE_URL"] = base
                response = self.post(f"/api/qr/{self.employee_id}")
                self.assertEqual(response.status_code, 409)
                self.assertIn("START_PHONE.bat", response.json["error"])
                self.assertNotIn("image", response.json)
                self.assertFalse(issued.revoked)
                self.assertEqual(db.session.query(QRToken).filter_by(employee_id=self.employee_id).count(), 1)

    def test_phone_qr_invalid_base_is_a_validation_error(self):
        for base in ["javascript:invalid", "http://[broken", "http://192.168.1.20:bad",
                     "http://192.168.1.20:65536", "http://192.168.1.20:0", "http://user:password@192.168.1.20",
                     "http://192.168.1.20?next=other", "http://192.168.1.20#fragment"]:
            with self.subTest(base=base):
                self.app.config["QR_BASE_URL"] = base
                response = self.post(f"/api/qr/{self.employee_id}")
                self.assertEqual(response.status_code, 400)
        self.assertEqual(db.session.query(QRToken).filter_by(employee_id=self.employee_id).count(), 0)

    def test_phone_qr_can_use_the_lan_request_address_without_configuration(self):
        self.app.config["QR_BASE_URL"] = ""
        csrf = self.csrf()
        cookie = self.client.get_cookie("session")
        self.client.set_cookie("session", cookie.value, domain="192.168.1.20")
        response = self.client.post(f"/api/qr/{self.employee_id}", json={},
            base_url="http://192.168.1.20:5001", headers={"X-CSRFToken": csrf})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["phone_ready"])
        self.assertTrue(response.json["url"].startswith("http://192.168.1.20:5001/verify/"))

    def test_phone_receipt_cannot_bypass_employee_deactivation(self):
        now = datetime(2026, 11, 26, 8, 5)
        with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            visitor, csrf, _ = self.phone_card(token)
            endpoint = f"/api/phone/attendance/{token}"
            self.assertEqual(visitor.post(endpoint, json={"action": "Time In"}, headers={"X-CSRFToken": csrf}).status_code, 200)
            self.assertEqual(self.post(f"/api/employees/{self.employee_id}/deactivate").status_code, 200)
            self.assertEqual(visitor.get(endpoint).status_code, 410)
            response = visitor.get(f"/verify/{token}")
            self.assertEqual(response.status_code, 410)
            self.assertNotIn("WF-TEST", response.get_data(as_text=True))
            self.assertEqual(visitor.post(endpoint, json={"action": "Time Out"}, headers={"X-CSRFToken": csrf}).status_code, 422)
            record = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
            self.assertIsNone(record.time_out)

    def upload_profile(self, image_bytes=None, **fields):
        if image_bytes is None:
            output = io.BytesIO()
            Image.new("RGB", (320, 180), "orange").save(output, format="PNG")
            image_bytes = output.getvalue()
        return self.client.post("/api/profile/photo", data={"photo": (io.BytesIO(image_bytes), "profile.png"), **fields},
            headers={"X-CSRFToken": self.csrf()})

    def test_every_role_can_upload_only_its_own_profile_photo(self):
        for email in ["admin@workforce.com", "hr@workforce.com", "employee@workforce.com"]:
            self.as_role(email)
            self.assertEqual(self.client.get("/profile").status_code, 200)
            own = db.session.scalar(select(User).where(User.email == email))
            other = db.session.scalar(select(User).where(User.email != email))
            other_id, old_photo = other.id, other.photo
            response = self.upload_profile(user_id=str(other_id))
            self.assertEqual(response.status_code, 200, response.json)
            db.session.refresh(own)
            self.assertTrue(own.photo.startswith("media:"))
            self.assertEqual(db.session.get(User, other_id).photo, old_photo)
            self.assertIn(own.avatar_photo, self.client.get("/profile").get_data(as_text=True))
            live = self.client.get("/api/live-view?page=profile")
            self.assertEqual(live.status_code, 200)
            self.assertIn(own.avatar_photo, live.json["identity_html"])
            if own.employee:
                self.assertEqual(own.employee.photo, own.photo)
                card = self.client.get("/api/id/live/" + own.employee.public_id).json["html"]
                self.assertIn(own.avatar_photo, card)
                self.assertNotIn(own.email, card)
            self.assertEqual(self.post("/api/profile/photo/remove").status_code, 200)
            db.session.refresh(own)
            self.assertIsNone(own.photo)
            if own.employee:
                self.assertIsNone(own.employee.photo)

    def test_profile_photo_validation_preserves_existing_image(self):
        self.assertEqual(self.upload_profile().status_code, 200)
        admin = db.session.scalar(select(User).where(User.email == "admin@workforce.com"))
        original = admin.photo
        for invalid in [b"<svg onload='alert(1)'></svg>", b"not an image"]:
            self.assertEqual(self.upload_profile(invalid).status_code, 400)
        oversized = self.client.post("/api/profile/photo", data=b"x" * (4 * 1024 * 1024 + 64 * 1024 + 1),
            content_type="application/octet-stream", headers={"X-CSRFToken": self.csrf()})
        self.assertEqual(oversized.status_code, 413)
        oversized.close()
        db.session.refresh(admin)
        self.assertEqual(admin.photo, original)
        guest = self.app.test_client()
        self.assertEqual(guest.get("/profile").status_code, 302)
        self.assertEqual(guest.post("/api/profile/photo", data={}).status_code, 400)

    def test_hr_cannot_edit_a_super_admins_employee_photo(self):
        self.employee.user = db.session.scalar(select(User).where(User.email == "admin@workforce.com"))
        db.session.commit()
        self.as_role("hr@workforce.com")
        response = self.client.post(f"/api/employees/{self.employee_id}/photo", data={"photo": (io.BytesIO(b"invalid"), "picture.png")}, headers={"X-CSRFToken": self.csrf()})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.upload_profile().status_code, 200)

    def test_live_views_cover_all_modules_and_enforce_employee_scope(self):
        for page in ["dashboard", "employees", "attendance", "schedules", "leave", "payroll", "reports", "scan-history", "audit", "settings", "portal", "profile"]:
            response = self.client.get(f"/api/live-view?page={page}")
            self.assertEqual(response.status_code, 200, (page, response.get_data(as_text=True)[:200]))
            self.assertIn("html", response.json)
            self.assertIn("identity_html", response.json)
            self.assertIn("csrf_token", response.json)
        self.assertEqual(self.client.get("/api/live-view?page=../../.env").status_code, 404)
        filtered = self.client.get("/api/live-view?page=employees&q=Test+Person").json["html"]
        self.assertIn("Test Person", filtered)
        self.assertNotIn("Rusty Cortez Lopez", filtered)
        self.as_role("employee@workforce.com")
        own = db.session.scalar(select(Employee).where(Employee.email == "employee@workforce.com"))
        for page in ["portal", "attendance", "schedules", "leave", "payroll", "profile"]:
            response = self.client.get(f"/api/live-view?page={page}")
            self.assertEqual(response.status_code, 200, page)
            self.assertNotIn("Test Person", response.json["html"])
            self.assertNotIn("counts", response.json)
            self.assertEqual([row["id"] for row in response.json["options"]["employees"]], [own.id])
            self.assertNotIn("salary", response.json["options"]["employees"][0])
        for page in ["dashboard", "employees", "reports", "settings", "audit", "scan-history"]:
            self.assertEqual(self.client.get(f"/api/live-view?page={page}").status_code, 403)

    def test_realtime_broadcasts_only_commits_including_bulk_updates(self):
        broker = self.app.extensions["workforce_realtime"]
        original = broker.revision
        self.employee.position = "Unsaved change"
        db.session.flush()
        self.assertEqual(broker.revision, original)
        db.session.rollback()
        self.assertEqual(broker.revision, original)
        self.post("/api/notifications/read")
        self.assertNotEqual(broker.revision, original)
        committed = broker.revision
        db.session.execute(select(User.id)).all()
        db.session.commit()
        self.assertEqual(broker.revision, committed)

    def test_realtime_stream_pushes_changes_and_revokes_inactive_sessions(self):
        guest = self.app.test_client()
        self.assertEqual(guest.get("/api/events").status_code, 401)
        response = self.client.get("/api/events", buffered=False)
        try:
            self.assertEqual(response.mimetype, "text/event-stream")
            iterator = iter(response.response)
            initial = next(iterator).decode()
            self.assertIn("event: change", initial)
            self.assertNotIn("admin@workforce.com", initial)
            self.assertNotIn("Test Person", initial)
            old_revision = self.app.extensions["workforce_realtime"].revision
            self.assertEqual(self.upload_profile().status_code, 200)
            signal = next(iterator).decode()
            self.assertIn("event: change", signal)
            self.assertNotIn(old_revision, signal)
            self.assertIn("data:", signal)
            admin = db.session.scalar(select(User).where(User.email == "admin@workforce.com"))
            admin.active = False
            db.session.commit()
            self.assertIn("event: access", next(iterator).decode())
        finally:
            response.close()

    def test_realtime_wait_does_not_retain_the_request_context(self):
        response = self.client.get("/api/events", buffered=False)
        try:
            iterator = iter(response.response)
            next(iterator)
            broker = self.app.extensions["workforce_realtime"]
            def wait(previous, timeout):
                self.assertFalse(has_request_context())
                return previous
            with patch.object(broker, "wait", side_effect=wait):
                self.assertIn("event: clock", next(iterator).decode())
        finally:
            response.close()

    def test_public_id_and_phone_streams_keep_private_data_protected(self):
        guest = self.app.test_client()
        self.assertEqual(guest.get("/api/phone/events/invalid").status_code, 410)
        public_id = self.employee.public_id
        response = guest.get("/api/id/events/" + public_id, buffered=False)
        try:
            iterator = iter(response.response)
            self.assertIn("event: change", next(iterator).decode())
            self.employee.position = "Updated position"
            db.session.commit()
            self.assertIn("event: change", next(iterator).decode())
            card = guest.get("/api/id/live/" + public_id).json["html"]
            self.assertIn("Updated position", card)
            self.assertNotIn(self.employee.email, card)
            self.assertNotIn("salary", card.lower())
            self.employee.status = "Inactive"
            db.session.commit()
            self.assertIn("event: access", next(iterator).decode())
            self.assertEqual(guest.get("/api/id/live/" + public_id).status_code, 404)
        finally:
            response.close()

    def test_phone_live_photo_updates_and_saved_receipt_stream(self):
        now = datetime(2026, 11, 26, 8, 5)
        with patch("app.services.local_now", return_value=now), patch("app.services.utcnow", return_value=to_utc(now)):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            phone, csrf, _ = self.phone_card(token)
            endpoint = f"/api/phone/attendance/{token}"
            stream = phone.get(f"/api/phone/events/{token}", buffered=False)
            try:
                iterator = iter(stream.response)
                self.assertIn("event: change", next(iterator).decode())
                image = io.BytesIO()
                Image.new("RGB", (80, 80), "orange").save(image, format="PNG")
                response = self.client.post(f"/api/employees/{self.employee_id}/photo", data={"photo": (io.BytesIO(image.getvalue()), "photo.png")}, headers={"X-CSRFToken": self.csrf()})
                self.assertEqual(response.status_code, 200)
                self.assertIn("event: change", next(iterator).decode())
                identity = phone.get(endpoint).json["identity_html"]
                self.assertIn("/media/employee/", identity)
                self.assertNotIn(self.employee.email, identity)
                self.assertEqual(phone.post(endpoint, json={"action": "Time In"}, headers={"X-CSRFToken": csrf}).status_code, 200)
                self.assertIn("event: access", next(iterator).decode())
            finally:
                stream.close()
            receipt_stream = phone.get(f"/api/phone/events/{token}", buffered=False)
            try:
                self.assertEqual(receipt_stream.status_code, 200)
                iterator = iter(receipt_stream.response)
                next(iterator)
                self.employee.position = "Updated work title"
                db.session.commit()
                self.assertIn("event: change", next(iterator).decode())
                self.assertIn("Updated work title", phone.get(endpoint).json["identity_html"])
                self.employee.status = "Inactive"
                db.session.commit()
                self.assertIn("event: access", next(iterator).decode())
                self.assertEqual(phone.get(endpoint).status_code, 410)
            finally:
                receipt_stream.close()

    def test_payroll_reference_and_non_finite_input(self):
        response = self.post("/api/payroll/preview", self.payroll_data())
        self.assertEqual(response.status_code, 200, response.json)
        result = response.json
        self.assertEqual(result["sss"], 1500)
        self.assertEqual(result["philhealth"], 750)
        self.assertEqual(result["pagibig"], 200)
        self.assertEqual(result["taxable"], 27550)
        self.assertEqual(result["tax"], 1007.55)
        self.assertEqual(result["net"], 26542.45)
        for salary in ["NaN", "Infinity", -1]:
            self.assertEqual(self.post("/api/payroll/preview", self.payroll_data(salary=salary)).status_code, 400)
        self.assertEqual(self.post("/api/payroll/preview", self.payroll_data(overtime_hours=10)).status_code, 400)

    def test_payroll_finalization_reopen_pdf_and_overlap(self):
        prior = local_date().replace(day=1) - timedelta(days=1)
        self.employee.hired_on = prior.replace(day=1)
        db.session.commit()
        data = self.payroll_data(starts_on=str(prior.replace(day=1)), ends_on=str(prior), status="Finalized", review_confirmed=True)
        response = self.post("/api/payroll", data)
        self.assertEqual(response.status_code, 200, response.json)
        payroll_id = response.json["id"]
        pdf = self.client.get(f"/payslips/{payroll_id}.pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.assertEqual(self.post("/api/payroll", dict(data, status="Draft")).status_code, 409)
        self.assertEqual(self.post(f"/api/payroll/{payroll_id}/reopen", {"reason": "Verified attendance needs correction."}).status_code, 200)
        self.assertEqual(self.post("/api/payroll", dict(data, status="Draft")).status_code, 200)
        self.assertEqual(db.session.get(Payroll, payroll_id).status, "Draft")
        self.as_role("employee@workforce.com")
        self.assertEqual(self.client.get(f"/payslips/{payroll_id}.pdf").status_code, 403)

    def test_leave_request_overlap_balance_and_decision(self):
        self.as_role("employee@workforce.com")
        own = db.session.scalar(select(Employee).where(Employee.email == "employee@workforce.com"))
        start = local_date() + timedelta(days=12)
        while start.weekday() >= 5:
            start += timedelta(days=1)
        data = {"employee_id": own.id, "kind": "Vacation", "starts_on": str(start), "ends_on": str(start), "reason": "A family event planned in advance."}
        response = self.post("/api/leave", data)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(self.post("/api/leave", data).status_code, 409)
        leave = db.session.scalar(select(LeaveRequest).where(LeaveRequest.employee_id == own.id).order_by(LeaveRequest.id.desc()))
        self.as_role("hr@workforce.com")
        self.assertEqual(self.post(f"/api/leave/{leave.id}/decision", {"decision": "Approved", "reason": "Coverage and allowance checked by HR."}).status_code, 200)
        self.assertEqual(self.post(f"/api/leave/{leave.id}/decision", {"decision": "Rejected"}).status_code, 409)

    def test_report_exports_and_photo_validation(self):
        for kind in ["employees", "attendance", "leave", "payroll"]:
            for format in ["csv", "pdf"]:
                response = self.client.get(f"/reports/{kind}.{format}")
                self.assertEqual(response.status_code, 200)
                self.assertGreater(len(response.data), 20)
        token = self.csrf()
        response = self.client.post(f"/api/employees/{self.employee_id}/photo",
            data={"photo": (io.BytesIO(b"not an image"), "test.jpg")}, headers={"X-CSRFToken": token})
        self.assertEqual(response.status_code, 400)

    def test_live_attendance_and_schedule_overlap(self):
        response = self.client.get("/api/attendance/live")
        self.assertEqual(response.status_code, 200)
        self.assertIn("html", response.json)
        self.assertIn("Test Person", response.json["html"])
        start = local_date() + timedelta(days=20)
        data = {"employee_id": self.employee_id, "shift_id": self.shift.id,
                "starts_on": str(start), "ends_on": str(start + timedelta(days=6))}
        self.assertEqual(self.post("/api/schedules", data).status_code, 200)
        self.assertEqual(self.post("/api/schedules", data).status_code, 409)

    def test_hr_cannot_edit_employee_linked_to_super_admin(self):
        self.employee.user = db.session.scalar(select(User).where(User.email == "admin@workforce.com"))
        db.session.commit()
        self.as_role("hr@workforce.com")
        data = {"number": "WF-TEST", "name": "Test Person", "email": "test.person@example.com",
            "department": "Testing", "position": "QA Engineer", "hired_on": str(local_date()),
            "salary": "30000", "shift_id": self.shift.id, "employment_type": "Full-time", "status": "Active"}
        self.assertEqual(self.post(f"/api/employees/{self.employee_id}", data).status_code, 403)
        self.assertEqual(self.post(f"/api/employees/{self.employee_id}/deactivate").status_code, 403)

    def test_rates_validation_and_notification_ownership(self):
        self.assertEqual(self.post("/api/settings/rates", {"rates": {}, "reason": "Testing invalid tables."}).status_code, 400)
        response = self.client.get("/api/snapshot")
        self.assertIn("departments", response.json)
        self.assertEqual(self.post("/api/notifications/read").status_code, 200)
        self.assertEqual(self.client.get("/api/snapshot").json["unread"], 0)

    def test_attendance_override_requires_reason_and_preserves_audit(self):
        day = local_date() - timedelta(days=1)
        data = {"employee_id": self.employee_id, "date": str(day), "category": "Client visit",
            "time_in": str(day) + "T08:00", "time_out": str(day) + "T17:00", "reason": "Verified client visit with the team lead."}
        self.assertEqual(self.post("/api/attendance/override", dict(data, reason="short")).status_code, 400)
        response = self.post("/api/attendance/override", data)
        self.assertEqual(response.status_code, 200, response.json)
        data["time_out"] = str(day) + "T17:30"
        self.assertEqual(self.post("/api/attendance/override", data).status_code, 200)
        logs = db.session.scalars(select(AuditLog).where(AuditLog.action == "Attendance override").order_by(AuditLog.id)).all()
        self.assertEqual(len(logs), 2)
        self.assertIsNotNone(logs[-1].before)
        self.assertEqual(logs[-1].after["category"], "Client visit")


if __name__ == "__main__":
    unittest.main()
