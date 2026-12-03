"""Late arrivals remain present, with precise duration and explicit payroll authorization."""
import unittest
from contextlib import contextmanager, ExitStack
from datetime import datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select

from app import db
from app.models import Attendance, AuditLog, Employee, Payroll, PayrollRateVersion, Shift, ShiftAssignment
from app.services import DEFAULT_RATES, refresh_attendance, to_utc
from app.workflow_services import DEFAULT_POLICY, dtr
from tests import test_workforce as baseline


class LateAttendanceTests(unittest.TestCase):
    setUp = baseline.WorkForceTests.setUp
    tearDown = baseline.WorkForceTests.tearDown
    csrf = baseline.WorkForceTests.csrf
    login = baseline.WorkForceTests.login
    post = baseline.WorkForceTests.post
    as_role = baseline.WorkForceTests.as_role
    phone_card = baseline.WorkForceTests.phone_card

    @contextmanager
    def at(self, now):
        with ExitStack() as stack:
            for target in ["app.services.local_now", "app.routes.local_now", "app.workflow_services.local_now"]:
                stack.enter_context(patch(target, return_value=now))
            for target in ["app.services.utcnow", "app.routes.utcnow"]:
                stack.enter_context(patch(target, return_value=to_utc(now)))
            yield

    def scan(self, now):
        with self.at(now):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            return self.post("/api/scan", {"token": token}), token

    def test_grace_boundary_uses_saved_seconds_and_separate_presence(self):
        day = datetime(2026, 12, 3)
        for clock, expected, seconds in [(time(7, 59), "On time", 0), (time(8, 15), "On time", 0),
                                         (time(8, 15, 1), "Late", 901), (time(9, 30, 30), "Late", 5430)]:
            with self.subTest(clock=clock):
                row = Attendance(employee=self.employee, shift=self.shift, shift_date=day.date(),
                                 time_in=to_utc(datetime.combine(day, clock)), source="QR Scan")
                refresh_attendance(row)
                self.assertEqual(row.presence_status, "Present")
                self.assertEqual(row.punctuality_status, expected)
                self.assertEqual(row.late_seconds, seconds)
                self.assertEqual(row.late_minutes, (Decimal(seconds)/60).quantize(Decimal("0.0001")))

    def test_after_shift_end_time_in_is_allowed_and_duplicate_is_not_time_out(self):
        now = datetime(2026, 12, 3, 19, 27, 31)
        response, token = self.scan(now)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["outcome"], "Time In")
        self.assertEqual(response.json["presence_status"], "Present")
        self.assertEqual(response.json["punctuality_status"], "Late")
        with self.at(now):
            self.assertEqual(self.post("/api/scan", {"token": token}).status_code, 422)
        row = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
        self.assertIsNone(row.time_out)
        self.assertEqual(row.time_in, to_utc(now))
        self.assertEqual(row.late_seconds, 41251)

    def test_configured_grace_zero_and_sixty_minutes_are_respected(self):
        for grace, clock, expected in [(0,time(8,0,1),"Late"),(60,time(9),"On time"),(60,time(9,0,1),"Late")]:
            with self.subTest(grace=grace,clock=clock):
                self.shift.grace_minutes=grace
                row=Attendance(employee=self.employee,shift=self.shift,shift_date=datetime(2026,12,3).date(),
                    time_in=to_utc(datetime.combine(datetime(2026,12,3),clock)),source="QR Scan")
                refresh_attendance(row)
                self.assertEqual(row.punctuality_status,expected)
                self.assertEqual(row.presence_status,"Present")

    def test_late_phone_time_in_rejects_client_times_and_retains_qr_cooldown(self):
        now = datetime(2026, 12, 3, 9, 20, 30)
        with self.at(now):
            token = self.post(f"/api/qr/{self.employee_id}").json["token"]
            phone, csrf, html = self.phone_card(token)
            self.assertIn('id="phone-punctuality"', html)
            response = phone.post("/api/phone/attendance/"+token, json={"action":"Time In",
                "time_in":"2026-12-03T08:00:00", "employee_id":999}, headers={"X-CSRFToken":csrf})
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json["state"]["late_seconds"], 4830)
            self.assertEqual(response.json["state"]["late_label"], "80 min 30 sec")
            fresh = self.post(f"/api/qr/{self.employee_id}").json["token"]
            self.assertEqual(self.post("/api/scan", {"token":fresh}).json["outcome"], "Cooldown")
        row = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
        self.assertEqual(row.time_in, to_utc(now))
        with self.at(now+timedelta(seconds=61)):
            timeout = self.post("/api/scan", {"token":fresh})
            self.assertEqual(timeout.json["outcome"], "Time Out")
        self.assertEqual(row.presence_status, "Present")
        self.assertEqual(row.punctuality_status, "Late")

    def test_dashboard_live_late_table_contains_required_identity_and_arrival(self):
        now = datetime(2026, 12, 3, 9, 20, 30)
        with self.at(now):
            before = self.client.get("/api/live-view?page=dashboard")
            response, _ = self.scan(now)
            self.assertEqual(response.status_code, 200)
            live = self.client.get("/api/live-view?page=dashboard", headers={"If-None-Match":before.headers["ETag"]})
            self.assertEqual(live.status_code, 200)
            self.assertEqual(live.json["counts"]["present"], before.json["counts"]["present"]+1)
            self.assertEqual(live.json["counts"]["late"], before.json["counts"]["late"]+1)
            for value in ["Late Employees", self.employee.name, self.employee.number, self.employee.department,
                          "Morning", "09:20:30 AM", "80 min 30 sec", ">Present<", ">Late<"]:
                self.assertIn(value, live.json["html"])
            filtered = self.client.get("/api/live-view?page=attendance&status=Present")
            self.assertIn(self.employee.number, filtered.json["html"])
            self.assertIn("80 min 30 sec", filtered.json["html"])

    def test_morning_afternoon_and_rotating_assignments_use_the_assigned_start(self):
        for name, clock, expected in [("Morning", time(9), 3600), ("Afternoon", time(14), 3600)]:
            with self.subTest(shift=name):
                shift = db.session.scalar(select(Shift).where(Shift.name == name))
                day = datetime(2026, 12, 3 if name == "Morning" else 4).date()
                db.session.add(ShiftAssignment(employee_id=self.employee_id, shift_id=shift.id, starts_on=day, ends_on=day))
                db.session.commit()
                response, _ = self.scan(datetime.combine(day, clock))
                self.assertEqual(response.status_code, 200, response.json)
                row = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id, Attendance.shift_date == day))
                self.assertEqual(row.shift_id, shift.id)
                self.assertEqual(row.late_seconds, expected)
                # Complete the older shift so the following assignment can clock in.
                row.time_out = row.time_in+timedelta(hours=1)
                refresh_attendance(row); db.session.commit()
        self.assertEqual(self.employee.shift_id, self.shift.id)

    def test_after_midnight_arrival_keeps_night_shift_date_and_appears_on_today_dashboard(self):
        night = db.session.scalar(select(Shift).where(Shift.name == "Night"))
        night.weekdays = "0,1,2,3,4"
        self.employee.shift = night
        db.session.commit()
        now = datetime(2026, 12, 5, 0, 20, 30)  # Saturday, assigned Friday night.
        with self.at(now):
            response, _ = self.scan(now)
            self.assertEqual(response.status_code, 200, response.json)
            row = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
            self.assertEqual(str(row.shift_date), "2026-12-04")
            self.assertEqual(row.late_seconds, 8430)
            live = self.client.get("/api/live-view?page=dashboard")
            self.assertIn(self.employee.number, live.json["html"])
            self.assertIn("140 min 30 sec", live.json["html"])
            result = dtr(self.employee, row.shift_date, row.shift_date)
            self.assertEqual(result["totals"]["late_seconds"], 8430)

    def test_rotating_morning_after_night_resolves_new_shift_once_night_ended(self):
        night = db.session.scalar(select(Shift).where(Shift.name == "Night"))
        previous = datetime(2026, 12, 2).date()
        db.session.add(ShiftAssignment(employee_id=self.employee_id, shift_id=night.id, starts_on=previous, ends_on=previous))
        db.session.commit()
        response, _ = self.scan(datetime(2026, 12, 3, 9))
        self.assertEqual(response.status_code, 200)
        row = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
        self.assertEqual(str(row.shift_date), "2026-12-03")
        self.assertEqual(row.shift_id, self.shift.id)
        self.assertEqual(row.late_seconds, 3600)

    def test_override_recalculates_punctuality_and_clears_removed_checkout_totals(self):
        now = datetime(2026, 12, 3, 9, 20, 30)
        self.scan(now)
        row = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
        row.time_out = to_utc(datetime(2026, 12, 3, 18))
        refresh_attendance(row); db.session.commit()
        with self.at(datetime(2026, 12, 3, 20)):
            response = self.post("/api/attendance/override", {"employee_id":self.employee_id,"date":"2026-12-03",
                "category":"Missed scan","time_in":"2026-12-03T08:10:00","time_out":"",
                "reason":"Verified original arrival and incorrect checkout."})
            self.assertEqual(response.status_code, 200, response.json)
            row = db.session.get(Attendance, row.id)
            self.assertEqual(row.presence_status, "Present")
            self.assertEqual(row.punctuality_status, "On time")
            self.assertEqual(row.late_seconds, 0)
            self.assertEqual(row.worked_minutes+row.overtime_minutes+row.undertime_minutes, 0)
            audit = db.session.scalar(select(AuditLog).where(AuditLog.action=="Attendance override").order_by(AuditLog.id.desc()))
            self.assertEqual(audit.before["late_seconds"], 4830)
            self.assertEqual(audit.after["late_seconds"], 0)
            live = self.client.get("/api/live-view?page=dashboard")
            self.assertNotIn(f'id="late-employee-{row.id}"', live.json["html"])

    def test_override_can_remain_late_and_uses_recorded_shift_after_default_changed(self):
        self.scan(datetime(2026, 12, 3, 19))
        self.employee.shift = db.session.scalar(select(Shift).where(Shift.name=="Night"))
        db.session.commit()
        with self.at(datetime(2026, 12, 3, 21)):
            response = self.post("/api/attendance/override", {"employee_id":self.employee_id,"date":"2026-12-03",
                "category":"Client visit","time_in":"2026-12-03T19:00:00","time_out":"2026-12-03T21:00:00",
                "reason":"Confirmed authorized late arrival and worked hours."})
        self.assertEqual(response.status_code, 200, response.json)
        row = db.session.scalar(select(Attendance).where(Attendance.employee_id==self.employee_id))
        self.assertEqual(row.shift_id, self.shift.id)
        self.assertEqual(row.status, "Official Business")
        self.assertEqual(row.presence_status, "Present")
        self.assertEqual(row.punctuality_status, "Late")
        self.assertLessEqual(row.overtime_minutes, row.worked_minutes)
        exported = self.client.get("/reports/attendance.csv?start=2026-12-03&end=2026-12-03")
        self.assertEqual(exported.status_code, 200)
        self.assertIn("Official Business,Present,Late,660.0000", exported.get_data(as_text=True))

    def test_payroll_requires_both_policy_authorization_and_explicit_hr_choice(self):
        day = datetime(2026, 12, 3).date()
        self.employee.hired_on = day-timedelta(days=30)
        row = Attendance(employee=self.employee, shift=self.shift, shift_date=day,
            time_in=to_utc(datetime(2026,12,3,9,20,30)), time_out=to_utc(datetime(2026,12,3,17)))
        refresh_attendance(row); db.session.add(row); db.session.commit()
        data = {"employee_id":self.employee_id,"starts_on":str(day),"ends_on":str(day),"frequency":"monthly"}
        with self.at(datetime(2026,12,3,20)):
            disabled = self.post("/api/payroll/preview",dict(data,use_attendance=True)).json
            self.assertEqual(disabled["attendance_summary"]["late_seconds"],4830)
            self.assertEqual(disabled["lateness_deduction"],0)
            db.session.add(PayrollRateVersion(effective_from=day,rates=DEFAULT_RATES,
                policy=dict(DEFAULT_POLICY,deduct_lateness=True,attendance_deduction_basis="Reviewed company attendance rule for actual unworked time."),reason="Authorized company attendance policy"))
            db.session.commit()
            no_choice = self.post("/api/payroll/preview",data).json
            self.assertEqual(no_choice["lateness_deduction"],0)
            authorized = self.post("/api/payroll/preview",dict(data,use_attendance=True)).json
            self.assertAlmostEqual(authorized["lateness_deduction"],228.69)
            self.assertEqual(self.post("/api/payroll/preview",dict(data,use_attendance="false")).status_code,400)

    def test_payroll_can_exclude_grace_without_changing_recorded_delay(self):
        day=datetime(2026,12,3).date()
        row=Attendance(employee=self.employee,shift=self.shift,shift_date=day,
            time_in=to_utc(datetime(2026,12,3,9,20,30)),time_out=to_utc(datetime(2026,12,3,17)))
        refresh_attendance(row);db.session.add(row)
        db.session.add(PayrollRateVersion(effective_from=day,rates=DEFAULT_RATES,
            policy=dict(DEFAULT_POLICY,deduct_lateness=True,late_deduction_mode="after_grace",
                attendance_deduction_basis="Reviewed policy waives the first fifteen minutes of delay."),reason="Use employee grace allowance"))
        db.session.commit()
        result=self.post('/api/payroll/preview',{'employee_id':self.employee_id,'starts_on':str(day),
            'ends_on':str(day),'frequency':'monthly','use_attendance':True}).json
        self.assertEqual(result['attendance_summary']['late_seconds'],4830)
        self.assertEqual(result['deductible_late_seconds'],3930)
        self.assertEqual(result['lateness_deduction'],186.08)
        self.assertEqual(result['attendance_deduction_details'][0]['recorded_late_seconds'],4830)
        self.assertEqual(db.session.get(Attendance,row.id).late_seconds,4830)

    def test_legacy_authorization_without_reviewed_basis_cannot_deduct(self):
        day=datetime(2026,12,3).date()
        row=Attendance(employee=self.employee,shift=self.shift,shift_date=day,
            time_in=to_utc(datetime(2026,12,3,9)),time_out=to_utc(datetime(2026,12,3,17)))
        refresh_attendance(row);db.session.add(row)
        db.session.add(PayrollRateVersion(effective_from=day,rates=DEFAULT_RATES,
            policy=dict(DEFAULT_POLICY,deduct_lateness=True),reason="Legacy enabled policy without documented basis"))
        db.session.commit()
        result=self.post('/api/payroll/preview',{'employee_id':self.employee_id,'starts_on':str(day),
            'ends_on':str(day),'frequency':'monthly','use_attendance':True}).json
        self.assertEqual(result['deductible_late_seconds'],0)
        self.assertEqual(result['lateness_deduction'],0)
        self.assertIn('reviewed attendance deduction policy',str(result['review_issues']))

    def test_after_end_arrival_is_not_an_automatic_excessive_payroll_deduction(self):
        day=datetime(2026,12,3).date()
        row=Attendance(employee=self.employee,shift=self.shift,shift_date=day,
            time_in=to_utc(datetime(2026,12,3,19)),time_out=to_utc(datetime(2026,12,3,20)))
        refresh_attendance(row);db.session.add(row)
        db.session.add(PayrollRateVersion(effective_from=day,rates=DEFAULT_RATES,
            policy=dict(DEFAULT_POLICY,deduct_lateness=True,
                attendance_deduction_basis="Reviewed actual unworked time policy with no punitive rounding."),reason="Reviewed company attendance policy"))
        db.session.commit()
        result=self.post('/api/payroll/preview',{'employee_id':self.employee_id,'starts_on':str(day),
            'ends_on':str(day),'frequency':'monthly','use_attendance':True}).json
        self.assertEqual(result['attendance_summary']['late_seconds'],39600)
        self.assertEqual(result['lateness_deduction'],0)
        self.assertTrue(result['attendance_deduction_details'][0]['needs_review'])
        self.assertIn('exceed scheduled paid time',str(result['review_issues']))

    def test_settings_require_basis_and_valid_grace_treatment_before_authorization(self):
        db.session.query(Payroll).delete();db.session.commit()
        data={'effective_from':'2026-12-04','rates':DEFAULT_RATES,'policy':dict(DEFAULT_POLICY,deduct_lateness=True),
            'reason':'Reviewed attendance rules for the following payroll cutoff.'}
        self.assertEqual(self.post('/api/settings/rates',data).status_code,400)
        data['policy']['attendance_deduction_basis']='Applicable signed company attendance policy reviewed by HR.'
        data['policy']['late_deduction_mode']={}
        self.assertEqual(self.post('/api/settings/rates',data).status_code,400)
        data['policy']['late_deduction_mode']='after_grace'
        saved=self.post('/api/settings/rates',data)
        self.assertEqual(saved.status_code,200,saved.json)
        self.assertIn(data['policy']['attendance_deduction_basis'],self.client.get('/api/live-view?page=settings').json['html'])

    def test_employee_views_show_own_lateness_without_hr_dashboard_access(self):
        own = db.session.scalar(select(Employee).where(Employee.email=="employee@workforce.com"))
        day = datetime(2026,12,3).date()
        db.session.query(Attendance).filter_by(employee_id=own.id,shift_date=day).delete()
        row = Attendance(employee=own,shift=own.shift,shift_date=day,time_in=to_utc(datetime(2026,12,3,9)))
        refresh_attendance(row); db.session.add(row); db.session.commit()
        self.as_role("employee@workforce.com")
        with self.at(datetime(2026,12,3,10)):
            for page in ["portal","attendance","dtr"]:
                response=self.client.get(f"/api/live-view?page={page}")
                self.assertEqual(response.status_code,200,page)
                self.assertIn("60 min",response.json["html"])
                self.assertIn(">Present<",response.json["html"])
                self.assertIn(">Late<",response.json["html"])
            self.assertEqual(self.client.get("/api/live-view?page=dashboard").status_code,403)
            self.assertEqual(self.post("/api/attendance/override",{}).status_code,403)
