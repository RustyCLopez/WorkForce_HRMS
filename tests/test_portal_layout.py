"""Employee overview stays concise without hiding attendance or QR actions."""
import re
import unittest
from datetime import datetime

from sqlalchemy import delete, select

from app import db
from app.models import Attendance, Payroll, User
from app.services import local_date, refresh_attendance, to_utc
from tests.clock import frozen_time
from tests import test_workforce as baseline


class PortalLayoutTests(unittest.TestCase):
    setUp = baseline.WorkForceTests.setUp
    tearDown = baseline.WorkForceTests.tearDown
    csrf = baseline.WorkForceTests.csrf
    login = baseline.WorkForceTests.login
    post = baseline.WorkForceTests.post
    as_role = baseline.WorkForceTests.as_role

    def own_portal(self):
        self.as_role("employee@workforce.com")
        self.own_employee = db.session.scalar(select(User).where(User.email == "employee@workforce.com")).employee
        db.session.execute(delete(Attendance).where(Attendance.employee_id == self.own_employee.id))
        db.session.execute(delete(Payroll).where(Payroll.employee_id == self.own_employee.id))
        db.session.commit()

    def portal_html(self):
        response = self.client.get("/api/live-view?page=portal")
        self.assertEqual(response.status_code, 200)
        return response.json["html"]

    def test_overview_keeps_one_qr_generator_and_compact_empty_payslips(self):
        self.own_portal()
        html = self.portal_html()
        self.assertEqual(html.count('data-personal-qr="'), 1)
        self.assertIn('id="personal-qr" data-live-preserve', html)
        self.assertIn('href="#personal-qr">', html)
        self.assertIn("Open attendance QR", html)
        self.assertNotIn('class="attendance-statuses"', html)
        self.assertNotIn("Late: 0 min", html)
        self.assertIn('class="portal-compact-empty"', html)
        self.assertLess(html.index('class="personal-id-body"'), html.index('class="card personal-payslips"'))
        self.assertLess(html.index('class="card personal-payslips"'), html.index('class="portal-main"'))
        self.assertLess(html.index('class="portal-main"'), html.index('class="card personal-attendance"'))
        id_header = re.search(r'<div class="id-brand">(.*?)</div>', html, re.S).group(1)
        self.assertIn("Employee ID", id_header)
        self.assertNotIn("WorkForce", id_header)

    def test_rest_day_does_not_advertise_default_shift_as_working_today(self):
        self.own_portal()
        self.shift.weekdays = "0,1,2,3,4"
        db.session.commit()
        with frozen_time(datetime(2026, 12, 6, 9)):
            html = self.portal_html()
        summary = re.search(r'<section class="card workday-summary">(.*?)</section>', html, re.S).group(1)
        self.assertIn("Rest day", summary)
        self.assertIn("No working shift scheduled", summary)
        self.assertNotIn("Morning", summary)
        self.assertIn("No working shift scheduled today.", html)
        self.assertNotIn("Late: 0 min", html)

    def test_recorded_presence_and_lateness_remain_visible_after_cleanup(self):
        self.own_portal()
        day = local_date()
        row = Attendance(employee=self.own_employee, shift=self.shift, shift_date=day,
            time_in=to_utc(datetime.combine(day, self.shift.start).replace(minute=24)))
        refresh_attendance(row)
        db.session.add(row)
        db.session.commit()
        html = self.portal_html()
        self.assertIn('class="attendance-statuses"', html)
        self.assertIn("Present", html)
        self.assertIn("Late: 24 min", html)
        self.assertIn("08:24:00 AM", html)
        row.time_in = to_utc(datetime.combine(day, self.shift.start))
        refresh_attendance(row)
        db.session.commit()
        html = self.portal_html()
        self.assertIn("On time", html)
        self.assertNotIn("Late: 0 min", html)
