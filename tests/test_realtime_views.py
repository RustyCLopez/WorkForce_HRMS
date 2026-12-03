"""Live-view freshness, access, QR lifecycle and bounded roster query checks."""
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import urlencode

from sqlalchemy import event, select

from app import db
from app.models import CorrectionRequest, Employee, Notification, QRToken, User, utcnow
from app.services import local_date
from tests import test_workforce as baseline


class RealtimeViewTests(unittest.TestCase):
    setUp = baseline.WorkForceTests.setUp
    tearDown = baseline.WorkForceTests.tearDown
    csrf = baseline.WorkForceTests.csrf
    login = baseline.WorkForceTests.login
    post = baseline.WorkForceTests.post
    as_role = baseline.WorkForceTests.as_role

    def test_unchanged_views_are_conditional_and_refresh_csrf(self):
        for page in ["dashboard", "employees", "attendance", "dtr", "requests", "schedules",
                     "leave", "payroll", "reports", "scan-history", "audit", "settings", "profile"]:
            with self.subTest(page=page):
                url = "/api/live-view?page=" + page
                first = self.client.get(url)
                self.assertEqual(first.status_code, 200)
                second = self.client.get(url, headers={"If-None-Match": first.headers["ETag"]})
                self.assertEqual(second.status_code, 304)
                self.assertEqual(second.data, b"")
                self.assertTrue(second.headers["X-CSRF-Token"])
                self.assertEqual(second.headers["Cache-Control"], "no-store")

    def test_conditional_requests_still_enforce_current_access(self):
        first = self.client.get("/api/live-view?page=settings")
        admin = db.session.scalar(select(User).where(User.email == "admin@workforce.com"))
        admin.role = "hr_admin"
        db.session.commit()
        self.assertEqual(self.client.get("/api/live-view?page=settings", headers={"If-None-Match": first.headers["ETag"]}).status_code, 403)
        admin.active = False
        db.session.commit()
        self.assertEqual(self.client.get("/api/live-view?page=profile", headers={"If-None-Match": first.headers["ETag"]}).status_code, 401)

    def test_profile_roster_schedule_and_ledger_queries_remain_bounded(self):
        self.query_counts = {}
        for size in [100, 500]:
            for index in range(0 if size==100 else 100, size):
                db.session.add(Employee(number=f"LIVE-{index}", name=f"Live Person {index}",
                    email=f"live{index}@example.com", department="Live", position="Test", salary=30000,
                    hired_on=local_date()-timedelta(days=90), shift=self.shift))
            db.session.commit()
            counts = {}
            for page in ["profile", "dashboard", "attendance", "schedules", "leave"]:
                statements = []
                def count(connection, cursor, statement, parameters, context, executemany):
                    if statement.lstrip().upper().startswith("SELECT"):
                        statements.append(statement)
                event.listen(db.engine, "before_cursor_execute", count)
                try:
                    response = self.client.get("/api/live-view?page=" + page)
                finally:
                    event.remove(db.engine, "before_cursor_execute", count)
                self.assertEqual(response.status_code, 200, page)
                self.assertLess(len(statements), 25, (size, page, len(statements)))
                self.assertLessEqual(sum("FROM shift_assignment" in sql for sql in statements), 3, page)
                counts[page] = len(statements)
            self.query_counts[size+25] = counts
        for page in self.query_counts[125]:
            self.assertLessEqual(self.query_counts[525][page], self.query_counts[125][page]+1, page)

    def test_direct_database_changes_refresh_without_an_orm_broadcast(self):
        first = self.client.get("/api/live-view?page=employees")
        broker = self.app.extensions["workforce_realtime"]
        revision = broker.revision
        with db.engine.begin() as connection:
            connection.execute(Employee.__table__.update().where(Employee.id == self.employee_id).values(position="Changed outside server"))
        self.assertEqual(broker.revision, revision)
        changed = self.client.get("/api/live-view?page=employees", headers={"If-None-Match": first.headers["ETag"]})
        self.assertEqual(changed.status_code, 200)
        self.assertIn("Changed outside server", changed.json["html"])

    def test_clock_refreshes_date_without_any_database_write(self):
        with patch("app.services.local_now", return_value=datetime(2026, 12, 31, 23, 59)):
            first = self.client.get("/api/live-view?page=profile")
        with patch("app.services.local_now", return_value=datetime(2027, 1, 1, 0, 0)):
            changed = self.client.get("/api/live-view?page=profile", headers={"If-None-Match": first.headers["ETag"]})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json["today"], "2027-01-01")
        self.assertEqual(changed.json["date_label"], "01 Jan 2027")
        self.assertEqual(changed.json["year"], 2027)

    def test_pending_badges_and_notifications_refresh_on_every_role_view(self):
        first = self.client.get("/api/live-view?page=profile")
        admin = db.session.scalar(select(User).where(User.email == "admin@workforce.com"))
        db.session.add(CorrectionRequest(employee_id=self.employee_id, shift_date=local_date()-timedelta(days=3),
            category="Missed scan", time_in=utcnow()-timedelta(days=3), reason="Live request notification"))
        db.session.add(Notification(user_id=admin.id, title="Live notice", message="A new request arrived."))
        db.session.commit()
        changed = self.client.get("/api/live-view?page=profile", headers={"If-None-Match": first.headers["ETag"]})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json["counts"]["pending_requests"], 1)
        self.assertTrue(any(row["title"] == "Live notice" for row in changed.json["notifications"]))
        self.as_role("employee@workforce.com")
        own = self.client.get("/api/live-view?page=profile")
        self.assertNotIn("counts", own.json)
        self.assertFalse(any(row["title"] == "Live notice" for row in own.json["notifications"]))

    def test_watched_qr_reports_consumption_revocation_and_employee_scope(self):
        token = self.post(f"/api/qr/{self.employee_id}").json["token"]
        url = "/api/live-view?" + urlencode({"page": "attendance", "watch_qr": token})
        self.assertTrue(self.client.get(url).json["qr_status"]["ready"])
        qr = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id, QRToken.revoked.is_(False)))
        qr.consumed_at = utcnow()
        db.session.commit()
        consumed = self.client.get(url).json["qr_status"]
        self.assertFalse(consumed["ready"])
        self.assertTrue(consumed["consumed"])
        qr.revoked = True
        db.session.commit()
        self.assertEqual(self.client.get(url).json["qr_status"]["outcome"], "Invalid")
        self.as_role("employee@workforce.com")
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_public_card_conditional_read_never_bypasses_deactivation(self):
        public_id = self.employee.public_id
        guest = self.app.test_client()
        url = "/api/id/live/" + public_id
        first = guest.get(url)
        self.assertEqual(guest.get(url, headers={"If-None-Match": first.headers["ETag"]}).status_code, 304)
        self.employee.status = "Inactive"
        db.session.commit()
        self.assertEqual(guest.get(url, headers={"If-None-Match": first.headers["ETag"]}).status_code, 404)

    def test_phone_conditional_reads_still_enforce_qr_expiry(self):
        token = self.post(f"/api/qr/{self.employee_id}").json["token"]
        guest = self.app.test_client()
        url = "/api/phone/attendance/" + token
        first = guest.get(url)
        self.assertEqual(first.status_code, 200)
        unchanged = guest.get(url, headers={"If-None-Match": first.headers["ETag"]})
        self.assertEqual(unchanged.status_code, 304)
        self.assertTrue(unchanged.headers["X-CSRF-Token"])
        qr = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id, QRToken.revoked.is_(False)))
        qr.expires_at = utcnow() - timedelta(seconds=1)
        db.session.commit()
        self.assertEqual(guest.get(url, headers={"If-None-Match": first.headers["ETag"]}).status_code, 410)
