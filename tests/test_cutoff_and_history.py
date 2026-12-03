"""Regression coverage for payroll overpayment and effective default shifts."""
import unittest
from datetime import date, time

from sqlalchemy import event, select

from app import db
from app.models import DefaultShiftHistory, LeaveRequest, Payroll, Shift, User
from app.services import local_date, shift_for, shift_ranges
from app.workflow_services import dtr, leave_ledger
from tests import test_workforce as baseline


class CutoffAndHistoryTests(unittest.TestCase):
    setUp=baseline.WorkForceTests.setUp
    tearDown=baseline.WorkForceTests.tearDown
    csrf=baseline.WorkForceTests.csrf
    login=baseline.WorkForceTests.login
    post=baseline.WorkForceTests.post
    as_role=baseline.WorkForceTests.as_role
    payroll_data=baseline.WorkForceTests.payroll_data

    def fields(self,**changes):
        employee=self.employee
        data={key:getattr(employee,key) for key in ['number','name','email','department','position','employment_type','status']}
        data.update(hired_on=str(employee.hired_on),salary=str(employee.salary),shift_id=employee.shift_id)
        return dict(data,**changes)

    def test_two_one_day_cutoffs_are_prorated_and_cannot_be_finalized(self):
        self.employee.hired_on=date(2026,11,1)
        db.session.commit()
        for day in [1,2]:
            data=self.payroll_data(starts_on=f'2026-11-{day:02}',ends_on=f'2026-11-{day:02}',status='Finalized',review_confirmed=True)
            preview=self.post('/api/payroll/preview',data)
            self.assertEqual(preview.status_code,200,preview.json)
            self.assertEqual(preview.json['base_pay'],1000)
            self.assertEqual(preview.json['sss'],50)
            self.assertEqual(preview.json['philhealth'],25)
            self.assertIn('arbitrary partial',str(preview.json['review_issues']))
            self.assertEqual(self.post('/api/payroll',data).status_code,409)
        self.assertFalse(db.session.scalar(select(Payroll).where(Payroll.employee_id==self.employee_id)))

    def test_semi_monthly_cutoffs_have_half_salary_and_cannot_cross_halves(self):
        self.employee.hired_on=date(2026,11,1)
        db.session.commit()
        for start,end in [('2026-11-01','2026-11-15'),('2026-11-16','2026-11-30')]:
            response=self.post('/api/payroll/preview',self.payroll_data(starts_on=start,ends_on=end,frequency='semi-monthly'))
            self.assertEqual(response.status_code,200,response.json)
            self.assertEqual(response.json['base_pay'],15000)
            self.assertEqual(response.json['philhealth'],375)
        self.assertEqual(self.post('/api/payroll/preview',self.payroll_data(starts_on='2026-11-14',ends_on='2026-11-17',frequency='semi-monthly')).status_code,400)

    def test_existing_draft_cannot_hide_another_legacy_finalized_overlap(self):
        self.employee.hired_on=date(2026,11,1)
        admin=db.session.scalar(select(User).where(User.role=='super_admin'))
        for start,end,status in [(date(2026,11,1),date(2026,11,30),'Draft'),(date(2026,11,2),date(2026,11,2),'Finalized')]:
            db.session.add(Payroll(employee_id=self.employee_id,starts_on=start,ends_on=end,
                frequency='monthly',status=status,figures={'net':1000,'preserved':'legacy snapshot'},created_by=admin.id))
        db.session.commit()
        response=self.post('/api/payroll',self.payroll_data(starts_on='2026-11-01',ends_on='2026-11-30'))
        self.assertEqual(response.status_code,409,response.json)
        for row in db.session.scalars(select(Payroll).where(Payroll.employee_id==self.employee_id)):
            self.assertEqual(row.figures['preserved'],'legacy snapshot')

    def test_mid_cutoff_hire_uses_prorated_salary_and_saves_basis(self):
        self.employee.hired_on=date(2026,11,20)
        db.session.commit()
        response=self.post('/api/payroll',self.payroll_data(starts_on='2026-11-01',ends_on='2026-11-30',status='Finalized',review_confirmed=True))
        self.assertEqual(response.status_code,200,response.json)
        figures=db.session.get(Payroll,response.json['id']).figures
        self.assertEqual(figures['base_pay'],11000)
        self.assertEqual(figures['pay_basis']['paid_calendar_days'],11)
        self.assertEqual(figures['pay_basis']['paid_start'],'2026-11-20')
        self.assertTrue(self.client.get(f"/payslips/{response.json['id']}.pdf").data.startswith(b'%PDF'))

    def test_future_default_preserves_absent_and_approved_leave_history(self):
        self.employee.hired_on=date(2026,11,1)
        weekend=Shift(name='Weekend default',start=time(8),end=time(17),break_minutes=60,grace_minutes=15,weekdays='5,6')
        db.session.add(weekend)
        db.session.add(LeaveRequest(employee=self.employee,kind='Vacation',starts_on=date(2026,12,1),ends_on=date(2026,12,1),days=1,status='Approved',reason='Retained approved leave'))
        db.session.commit()
        before=dtr(self.employee,date(2026,11,30),date(2026,12,1))
        response=self.post(f'/api/employees/{self.employee_id}',self.fields(shift_id=weekend.id,
            shift_effective_from='2026-12-04',shift_change_reason='New workweek begins with the upcoming rotation.'))
        self.assertEqual(response.status_code,200,response.json)
        self.assertEqual(shift_for(self.employee,date(2026,12,3)).id,self.shift.id)
        self.assertEqual(shift_for(self.employee,date(2026,12,4)).id,weekend.id)
        after=dtr(self.employee,date(2026,11,30),date(2026,12,1))
        self.assertEqual([row['status'] for row in before['rows']],['Absent','Vacation leave'])
        self.assertEqual(before['totals'],after['totals'])
        self.assertEqual(leave_ledger(self.employee,2026)['used'],after['totals']['paid_leave'])
        live=self.client.get('/api/live-view?page=schedules')
        self.assertIn('Default shift history',live.json['html'])
        self.assertIn('Weekend default',live.json['html'])
        unchanged=self.post(f'/api/employees/{self.employee_id}',self.fields(position='Updated position'))
        self.assertEqual(unchanged.status_code,200,unchanged.json)
        self.assertEqual(len(db.session.scalars(select(DefaultShiftHistory).where(DefaultShiftHistory.employee_id==self.employee_id)).all()),2)

    def test_default_change_requires_future_date_reason_and_protects_future_leave(self):
        night=db.session.scalar(select(Shift).where(Shift.name=='Night'))
        endpoint=f'/api/employees/{self.employee_id}'
        data=self.fields(shift_id=night.id,shift_change_reason='Change to the next scheduled default shift.')
        self.assertEqual(self.post(endpoint,data).status_code,400)
        self.assertEqual(self.post(endpoint,dict(data,shift_effective_from=str(local_date()))).status_code,400)
        db.session.add(LeaveRequest(employee=self.employee,kind='Vacation',starts_on=date(2026,12,10),ends_on=date(2026,12,10),days=1,status='Pending',reason='Reserved future working day'))
        db.session.commit()
        self.assertEqual(self.post(endpoint,dict(data,shift_effective_from='2026-12-04')).status_code,409)
        self.assertEqual(self.employee.shift_id,self.shift.id)
        self.assertFalse(db.session.scalar(select(DefaultShiftHistory).where(DefaultShiftHistory.employee_id==self.employee_id)))

    def test_year_of_shift_resolution_uses_two_batch_queries(self):
        statements=[]
        def count(connection,cursor,statement,parameters,context,executemany):
            if statement.lstrip().upper().startswith('SELECT'): statements.append(statement)
        # Preload the baseline relationship, just as the roster query does.
        self.employee.shift
        event.listen(db.engine,'before_cursor_execute',count)
        try:
            shifts=shift_ranges([self.employee],date(2026,1,1),date(2026,12,31))
        finally:
            event.remove(db.engine,'before_cursor_execute',count)
        self.assertEqual(len(shifts),365)
        self.assertEqual(len(statements),2)
