"""Repeated seed operations preserve HR-verified identities and legacy safety."""
import unittest

from sqlalchemy import select

from app import db
from app.models import AuditLog, Employee, Setting
from app.names import NAME_FIELDS, normalized_name_parts
from app.sample_data import REGISTRY_KEY, SAMPLE_NAMES, seed_employees
from app.services import inspect_qr
from tests import test_employee_records as records


class SeedNameSafetyTests(unittest.TestCase):
    setUp = records.EmployeeRecordTests.setUp
    tearDown = records.EmployeeRecordTests.tearDown
    csrf = records.EmployeeRecordTests.csrf
    login = records.EmployeeRecordTests.login
    employee_fields = records.EmployeeRecordTests.employee_fields

    def test_reseed_after_hr_verifies_name_preserves_canonical_name_account_and_qr(self):
        seed_employees(existing_rusty=self.employee.number)
        token = self.client.post(f"/api/qr/{self.employee_id}", json={},
            headers={"X-CSRFToken": self.csrf()}).json["token"]
        fields = self.employee_fields()
        fields.pop("name")
        fields.update(number=self.employee.number, email=self.employee.email,
            first_name="Rusty", middle_initial="C", last_name="Lopez", name_extension="")
        saved = self.client.post(f"/api/employees/{self.employee_id}", json=fields,
            headers={"X-CSRFToken": self.csrf()})
        self.assertEqual(saved.status_code, 200, saved.json)
        expected = (self.employee.id, self.employee.public_id, self.employee.user_id,
            self.user.password_hash, self.employee.name, self.employee.full_name, self.user.name,
            tuple(getattr(self.employee, field) for field in NAME_FIELDS))
        self.assertEqual(expected[4:7], ("Rusty C. Lopez",) * 3)
        audits = db.session.query(AuditLog).count()
        for options in ({}, {"existing_rusty": self.employee.number}):
            with self.subTest(options=options):
                result = seed_employees(**options)
                self.assertEqual((result["created"], result["updated"]), (0, 0))
                db.session.expire_all()
                actual = (self.employee.id, self.employee.public_id, self.employee.user_id,
                    self.user.password_hash, self.employee.name, self.employee.full_name, self.user.name,
                    tuple(getattr(self.employee, field) for field in NAME_FIELDS))
                self.assertEqual(actual, expected)
                self.assertEqual(db.session.query(AuditLog).count(), audits)
                employee, _, outcome, _ = inspect_qr(token)
                self.assertIsNone(outcome)
                self.assertEqual(employee.id, self.employee_id)

    def test_other_registered_sample_keeps_verified_multipart_name_and_suffix(self):
        ids = seed_employees(existing_rusty=self.employee.number)["ids"]
        employee = db.session.get(Employee, ids[1])
        values = normalized_name_parts({"first_name": "Ervin Hienz", "middle_initial": "P",
            "last_name": "Cangco", "name_extension": "Jr."})
        for field, value in values.items():
            setattr(employee, field, value)
        db.session.commit()
        result = seed_employees()
        db.session.expire_all()
        self.assertEqual(result["updated"], 0)
        self.assertEqual(employee.name, "Ervin Hienz P. Cangco Jr.")
        self.assertEqual(employee.full_name, employee.name)
        self.assertEqual({field: getattr(employee, field) for field in values}, values)

    def test_unstructured_sample_labels_still_update_without_touching_unrelated_verified_record(self):
        ids = seed_employees(existing_rusty=self.employee.number)["ids"]
        sample = db.session.get(Employee, ids[2])
        sample.name = "Old unstructured sample label"
        for field, value in normalized_name_parts({"first_name": "Noel", "last_name": "Dela Cruz"}).items():
            setattr(self.noel, field, value)
        db.session.commit()
        unrelated = (self.noel.id, self.noel.name, self.noel.full_name, self.noel.email, self.noel.salary,
            tuple(getattr(self.noel, field) for field in NAME_FIELDS))
        result = seed_employees()
        db.session.expire_all()
        self.assertEqual((result["created"], result["updated"]), (0, 1))
        self.assertEqual(sample.name, SAMPLE_NAMES[2])
        self.assertFalse(sample.has_structured_name)
        self.assertEqual((self.noel.id, self.noel.name, self.noel.full_name, self.noel.email, self.noel.salary,
            tuple(getattr(self.noel, field) for field in NAME_FIELDS)), unrelated)
        audit = db.session.scalar(select(AuditLog).where(AuditLog.entity == f"Employee {sample.number}",
            AuditLog.action == "Employee name updated").order_by(AuditLog.id.desc()))
        self.assertEqual(audit.before["name"], "Old unstructured sample label")
        self.assertEqual(audit.after["name"], SAMPLE_NAMES[2])
        self.assertEqual(seed_employees()["updated"], 0)

    def test_verified_name_alone_cannot_adopt_an_unregistered_real_employee(self):
        for field, value in normalized_name_parts({"first_name": "Rusty", "middle_initial": "C", "last_name": "Lopez"}).items():
            setattr(self.employee, field, value)
        db.session.commit()
        before = (db.session.query(Employee).count(), self.employee.name, self.user.name)
        with self.assertRaisesRegex(ValueError, "safely identified"):
            seed_employees(existing_rusty=self.employee.number)
        db.session.rollback()
        self.assertEqual((db.session.query(Employee).count(), self.employee.name, self.user.name), before)
        self.assertIsNone(db.session.scalar(select(Setting).where(Setting.key == REGISTRY_KEY)))
