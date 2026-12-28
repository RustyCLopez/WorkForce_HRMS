"""QA-ENH-001: verified name parts and safe legacy identity preservation."""
import unittest
from datetime import datetime

from sqlalchemy import select

from app import db
from app.models import Attendance, Employee, QRToken, User
from app.names import normalized_name_parts
from app.services import inspect_qr
from tests import test_employee_records as records
from tests.clock import frozen_time


class EmployeeNameTests(unittest.TestCase):
    setUp = records.EmployeeRecordTests.setUp
    tearDown = records.EmployeeRecordTests.tearDown
    csrf = records.EmployeeRecordTests.csrf
    login = records.EmployeeRecordTests.login
    employee_fields = records.EmployeeRecordTests.employee_fields

    def post(self, path, data):
        return self.client.post(path, json=data, headers={"X-CSRFToken": self.csrf()})

    def fields(self, **parts):
        data = self.employee_fields()
        data.pop("name")
        data.update(first_name="Juan", middle_initial="M", last_name="Dela Cruz", name_extension="Jr.")
        data.update(parts)
        return data

    def test_create_persists_parts_and_canonical_name_on_all_employee_views(self):
        data = self.fields(first_name="  Juan   Miguel ", middle_initial=" m. ", last_name=" Dela   Cruz ", name_extension="jr")
        response = self.post("/api/employees", data)
        self.assertEqual(response.status_code, 200, response.json)
        employee = db.session.get(Employee, response.json["id"])
        self.assertEqual((employee.first_name, employee.middle_initial, employee.last_name, employee.name_extension), ("Juan Miguel", "M.", "Dela Cruz", "Jr."))
        self.assertEqual(employee.name, "Juan Miguel M. Dela Cruz Jr.")
        self.assertEqual(employee.full_name, employee.name)
        details = self.client.get(f"/api/employees/{employee.id}").json
        self.assertTrue(details["has_structured_name"])
        self.assertEqual(details["full_name"], employee.name)
        for path in ("/employees", "/payroll", "/schedules", "/id/" + employee.public_id):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn(employee.name, response.get_data(as_text=True))

    def test_required_and_invalid_parts_are_rejected_without_creating_a_record(self):
        original = db.session.query(Employee).count()
        for parts in ({"first_name": " "}, {"last_name": ""}, {"first_name": "123"}, {"last_name": "<script>"}, {"middle_initial": "ABC"}, {"name_extension": "unexpected"}, {"first_name": "A" * 80, "last_name": "B" * 80}):
            with self.subTest(parts=parts):
                response = self.post("/api/employees", self.fields(**parts))
                self.assertEqual(response.status_code, 400, response.json)
                self.assertEqual(db.session.query(Employee).count(), original)

    def test_optional_parts_and_unicode_names_do_not_add_punctuation(self):
        data = self.fields(first_name="María-José", middle_initial="", last_name="O’Neill Dela Peña", name_extension="")
        response = self.post("/api/employees", data)
        self.assertEqual(response.status_code, 200, response.json)
        employee = db.session.get(Employee, response.json["id"])
        self.assertEqual(employee.name, "María-José O’Neill Dela Peña")
        self.assertIsNone(employee.middle_initial)
        self.assertIsNone(employee.name_extension)
        self.assertEqual(normalized_name_parts({"first_name":"李", "last_name":"王", "middle_initial":"a. b."})["name"], "李 A.B. 王")
        self.assertEqual(normalized_name_parts({"first_name":"Hans", "last_name":"Weiss", "middle_initial":"ß"})["middle_initial"], "SS.")
        self.assertEqual(normalized_name_parts({"first_name":"कुमार", "last_name":"दास", "middle_initial":"कु"})["middle_initial"], "कु.")
        for initial in (". .", "1", "ABC", "\u0301A", "A" + "\u0301" * 10):
            with self.subTest(initial=initial), self.assertRaises(ValueError):
                normalized_name_parts({"first_name":"Juan", "last_name":"Cruz", "middle_initial":initial})

    def test_legacy_details_remain_editable_without_guessing_name_parts(self):
        original = self.employee.name
        data = self.employee_fields()
        data.update(number=self.employee.number, email=self.employee.email, department="Updated Operations", preserve_legacy_name=True)
        data.pop("name")
        response = self.post(f"/api/employees/{self.employee_id}", data)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(self.employee.name, original)
        self.assertEqual(self.employee.full_name, original)
        self.assertFalse(self.employee.has_structured_name)
        self.assertEqual(self.employee.department, "Updated Operations")
        self.assertIsNone(self.employee.first_name)
        self.assertEqual(self.user.name, original)
        self.assertEqual(self.post("/api/employees", dict(data, number="OTHER", email="other@example.com")).status_code, 400)

    def test_verified_rename_preserves_identity_links_and_existing_qr(self):
        with frozen_time(datetime(2026, 12, 3, 9)):
            token = self.post(f"/api/qr/{self.employee_id}", {}).json["token"]
            public_id, user_id = self.employee.public_id, self.employee.user_id
            data = self.fields(number=self.employee.number, email=self.employee.email, first_name="Rusty", middle_initial="C", last_name="Lopez", name_extension="")
            response = self.post(f"/api/employees/{self.employee_id}", data)
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(self.employee.name, "Rusty C. Lopez")
            self.assertEqual(self.user.name, self.employee.name)
            self.assertEqual(self.employee.public_id, public_id)
            self.assertEqual(self.employee.user_id, user_id)
            employee, qr, outcome, _ = inspect_qr(token)
            self.assertIsNone(outcome)
            self.assertEqual(employee.id, self.employee_id)
            self.assertEqual(db.session.query(QRToken).count(), 1)
            legacy = self.employee_fields()
            legacy.update(number=self.employee.number, email=self.employee.email, name="Different legacy name")
            self.assertEqual(self.post(f"/api/employees/{self.employee_id}", legacy).status_code, 400)
            self.assertEqual(self.employee.name, "Rusty C. Lopez")

    def test_role_permissions_and_logout_audit_remain_enforced(self):
        self.login("rusty@example.com")
        self.assertEqual(self.post("/api/employees", self.fields()).status_code, 403)
        response = self.client.post("/logout", data={"csrf_token":self.csrf()})
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", self.client.get("/employees").location)
        from app.models import AuditLog
        self.assertIsNotNone(db.session.scalar(select(AuditLog).where(AuditLog.action == "Signed out")))
