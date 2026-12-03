"""Cutoff, proration and calendar boundaries independent of the machine date."""
import unittest
from calendar import monthrange
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from werkzeug.exceptions import BadRequest

from app.payroll_periods import allocation, cutoff_bounds, payroll_period


class PayrollCalendarTests(unittest.TestCase):
    def test_daily_allocations_sum_to_salary_across_month_lengths_and_leap_year(self):
        for year,month in [(2026,2),(2028,2),(2026,11),(2026,12),(2027,1)]:
            for salary in [Decimal('30000'),Decimal('30000.01')]:
                with self.subTest(year=year,month=month,salary=salary):
                    last=monthrange(year,month)[1]
                    days=[allocation(salary,date(year,month,day),date(year,month,day)) for day in range(1,last+1)]
                    self.assertEqual(sum(days),salary)
                    first=allocation(salary,date(year,month,1),date(year,month,15))
                    second=allocation(salary,date(year,month,16),date(year,month,last))
                    self.assertEqual(first+second,salary)
                    self.assertEqual(sum(days[:15]),first)
                    self.assertEqual(sum(days[15:]),second)

    def test_cutoffs_reject_cross_half_cross_month_and_reversed_dates(self):
        employee=SimpleNamespace(hired_on=date(2025,1,1))
        for start,end,frequency in [(date(2026,12,14),date(2026,12,17),'semi-monthly'),
                (date(2026,12,31),date(2027,1,1),'monthly'),(date(2026,12,3),date(2026,12,2),'monthly')]:
            with self.subTest(start=start,end=end),self.assertRaises(BadRequest):
                payroll_period(employee,start,end,frequency,[])
        self.assertEqual(cutoff_bounds(date(2028,2,29),'semi-monthly'),(date(2028,2,16),date(2028,2,29)))

    def test_short_preview_cannot_be_finalized_as_full_cutoff(self):
        employee=SimpleNamespace(hired_on=date(2025,1,1))
        for day in [1,2]:
            start=date(2026,11,day)
            paid,basis=payroll_period(employee,start,start,'monthly',[])
            self.assertEqual(allocation(30000,paid,start),Decimal('1000.00'))
            self.assertIn('arbitrary partial',basis['finalization_issue'])

    def test_hire_date_and_policy_segments_pay_only_their_covered_days(self):
        employee=SimpleNamespace(hired_on=date(2026,11,20))
        paid,basis=payroll_period(employee,date(2026,11,1),date(2026,11,30),'monthly',[])
        self.assertEqual(paid,employee.hired_on)
        self.assertEqual(allocation(30000,paid,date(2026,11,30)),11000)
        self.assertIsNone(basis['finalization_issue'])
        employee.hired_on=date(2020,1,1)
        versions=[date(1900,1,1),date(2026,11,11)]
        with self.assertRaises(BadRequest):
            payroll_period(employee,date(2026,11,1),date(2026,11,30),'monthly',versions)
        amounts=[]
        for start,end in [(date(2026,11,1),date(2026,11,10)),(date(2026,11,11),date(2026,11,30))]:
            paid,basis=payroll_period(employee,start,end,'monthly',versions)
            self.assertIsNone(basis['finalization_issue'])
            amounts.append(allocation(30000,paid,end))
        self.assertEqual(sum(amounts),30000)
