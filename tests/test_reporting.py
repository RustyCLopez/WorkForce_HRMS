"""Report selections, snapshots, query volume and realtime role boundaries."""
import csv
import io
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from sqlalchemy import event, select

from app import db
from app.models import Attendance, Employee, LeaveRequest, Payroll
from app.reporting import analytics, report_filters
from app.services import local_date, to_utc
from tests import test_workforce as baseline


class ReportingTests(unittest.TestCase):
    setUp = baseline.WorkForceTests.setUp
    tearDown = baseline.WorkForceTests.tearDown
    csrf = baseline.WorkForceTests.csrf
    login = baseline.WorkForceTests.login
    post = baseline.WorkForceTests.post
    as_role = baseline.WorkForceTests.as_role

    def test_export_and_preview_share_literal_employee_department_and_period_filters(self):
        self.employee.name = "Report 100%_ Person"
        other = Employee(number="RPT-OTHER", name="Report 100xy Person", email="rpt.other@example.com",
            department="Testing", position="Staff", salary=20000, hired_on=local_date(), shift=self.shift)
        day = local_date()
        for employee in (self.employee, other):
            db.session.add(Attendance(employee=employee, shift=self.shift, shift_date=day,
                time_in=to_utc(datetime.combine(day, self.shift.start))))
        db.session.commit()
        arguments = {"start": str(day), "end": str(day), "q": "100%_", "department": "Testing"}
        query = urlencode(arguments)
        response = self.client.get("/reports/attendance.csv?" + query)
        self.assertEqual(response.status_code, 200)
        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True).lstrip("\ufeff"))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], self.employee.number)
        page = self.client.get("/reports?kind=attendance&" + query).get_data(as_text=True)
        self.assertIn("Report 100%_ Person", page)
        self.assertNotIn("Report 100xy Person</td>", page)
        self.assertIn("1 matching record", page)
        self.assertIn("q=100%25_", page)
        self.assertEqual(self.client.get("/reports/attendance.csv?" + urlencode(dict(arguments, department="Other"))).get_data(as_text=True).count("\n"), 1)

    def test_analytics_keeps_late_present_and_draft_payroll_separate(self):
        day = local_date()
        db.session.add(Attendance(employee=self.employee, shift=self.shift, shift_date=day,
            time_in=to_utc(datetime.combine(day, self.shift.start)), presence_status="Present",
            punctuality_status="Late", status="Late", late_seconds=1077, late_minutes=Decimal("17.95"), worked_minutes=420))
        for status, net in (("Finalized", 1234.56), ("Draft", 987.65)):
            db.session.add(Payroll(employee=self.employee, starts_on=day-timedelta(days=2), ends_on=day+timedelta(days=2 if status=="Finalized" else 1),
                frequency="monthly", status=status, created_by=1,
                figures={"gross": net+100, "total_deductions": 100, "net": net, "large_snapshot": "private-detail"*1000}))
        db.session.add(LeaveRequest(employee=self.employee, kind="Vacation", starts_on=day+timedelta(days=1),
            ends_on=day+timedelta(days=2), days=2, reason="Future approved leave", status="Approved"))
        db.session.commit()
        with self.app.test_request_context("/reports?" + urlencode({"q": self.employee.number, "start": str(day), "end": str(day)})):
            data = analytics(report_filters())
        self.assertEqual(data["totals"]["records"], 1)
        self.assertEqual(data["totals"]["present"], 1)
        self.assertEqual(data["totals"]["late"], 1)
        self.assertEqual(data["totals"]["late_seconds"], 1077)
        self.assertEqual(data["payroll"]["Finalized"]["net"], Decimal("1234.56"))
        self.assertEqual(data["payroll"]["Draft"]["net"], Decimal("987.65"))
        self.assertNotIn("Approved", data["leaves"])

    def test_pagination_exports_all_filtered_rows_and_live_updates_recover(self):
        for index in range(30):
            db.session.add(Employee(number=f"RPT-{index:02}", name=f"Report Employee {index:02}",
                email=f"report{index}@example.com", department="Reports", position="Analyst", salary=20000,
                hired_on=local_date(), shift=self.shift))
        db.session.commit()
        first = self.client.get("/api/live-view?page=reports&kind=employees&department=Reports")
        self.assertEqual(first.status_code, 200)
        self.assertIn("30 matching records", first.json["html"])
        self.assertIn("Report Employee 24</td>", first.json["html"])
        self.assertNotIn("Report Employee 25</td>", first.json["html"])
        second = self.client.get("/reports?kind=employees&department=Reports&p=2").get_data(as_text=True)
        self.assertIn("Report Employee 29</td>", second)
        exported = self.client.get("/reports/employees.csv?department=Reports")
        self.assertEqual(len(list(csv.reader(io.StringIO(exported.get_data(as_text=True))))), 31)
        # Export creates a legitimate audit invalidation; compare after that write.
        latest = self.client.get("/api/live-view?page=reports&kind=employees&department=Reports")
        unchanged = self.client.get("/api/live-view?page=reports&kind=employees&department=Reports", headers={"If-None-Match":latest.headers["ETag"]})
        self.assertEqual(unchanged.status_code, 304)
        person = db.session.scalar(select(Employee).where(Employee.number=="RPT-00"))
        person.position = "Updated analyst"
        db.session.commit()
        changed = self.client.get("/api/live-view?page=reports&kind=employees&department=Reports", headers={"If-None-Match":first.headers["ETag"]})
        self.assertIn("Updated analyst", changed.json["html"])

    def test_report_queries_do_not_lazy_load_each_employee_or_full_payroll_snapshots(self):
        day = local_date()
        for index in range(80):
            person = Employee(number=f"QUERY-{index}", name=f"Query Person {index}", email=f"query{index}@example.com",
                department="Query", position="Staff", salary=20000, hired_on=day)
            db.session.add(Attendance(employee=person, shift=self.shift, shift_date=day, time_in=to_utc(datetime.combine(day,self.shift.start))))
        db.session.commit()
        statements = []
        def count(connection, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)
        event.listen(db.engine, "before_cursor_execute", count)
        try:
            response = self.client.get("/reports/attendance.csv?department=Query")
            self.assertEqual(response.status_code, 200)
            self.assertLess(len(statements), 8)
            statements.clear()
            response = self.client.get("/api/live-view?page=reports&department=Query")
            self.assertEqual(response.status_code, 200)
            self.assertLess(len(statements), 22)
            self.assertTrue(any("JSON_EXTRACT" in sql for sql in statements))
            self.assertFalse(any("payroll.figures \nFROM" in sql for sql in statements))
        finally:
            event.remove(db.engine, "before_cursor_execute", count)

    def test_invalid_ranges_formats_and_employee_access_do_not_create_export_audits(self):
        for url in ("/reports?start=2026-12-04&end=2026-12-03", "/reports?start=2025-01-01&end=2026-01-02",
                    "/reports/attendance.csv?start=wrong", "/reports?p=0"):
            self.assertEqual(self.client.get(url).status_code, 400, url)
        self.assertEqual(self.client.get("/reports/attendance.json").status_code, 404)
        self.as_role("employee@workforce.com")
        for url in ("/reports", "/api/live-view?page=reports", "/reports/employees.csv", "/reports/payroll.pdf"):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.as_role("hr@workforce.com")
        self.assertEqual(self.client.get("/reports").status_code, 200)

