"""QR session selection follows shifts and saved attendance across midnight."""
import unittest
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import select

from app import create_app, db
from app.models import Attendance, LeaveRequest, QRToken, ScanLog, Shift, ShiftAssignment
from app.services import PH, compute_payroll, local_time, refresh_attendance, to_utc
from app.workflow_services import dtr
from tests.clock import frozen_time
from tests import test_employee_records as records


class QRSessionTests(unittest.TestCase):
    setUp = records.EmployeeRecordTests.setUp
    tearDown = records.EmployeeRecordTests.tearDown
    csrf = records.EmployeeRecordTests.csrf
    login = records.EmployeeRecordTests.login

    def post(self, path, data=None, client=None):
        client = client or self.client
        return client.post(path, json=data or {}, headers={"X-CSRFToken": self.csrf(client)})

    def issue(self):
        response = self.post(f"/api/qr/{self.employee_id}")
        self.assertEqual(response.status_code, 200, response.json)
        return response.json["token"]

    def scan(self, at, token=None):
        with frozen_time(at):
            token = token or self.issue()
            response = self.post("/api/scan", {"token": token})
        return response, token

    def row(self, day=None):
        query = select(Attendance).where(Attendance.employee_id == self.employee_id)
        if day:
            query = query.where(Attendance.shift_date == day)
        return db.session.scalar(query)

    def night(self, weekdays="0,1,2,3,4,5,6"):
        shift = Shift(name="Overnight", start=time(22), end=time(7), break_minutes=60,
                      grace_minutes=15, weekdays=weekdays)
        db.session.add(shift)
        db.session.flush()
        return shift

    def test_early_next_day_shift_is_visible_immediately_and_closes_same_session(self):
        self.shift.start, self.shift.end = time(1), time(10)
        db.session.commit()
        at = datetime(2026, 12, 2, 23, 30)
        response, _ = self.scan(at)
        self.assertEqual(response.json["outcome"], "Time In", response.json)
        record = self.row(date(2026, 12, 3))
        self.assertIsNotNone(record)
        self.assertEqual(record.time_in, to_utc(at))
        with frozen_time(at):
            page = self.client.get("/api/live-view?page=attendance&date=2026-12-02")
            self.assertIn(self.employee.number, page.json["html"])
            self.assertIn("11:30:00 PM", page.json["html"])
            summary = self.client.get("/api/live-view?page=dashboard")
            self.assertEqual(summary.json["counts"]["present"], 1)
        response, _ = self.scan(datetime(2026, 12, 3, 10))
        self.assertEqual(response.json["outcome"], "Time Out", response.json)
        self.assertEqual(self.row().shift_date, date(2026, 12, 3))
        response, _ = self.scan(datetime(2026, 12, 3, 10, 2))
        self.assertEqual(response.json["outcome"], "Duplicate")
        self.assertEqual(db.session.query(Attendance).count(), 1)

    def test_completed_previous_shift_yields_to_next_day_early_window(self):
        self.shift.start, self.shift.end = time(1), time(10)
        row = Attendance(employee=self.employee, shift=self.shift, shift_date=date(2026, 12, 2),
                         time_in=to_utc(datetime(2026, 12, 2, 1)), time_out=to_utc(datetime(2026, 12, 2, 10)))
        refresh_attendance(row); db.session.add(row); db.session.commit()
        response, _ = self.scan(datetime(2026, 12, 2, 23))
        self.assertEqual(response.json["outcome"], "Time In", response.json)
        self.assertIsNotNone(self.row(date(2026, 12, 3)))

    def test_late_friday_night_remains_friday_on_saturday_and_updates_dtr_payroll(self):
        self.employee.shift = self.night("4")
        db.session.commit()
        response, _ = self.scan(datetime(2026, 12, 5, 0, 20, 30))
        self.assertEqual(response.json["outcome"], "Time In", response.json)
        self.assertEqual(response.json["presence_status"], "Present")
        self.assertEqual(response.json["late_seconds"], 8430)
        response, _ = self.scan(datetime(2026, 12, 5, 7))
        self.assertEqual(response.json["outcome"], "Time Out", response.json)
        with frozen_time(datetime(2026, 12, 5, 7, 1)):
            self.assertIn(self.employee.number, self.client.get(
                "/api/live-view?page=attendance&date=2026-12-05").json["html"])
            ledger = dtr(self.employee, date(2026, 12, 4), date(2026, 12, 4))
            self.assertEqual(ledger["totals"]["late_seconds"], 8430)
            figures = compute_payroll(self.employee, {"starts_on": "2026-12-01", "ends_on": "2026-12-05"})
            self.assertEqual(figures["attendance_deduction"], 0)
            self.assertEqual(figures["attendance_summary"]["late_seconds"], 8430)
        response, _ = self.scan(datetime(2026, 12, 5, 7, 2))
        self.assertEqual(response.json["outcome"], "Duplicate")
        self.assertEqual(self.row().shift_date, date(2026, 12, 4))

    def test_open_record_keeps_recorded_shift_after_rotation_and_weekday_change(self):
        night = self.night()
        self.employee.shift = night; db.session.commit()
        self.assertEqual(self.scan(datetime(2026, 12, 2, 22, 10))[0].json["outcome"], "Time In")
        self.employee.shift = self.shift
        night.weekdays = "0"  # A later edit cannot prevent closing the saved Wednesday session.
        db.session.commit()
        response, _ = self.scan(datetime(2026, 12, 3, 6, 30))
        self.assertEqual(response.json["outcome"], "Time Out", response.json)
        self.assertEqual(self.row().shift_id, night.id)
        self.assertEqual(self.row().shift_date, date(2026, 12, 2))

    def test_completed_night_can_yield_to_morning_rotation_before_night_end(self):
        night = self.night(); day = date(2026, 12, 2)
        db.session.add(ShiftAssignment(employee=self.employee, shift=night, starts_on=day, ends_on=day))
        row = Attendance(employee=self.employee, shift=night, shift_date=day,
                         time_in=to_utc(datetime(2026, 12, 2, 22)), time_out=to_utc(datetime(2026, 12, 3, 5, 30)))
        refresh_attendance(row); db.session.add(row); db.session.commit()
        response, _ = self.scan(datetime(2026, 12, 3, 6, 30))
        self.assertEqual(response.json["outcome"], "Time In", response.json)
        self.assertEqual(self.row(date(2026, 12, 3)).shift_id, self.shift.id)

    def test_nonworking_previous_night_does_not_hide_todays_working_shift(self):
        night = self.night("4")  # Friday only; Wednesday night is not assigned work.
        day = date(2026, 12, 2)
        db.session.add(ShiftAssignment(employee=self.employee, shift=night, starts_on=day, ends_on=day))
        db.session.commit()
        response, _ = self.scan(datetime(2026, 12, 3, 6, 30))
        self.assertEqual(response.json["outcome"], "Time In", response.json)
        self.assertEqual(self.row().shift_date, date(2026, 12, 3))

    def test_custom_cooldown_boundary_and_replay_are_independent(self):
        self.app.config["SCAN_COOLDOWN_SECONDS"] = 150
        at = datetime(2026, 12, 3, 8)
        response, first = self.scan(at)
        self.assertEqual(response.json["outcome"], "Time In")
        response, _ = self.scan(at, first)
        self.assertEqual(response.json["outcome"], "Duplicate")
        response, fresh = self.scan(at + timedelta(seconds=149))
        self.assertEqual(response.json["outcome"], "Cooldown")
        self.assertIn("1 second", response.json["message"])
        self.assertIsNone(self.row().time_out)
        response, _ = self.scan(at + timedelta(seconds=150), fresh)
        self.assertEqual(response.json["outcome"], "Time Out", response.json)

    def test_empty_existing_row_records_time_in_without_duplicate_or_type_error(self):
        row = Attendance(employee=self.employee, shift=self.shift, shift_date=date(2026, 12, 3))
        db.session.add(row); db.session.commit(); row_id = row.id
        response, _ = self.scan(datetime(2026, 12, 3, 9, 20, 30))
        self.assertEqual(response.json["outcome"], "Time In", response.json)
        self.assertEqual(self.row().id, row_id)
        self.assertEqual(self.row().late_seconds, 4830)
        self.assertEqual(db.session.query(Attendance).count(), 1)

    def test_empty_row_cannot_bypass_approved_leave(self):
        day = date(2026, 12, 3)
        db.session.add(Attendance(employee=self.employee, shift=self.shift, shift_date=day))
        db.session.add(LeaveRequest(employee=self.employee, kind="Vacation", starts_on=day, ends_on=day,
                                   days=1, reason="Approved leave", status="Approved"))
        db.session.commit()
        response, _ = self.scan(datetime(2026, 12, 3, 9))
        self.assertEqual(response.json["outcome"], "Rejected")
        self.assertIn("approved leave", response.json["message"])
        self.assertIsNone(self.row().time_in)

    def test_ambiguous_or_stale_open_sessions_require_hr_correction(self):
        first = Attendance(employee=self.employee, shift=self.shift, shift_date=date(2026, 12, 2),
                           time_in=to_utc(datetime(2026, 12, 2, 8)))
        second = Attendance(employee=self.employee, shift=self.shift, shift_date=date(2026, 12, 3),
                            time_in=to_utc(datetime(2026, 12, 3, 8)))
        db.session.add_all([first, second]); db.session.commit()
        response, token = self.scan(datetime(2026, 12, 3, 9))
        self.assertEqual(response.json["outcome"], "Rejected")
        self.assertIn("Multiple shifts", response.json["message"])
        self.assertIsNone(first.time_out); self.assertIsNone(second.time_out)
        db.session.delete(second); db.session.commit()
        response, _ = self.scan(datetime(2026, 12, 3, 9), token)
        self.assertEqual(response.json["outcome"], "Rejected")
        self.assertIn("earlier shift", response.json["message"])
        self.assertIsNone(first.time_out)

    def test_expiry_instant_is_exclusive_and_rejected_scan_does_not_consume_token(self):
        at = datetime(2026, 12, 3, 8)
        with frozen_time(at):
            token = self.issue()
            row = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id))
            row.expires_at = to_utc(at); db.session.commit()
            response = self.post("/api/scan", {"token": token})
        self.assertEqual(response.json["outcome"], "Expired")
        self.assertIsNone(row.consumed_at)
        self.assertIsNone(self.row())

    def test_one_saved_server_instant_is_shared_by_record_token_and_scan_log(self):
        at = datetime(2026, 12, 3, 9, 20, 30, 987654)
        response, token = self.scan(at)
        self.assertEqual(response.json["late_seconds"], 4830)
        qr = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id))
        log = db.session.scalar(select(ScanLog).where(ScanLog.employee_id == self.employee_id))
        self.assertEqual(self.row().time_in, to_utc(at).replace(microsecond=0))
        self.assertEqual(qr.consumed_at, self.row().time_in)
        self.assertEqual(log.created_at, self.row().time_in)

    def test_future_time_in_or_orphaned_time_out_cannot_create_an_invalid_session(self):
        at = datetime(2026, 12, 3, 9)
        row = Attendance(employee=self.employee, shift=self.shift, shift_date=at.date(),
                         time_in=to_utc(at + timedelta(minutes=1)))
        db.session.add(row); db.session.commit()
        response, _ = self.scan(at)
        self.assertEqual(response.json["outcome"], "Rejected")
        self.assertIn("server clock", response.json["message"])
        self.assertIsNone(row.time_out)
        row.time_in, row.time_out = None, to_utc(at - timedelta(minutes=1))
        db.session.commit()
        response, _ = self.scan(at)
        self.assertEqual(response.json["outcome"], "Rejected")
        self.assertIn("without a Time In", response.json["message"])
        self.assertIsNone(row.time_in)

    def test_expired_qr_can_be_refreshed_by_its_signed_in_owner(self):
        self.login("rusty@example.com")
        at = datetime(2026, 12, 3, 9)
        with frozen_time(at):
            token = self.issue()
            qr = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id))
            qr.expires_at = to_utc(at); db.session.commit()
            page = self.client.get("/verify/" + token)
            self.assertEqual(page.status_code, 410)
            self.assertIn(f'/attendance/qr/{self.employee_id}/refresh', page.get_data(as_text=True))
            response = self.post(f"/attendance/qr/{self.employee_id}/refresh")
            self.assertEqual(response.status_code, 302)
            path = urlparse(response.location).path
            self.assertNotEqual(path, "/verify/" + token)
            self.assertEqual(self.client.get(path).status_code, 200)
            self.assertIsNone(self.row())  # Verification and renewal never record attendance on GET.
            self.assertEqual(self.post(f"/attendance/qr/{self.noel.id}/refresh").status_code, 403)

    def test_public_expired_qr_cannot_renew_itself_or_reveal_private_identity(self):
        with frozen_time(datetime(2026, 12, 3, 9)):
            token = self.issue()
            qr = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id))
            qr.expires_at = to_utc(datetime(2026, 12, 3, 9)); db.session.commit()
            visitor = self.app.test_client()
            response = visitor.get("/verify/" + token)
            html = response.get_data(as_text=True)
            self.assertNotIn(self.employee.email, html)
            self.assertNotIn(f'/attendance/qr/{self.employee_id}/refresh', html)
            denied = self.post(f"/attendance/qr/{self.employee_id}/refresh", client=visitor)
            self.assertEqual(denied.status_code, 302)
            self.assertIn("/login", denied.location)
            self.assertEqual(db.session.query(QRToken).count(), 1)


class QRClockTests(unittest.TestCase):
    def test_manila_timezone_converts_naive_and_aware_inputs_without_relabeling(self):
        self.assertEqual(PH.key, "Asia/Manila")
        utc = datetime(2026, 12, 2, 16, 20, tzinfo=timezone.utc)
        self.assertEqual(to_utc(utc), utc.replace(tzinfo=None))
        self.assertEqual(to_utc(datetime(2026, 12, 3, 0, 20)), utc.replace(tzinfo=None))
        self.assertEqual(local_time(utc, "%Y-%m-%d %H:%M"), "2026-12-03 00:20")

    def test_qr_and_cooldown_durations_cannot_disable_security_with_invalid_values(self):
        for name in ("QR_EXPIRY_SECONDS", "SCAN_COOLDOWN_SECONDS"):
            for value in (0, -1, True, "60"):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(RuntimeError, name):
                    create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://", name: value})


if __name__ == "__main__":
    unittest.main()
