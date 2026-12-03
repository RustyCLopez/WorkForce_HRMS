import gzip
import json
import tempfile
import unittest
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from pathlib import Path

from sqlalchemy import func, select

from app import db
from app.backup import create_backup, restore_backup
from app.models import (Attendance, AuditLog, CorrectionRequest, Employee, LeaveRequest,
                        OvertimeRequest, Payroll, PayrollRateVersion, ScanLog, Shift, ShiftAssignment, User)
from app.services import DEFAULT_RATES, compute_payroll, local_date, refresh_attendance, shift_for, to_utc
from app.workflow_services import DEFAULT_POLICY, dtr, leave_ledger, rate_configuration
from tests import test_workforce as baseline


class WorkflowTests(unittest.TestCase):
    setUp = baseline.WorkForceTests.setUp
    tearDown = baseline.WorkForceTests.tearDown
    csrf = baseline.WorkForceTests.csrf
    login = baseline.WorkForceTests.login
    post = baseline.WorkForceTests.post
    as_role = baseline.WorkForceTests.as_role
    payroll_data = baseline.WorkForceTests.payroll_data

    def recorded_shift(self, overtime=60, day=None, employee=None, open_shift=False):
        employee = employee or self.employee
        day = day or local_date() - timedelta(days=3)
        employee.hired_on = min(employee.hired_on, day - timedelta(days=40))
        row = Attendance(employee_id=employee.id, shift_id=employee.shift_id, shift_date=day,
            time_in=to_utc(datetime.combine(day, time(8))),
            time_out=None if open_shift else to_utc(datetime.combine(day, time(17)) + timedelta(minutes=overtime)))
        row.shift = employee.shift
        refresh_attendance(row)
        db.session.add(row)
        db.session.commit()
        return row

    def test_new_pages_and_live_views_for_each_role(self):
        for email in ["admin@workforce.com", "hr@workforce.com", "employee@workforce.com"]:
            self.as_role(email)
            for page in ["dtr", "requests"]:
                response = self.client.get('/' + page)
                self.assertEqual(response.status_code, 200, response.get_data(as_text=True)[:500])
                self.assertEqual(self.client.get('/api/live-view?page=' + page).status_code, 200)
            if email.startswith("employee"):
                body = self.client.get('/dtr').get_data(as_text=True)
                self.assertNotIn("Test Person", body)
                self.assertEqual(self.client.get(f'/dtr?employee_id={self.employee_id}').status_code, 403)
                self.assertEqual(self.client.get(f'/dtr/{self.employee_id}.csv').status_code, 403)

    def test_dtr_includes_absence_leave_rest_day_and_totals(self):
        day = local_date() - timedelta(days=10)
        self.employee.hired_on = day
        self.employee.shift.weekdays = "0,1,2,3,4,5,6"
        db.session.add(LeaveRequest(employee_id=self.employee_id, kind="Unpaid", starts_on=day + timedelta(days=1),
            ends_on=day + timedelta(days=1), days=1, reason="Approved unpaid leave", status="Approved"))
        db.session.commit()
        row = self.recorded_shift(day=day + timedelta(days=2), overtime=60)
        result = dtr(self.employee, day, day + timedelta(days=2))
        self.assertEqual([r['status'] for r in result['rows']], ['Absent', 'Unpaid leave', 'Present'])
        self.assertEqual(result['totals']['absent'], 1)
        self.assertEqual(result['totals']['unpaid'], 1)
        self.assertEqual(result['totals']['worked'], 540)
        self.assertEqual(result['totals']['approved_ot'], 0)
        self.assertEqual(result['totals']['potential_ot'], 60)
        for extension in ['csv', 'pdf']:
            response = self.client.get(f'/dtr/{self.employee_id}.{extension}?start={day}&end={day + timedelta(days=2)}')
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.data.startswith(b'%PDF') if extension == 'pdf' else b'Absent' in response.data)

    def test_dtr_overnight_and_employment_boundaries(self):
        night = db.session.scalar(select(Shift).where(Shift.name == 'Night'))
        day = local_date() - timedelta(days=3)
        self.employee.hired_on, self.employee.shift = day, night
        row = Attendance(employee_id=self.employee_id, shift=night, shift_date=day,
            time_in=to_utc(datetime.combine(day, time(22))), time_out=to_utc(datetime.combine(day + timedelta(days=1), time(7))))
        refresh_attendance(row)
        db.session.add(row)
        db.session.commit()
        result = dtr(self.employee, day - timedelta(days=1), day)
        self.assertEqual(result['rows'][0]['status'], 'Before employment')
        self.assertEqual(result['rows'][1]['worked'], 480)
        self.assertIn('(+1 day)', result['rows'][1]['hours'])

    def test_overtime_approval_caps_payroll_and_rejects_duplicates(self):
        row = self.recorded_shift(overtime=90)
        request = self.post('/api/overtime', {'attendance_id': row.id, 'requested_minutes': 60, 'reason': 'Completed required client support work.'})
        self.assertEqual(request.status_code, 200, request.json)
        self.assertEqual(self.post('/api/overtime', {'attendance_id': row.id, 'requested_minutes': 60, 'reason': 'Duplicate overtime request.'}).status_code, 409)
        ot = db.session.scalar(select(OvertimeRequest).where(OvertimeRequest.attendance_id == row.id))
        endpoint = f'/api/requests/overtime/{ot.id}/decision'
        self.as_role('hr@workforce.com')
        self.assertEqual(self.post(endpoint, {'decision': 'Approved', 'approved_minutes': 61, 'reason': 'Verified client coverage for this shift.'}).status_code, 400)
        self.assertEqual(self.post(endpoint, {'decision': 'Approved', 'approved_minutes': 45, 'reason': 'Verified approved portion of client support.'}).status_code, 200)
        data = self.payroll_data(starts_on=str(row.shift_date), ends_on=str(row.shift_date), overtime_hours=.75)
        preview = self.post('/api/payroll/preview', data)
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual(preview.json['approved_overtime_available'], .75)
        self.assertEqual(self.post('/api/payroll/preview', dict(data, overtime_hours=1)).status_code, 400)
        self.assertEqual(preview.json['attendance_summary']['potential_ot'], 90)

    def test_overtime_requires_completed_own_attendance_and_other_reviewer(self):
        row = self.recorded_shift(open_shift=True)
        data = {'attendance_id': row.id, 'requested_minutes': 10, 'reason': 'Support work after the assigned shift.'}
        self.assertEqual(self.post('/api/overtime', data).status_code, 400)
        row.time_out = to_utc(datetime.combine(row.shift_date, time(18)))
        refresh_attendance(row)
        self.employee.user = db.session.scalar(select(User).where(User.email == 'hr@workforce.com'))
        db.session.commit()
        self.as_role('employee@workforce.com')
        self.assertEqual(self.post('/api/overtime', data).status_code, 403)
        self.as_role('hr@workforce.com')
        self.assertEqual(self.post('/api/overtime', data).status_code, 200)
        ot = db.session.scalar(select(OvertimeRequest).where(OvertimeRequest.attendance_id == row.id))
        self.assertEqual(self.post(f'/api/requests/overtime/{ot.id}/decision', {'decision': 'Approved', 'approved_minutes': 10, 'reason': 'Attempting own review is not permitted.'}).status_code, 403)

    def test_correction_changes_attendance_only_on_approval(self):
        own = db.session.scalar(select(Employee).where(Employee.email == 'employee@workforce.com'))
        # This scenario needs an unlocked cutoff, regardless of today's month.
        db.session.query(Payroll).filter_by(employee_id=own.id).delete()
        db.session.commit()
        day = local_date() - timedelta(days=15)
        self.as_role('employee@workforce.com')
        data = {'employee_id': own.id, 'date': str(day), 'category': 'Missed scan', 'time_in': f'{day}T08:00',
                'time_out': f'{day}T17:00', 'reason': 'Forgot to scan after a verified team assignment.'}
        self.assertEqual(self.post('/api/corrections', data).status_code, 200)
        self.assertIsNone(db.session.scalar(select(Attendance).where(Attendance.employee_id == own.id, Attendance.shift_date == day)))
        self.assertEqual(self.post('/api/corrections', data).status_code, 409)
        correction = db.session.scalar(select(CorrectionRequest).where(CorrectionRequest.employee_id == own.id))
        self.as_role('hr@workforce.com')
        response = self.post(f'/api/requests/corrections/{correction.id}/decision', {'decision': 'Approved', 'reason': 'Team lead confirmed the recorded working hours.'})
        self.assertEqual(response.status_code, 200, response.json)
        record = db.session.scalar(select(Attendance).where(Attendance.employee_id == own.id, Attendance.shift_date == day))
        self.assertEqual(record.source, 'HR Adjusted')
        self.assertEqual(record.worked_minutes, 480)
        self.assertIsNotNone(db.session.scalar(select(AuditLog).where(AuditLog.action == 'Attendance override')))

    def test_stale_correction_cannot_overwrite_new_attendance(self):
        row = self.recorded_shift(overtime=0)
        day = row.shift_date
        data = {'employee_id': self.employee_id, 'date': str(day), 'category': 'Missed scan',
                'time_in': f'{day}T08:00', 'time_out': f'{day}T17:30', 'reason': 'Verified correction requested for the shift.'}
        self.assertEqual(self.post('/api/corrections', data).status_code, 200)
        correction = db.session.scalar(select(CorrectionRequest).where(CorrectionRequest.employee_id == self.employee_id))
        self.assertEqual(self.post('/api/attendance/override', dict(data, time_out=f'{day}T17:15')).status_code, 200)
        self.assertEqual(self.post(f'/api/requests/corrections/{correction.id}/decision', {'decision': 'Approved', 'reason': 'Review attempted after another HR correction.'}).status_code, 409)
        self.assertEqual(db.session.get(Attendance, row.id).overtime_minutes, 15)

    def test_correction_preserves_full_employee_and_reviewer_reasons(self):
        day = local_date() - timedelta(days=3)
        data = {'employee_id': self.employee_id, 'date': str(day), 'category': 'Missed scan',
                'time_in': f'{day}T08:00', 'time_out': f'{day}T17:00', 'reason': 'E' * 1000}
        self.assertEqual(self.post('/api/corrections', data).status_code, 200)
        correction = db.session.scalar(select(CorrectionRequest).where(CorrectionRequest.employee_id == self.employee_id))
        response = self.post(f'/api/requests/corrections/{correction.id}/decision', {'decision': 'Approved', 'reason': 'H' * 1000})
        self.assertEqual(response.status_code, 200, response.json)
        log = db.session.scalar(select(AuditLog).where(AuditLog.action == 'Attendance override'))
        self.assertIn('E' * 1000, log.reason)
        self.assertIn('H' * 1000, log.reason)

    def test_adjustment_returns_approved_overtime_for_review(self):
        row = self.recorded_shift()
        db.session.add(OvertimeRequest(employee_id=self.employee_id, attendance_id=row.id, requested_minutes=60,
            approved_minutes=60, reason='Approved overtime work.', status='Approved'))
        db.session.commit()
        response = self.post('/api/attendance/override', {'employee_id': self.employee_id, 'date': str(row.shift_date),
            'category': 'Missed scan', 'time_in': str(row.shift_date)+'T08:00', 'time_out': str(row.shift_date)+'T17:30',
            'reason': 'Corrected working hours after a supervisor review.'})
        self.assertEqual(response.status_code, 200, response.json)
        ot = db.session.scalar(select(OvertimeRequest).where(OvertimeRequest.attendance_id == row.id))
        self.assertEqual((ot.status, ot.approved_minutes), ('Pending', 0))

    def test_payroll_review_blocks_missing_out_pending_and_unreviewed_ot(self):
        row = self.recorded_shift(open_shift=True)
        data = self.payroll_data(starts_on=str(row.shift_date), ends_on=str(row.shift_date), status='Finalized', review_confirmed=True)
        preview = self.post('/api/payroll/preview', data)
        self.assertIn('missing Time Out', str(preview.json['review_issues']))
        self.assertEqual(self.post('/api/payroll', data).status_code, 409)
        row.time_out = to_utc(datetime.combine(row.shift_date, time(18)))
        refresh_attendance(row)
        db.session.commit()
        self.assertEqual(self.post('/api/payroll', data).status_code, 409)

    def test_finalized_payroll_has_full_snapshot_and_locks_requests(self):
        # A one-day hire at month end still belongs to the canonical month cutoff.
        day=local_date().replace(day=1)-timedelta(days=1)
        row = self.recorded_shift(overtime=0,day=day)
        self.employee.hired_on=day
        db.session.commit()
        data = self.payroll_data(starts_on=str(row.shift_date), ends_on=str(row.shift_date), status='Finalized')
        self.assertEqual(self.post('/api/payroll', data).status_code, 400)
        response = self.post('/api/payroll', dict(data, review_confirmed=True))
        self.assertEqual(response.status_code, 200, response.json)
        figures = db.session.get(Payroll, response.json['id']).figures
        self.assertIn('rates', figures['configuration'])
        self.assertIn('policy', figures['configuration'])
        self.assertEqual(figures['dtr_snapshot'][0]['worked'], 480)
        self.assertIn('reviewed_by', figures)
        self.assertEqual(self.post('/api/corrections', {'employee_id': self.employee_id, 'date': str(row.shift_date),
            'category': 'Missed scan', 'time_in': str(row.shift_date)+'T08:00', 'reason': 'This shift is already in finalized payroll.'}).status_code, 409)

    def test_effective_rates_and_absence_policy_apply_by_cutoff(self):
        # Isolate effective-date behavior from finalized fixture payslips and month boundaries.
        db.session.query(Payroll).delete()
        day = local_date().replace(day=1) - timedelta(days=10)
        self.employee.hired_on = day - timedelta(days=5)
        db.session.commit()
        rates = deepcopy(DEFAULT_RATES)
        rates['version'] = 'Test reviewed contribution configuration'
        policy = dict(DEFAULT_POLICY, deduct_absences=True, deduct_unpaid_leave=True)
        response = self.post('/api/settings/rates', {'effective_from': str(day), 'rates': rates, 'policy': policy,
            'reason': 'Company reviewed the new absence deduction policy.'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertFalse(rate_configuration(day - timedelta(days=1))['policy']['deduct_absences'])
        self.assertTrue(rate_configuration(day)['policy']['deduct_absences'])
        db.session.add(LeaveRequest(employee_id=self.employee_id, kind='Unpaid', starts_on=day+timedelta(days=1),
            ends_on=day+timedelta(days=1), days=1, reason='Approved unpaid leave', status='Approved'))
        db.session.commit()
        end=local_date().replace(day=1)-timedelta(days=1)
        for offset in range(2,(end-day).days+1):
            self.recorded_shift(overtime=0,day=day+timedelta(days=offset))
        data = self.payroll_data(starts_on=str(day), ends_on=str(end))
        preview = self.post('/api/payroll/preview', data)
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertAlmostEqual(preview.json['absence_deduction'], 1363.64)
        self.assertAlmostEqual(preview.json['unpaid_leave_deduction'], 1363.64)
        self.assertEqual(self.post('/api/payroll/preview', dict(data, starts_on=str(day-timedelta(days=1)))).status_code, 400)
        self.assertEqual(self.post('/api/settings/rates', {'effective_from': str(day), 'rates': rates, 'policy': policy,
            'reason': 'Duplicate date must preserve the first configuration.'}).status_code, 409)

    def test_future_assignment_edit_cancel_overlap_and_history(self):
        day = local_date() + timedelta(days=10)
        data = {'employee_id': self.employee_id, 'shift_id': self.shift.id, 'starts_on': str(day), 'ends_on': str(day+timedelta(days=2))}
        self.assertEqual(self.post('/api/schedules', data).status_code, 200)
        assignment = db.session.scalar(select(ShiftAssignment).where(ShiftAssignment.employee_id == self.employee_id))
        night = db.session.scalar(select(Shift).where(Shift.name=='Night'))
        edited = self.post(f'/api/schedules/{assignment.id}/edit', dict(data, shift_id=night.id, reason='Updated client coverage for the upcoming rotation.'))
        self.assertEqual(edited.status_code, 200, edited.json)
        self.assertEqual(shift_for(self.employee, day).id, night.id)
        self.assertEqual(self.post(f'/api/schedules/{assignment.id}/cancel', {'reason': 'Client coverage no longer needs this rotation.'}).status_code, 200)
        self.assertIsNotNone(db.session.get(ShiftAssignment, assignment.id).cancelled_at)
        self.assertEqual(shift_for(self.employee, day).id, self.shift.id)
        self.assertEqual(self.post('/api/schedules', data).status_code, 200)
        self.assertEqual(self.client.get('/schedules').status_code, 200)

    def test_leave_reason_reservation_and_cancellation(self):
        day = local_date() + timedelta(days=20)
        data = {'employee_id': self.employee_id, 'kind': 'Vacation', 'starts_on': str(day), 'ends_on': str(day), 'reason': 'Planned personal commitment with advance notice.'}
        self.assertEqual(self.post('/api/leave', data).status_code, 200)
        leave = db.session.scalar(select(LeaveRequest).where(LeaveRequest.employee_id == self.employee_id))
        self.assertEqual(leave_ledger(self.employee, day.year)['reserved'], 1)
        self.assertEqual(self.post(f'/api/leave/{leave.id}/decision', {'decision': 'Rejected'}).status_code, 400)
        self.assertEqual(self.post(f'/api/leave/{leave.id}/decision', {'decision': 'Approved', 'reason': 'Verified staffing and available leave allowance.'}).status_code, 200)
        self.assertEqual(leave_ledger(self.employee, day.year)['used'], 1)
        self.assertEqual(self.post(f'/api/leave/{leave.id}/cancel', {'reason': 'Personal plans changed before the leave started.'}).status_code, 200)
        self.assertEqual(leave_ledger(self.employee, day.year)['available'], 15)
        self.assertEqual(self.client.get('/leave?year='+str(day.year)).status_code, 200)

    def test_history_search_finds_records_older_than_200_and_paginates(self):
        db.session.add(ScanLog(employee_id=self.employee_id, outcome='Expired', detail='UNIQUE-OLDER-SCAN', device='Test phone'))
        db.session.flush()
        db.session.add_all([ScanLog(employee_id=self.employee_id, outcome='Time In', detail='Recent scan') for i in range(210)])
        db.session.commit()
        response = self.client.get('/scan-history?q=UNIQUE-OLDER-SCAN')
        self.assertEqual(response.status_code, 200)
        self.assertIn('UNIQUE-OLDER-SCAN', response.get_data(as_text=True))
        body = self.client.get('/scan-history?p=2').get_data(as_text=True)
        self.assertIn('Page 2 of', body)
        live = self.client.get('/api/live-view?page=scan-history&p=2')
        self.assertEqual(live.status_code, 200)
        self.assertIn('/scan-history?p=1', live.json['html'])
        self.assertEqual(self.client.get('/audit?q=nonexistent').status_code, 200)

    def test_backup_roundtrip_and_nonempty_restore_protection(self):
        expected = db.session.scalar(select(func.count()).select_from(Employee))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test-backup.json.gz'
            result = create_backup(path)
            self.assertGreater(result['records'], expected)
            original = path.read_bytes()
            with self.assertRaises(ValueError):
                create_backup(path)
            self.assertEqual(path.read_bytes(), original)
            with self.assertRaisesRegex(ValueError, 'empty database'):
                restore_backup(path, db.engine.url.database)
            db.session.remove()
            db.drop_all()
            db.create_all()
            restored = restore_backup(path, db.engine.url.database)
            self.assertEqual(restored, result['records'])
            self.assertEqual(db.session.scalar(select(func.count()).select_from(Employee)), expected)

    def test_backup_detects_corruption_and_wrong_target(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test-backup.json.gz'
            create_backup(path)
            with self.assertRaisesRegex(ValueError, 'confirmation'):
                restore_backup(path, 'wrong-database')
            document = json.loads(gzip.decompress(path.read_bytes()))
            document['rows']['employee'][0]['name'] = 'Tampered record'
            path.write_bytes(gzip.compress(json.dumps(document).encode()))
            with self.assertRaisesRegex(ValueError, 'checksum'):
                restore_backup(path, db.engine.url.database)

    def test_exact_approved_minutes_and_pending_recheck_after_zero_overtime(self):
        row = self.recorded_shift(overtime=1)
        ot = OvertimeRequest(employee_id=self.employee_id, attendance_id=row.id, requested_minutes=1,
            approved_minutes=1, reason='Verified one minute of ordinary overtime.', status='Approved')
        db.session.add(ot)
        db.session.commit()
        data = self.payroll_data(starts_on=str(row.shift_date), ends_on=str(row.shift_date), use_all_approved_ot=True)
        result = self.post('/api/payroll/preview', data)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertAlmostEqual(result.json['overtime'], 3.55)
        self.assertEqual(self.post('/api/payroll/preview', dict(data, use_all_approved_ot=False, overtime_hours=.02)).status_code, 400)
        row.time_out = to_utc(datetime.combine(row.shift_date, time(17)))
        refresh_attendance(row)
        ot.status, ot.approved_minutes = 'Pending', 0
        db.session.commit()
        result = self.post('/api/payroll/preview', data)
        self.assertIn('pending overtime', str(result.json['review_issues']))

    def test_employee_overview_matches_reserved_leave_ledger(self):
        self.as_role('employee@workforce.com')
        employee = db.session.scalar(select(Employee).where(Employee.email=='employee@workforce.com'))
        day=local_date()+timedelta(days=10)
        while day.weekday()>=5:
            day+=timedelta(days=1)
        response=self.post('/api/leave', {'employee_id':employee.id,'kind':'Vacation','starts_on':str(day),
            'ends_on':str(day),'reason':'Reserve leave days for the planned family event.'})
        self.assertEqual(response.status_code,200,response.json)
        ledger=leave_ledger(employee,day.year)
        body=self.client.get('/portal').get_data(as_text=True)
        self.assertIn(f'<strong>{ledger["available"]} <small>days</small></strong>',body)
        self.assertIn(f'{ledger["reserved"]} reserved day(s)',body)


if __name__ == '__main__':
    unittest.main()
