"""Verify the additive name migration on disposable historical databases."""
import unittest
import uuid
from datetime import date, datetime, time
from pathlib import Path

import sqlalchemy as sa

from app import create_app, db
from app.models import Employee


PREVIOUS = "a27cb69da561"
REVISION = "b38dc7ae0622"
NAME_FIELDS = ("first_name", "middle_initial", "last_name", "name_extension")
LEGACY_NAME = "  María del Carmen  Dela Cruz Jr.  "


class EmployeeNameMigrationTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__).resolve().parents[1] / "instance" / f"employee-name-migration-{uuid.uuid4().hex}.db"
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "isolated-employee-name-migration-key-at-least-32-characters",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///" + self.path.as_posix(),
        })
        self.runner = self.app.test_cli_runner()
        self.addCleanup(self.cleanup_database)
        self.migrate("upgrade", PREVIOUS)
        self.seed_legacy_records()

    def cleanup_database(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.path.unlink(missing_ok=True)

    def migrate(self, direction, revision):
        result = self.runner.invoke(args=["db", direction, revision])
        self.assertEqual(result.exit_code, 0, result.output)
        return result

    def seed_legacy_records(self):
        with self.app.app_context():
            metadata = sa.MetaData()
            metadata.reflect(bind=db.engine)
            with db.engine.begin() as connection:
                def insert(table, **values):
                    connection.execute(metadata.tables[table].insert().values(**values))

                insert("user", id=17, email="preserved-account@example.com", name=LEGACY_NAME,
                       password_hash="preserved-password-hash", role="employee", active=True,
                       failed_logins=2, photo="workforce/photos/preserved-user.webp")
                insert("shift", id=23, name="Night rotation", start=time(22), end=time(7),
                       break_minutes=60, grace_minutes=15, weekdays="0,1,2,3,4")
                insert("employee", id=31, number="NAME-MIG-31", name=LEGACY_NAME,
                       email="preserved-employee@example.com", contact_number="09123456789",
                       department="Operations", position="Staff", employment_type="Full-time", status="Active",
                       hired_on=date(2026, 1, 1), salary=30000, leave_allowance=15,
                       photo="workforce/photos/preserved-employee.webp", public_id="preserved-digital-id",
                       user_id=17, shift_id=23)
                insert("shift_assignment", id=41, employee_id=31, shift_id=23,
                       starts_on=date(2026, 12, 1), ends_on=date(2026, 12, 31))
                insert("default_shift_history", id=43, employee_id=31, shift_id=23,
                       effective_from=date(2026, 1, 1), reason="Preserve historical schedule",
                       created_at=datetime(2026, 1, 1), created_by=17)
                insert("attendance", id=47, employee_id=31, shift_id=23, shift_date=date(2026, 12, 1),
                       time_in=datetime(2026, 12, 1, 14, 20), time_out=datetime(2026, 12, 1, 23),
                       status="Present", presence_status="Present", punctuality_status="Late", source="QR Scan",
                       late_minutes=20, late_seconds=1200, undertime_minutes=0, overtime_minutes=15, worked_minutes=460)
                insert("qr_token", id=53, employee_id=31, digest="a" * 64,
                       expires_at=datetime(2026, 12, 1, 14, 25), consumed_at=datetime(2026, 12, 1, 14, 20), revoked=False)
                insert("scan_log", id=59, employee_id=31, actor_id=17, created_at=datetime(2026, 12, 1, 14, 20),
                       outcome="Time In", detail="Preserve original scan evidence", device="Preserved scanner")
                insert("leave_request", id=61, employee_id=31, kind="Vacation", starts_on=date(2026, 12, 10),
                       ends_on=date(2026, 12, 10), days=1, reason="Preserved request", status="Approved",
                       reviewed_by=17, reviewed_at=datetime(2026, 12, 2), created_at=datetime(2026, 12, 1))
                insert("payroll", id=67, employee_id=31, starts_on=date(2026, 12, 1), ends_on=date(2026, 12, 15),
                       frequency="semi-monthly", status="Finalized", figures={"net": 12345.67, "basis": "saved payroll"},
                       created_at=datetime(2026, 12, 16), created_by=17)
                insert("notification", id=71, user_id=17, title="Preserved notification", message="Unchanged",
                       read=False, created_at=datetime(2026, 12, 1))
                insert("audit_log", id=73, actor_id=17, action="Employee updated", entity="Employee NAME-MIG-31",
                       before={"name": LEGACY_NAME}, after={"name": LEGACY_NAME}, reason="Preserve audit evidence",
                       created_at=datetime(2026, 12, 1))
                insert("overtime_request", id=79, employee_id=31, attendance_id=47, requested_minutes=15,
                       approved_minutes=15, reason="Preserved overtime", status="Approved", reviewed_by=17,
                       reviewed_at=datetime(2026, 12, 2), created_at=datetime(2026, 12, 1))
                insert("correction_request", id=83, employee_id=31, shift_date=date(2026, 12, 1), category="Time correction",
                       time_in=datetime(2026, 12, 1, 14, 20), time_out=datetime(2026, 12, 1, 23),
                       reason="Preserved correction", status="Pending", original={"attendance_id": 47},
                       created_at=datetime(2026, 12, 2))

    def snapshot(self):
        """Compare all historical columns and foreign-key definitions exactly."""
        with self.app.app_context(), db.engine.connect() as connection:
            inspector = sa.inspect(connection)
            result = {}
            for table in inspector.get_table_names():
                if table == "alembic_version":
                    continue
                columns = [column["name"] for column in inspector.get_columns(table)
                           if not (table == "employee" and column["name"] in NAME_FIELDS)]
                selected = ", ".join(f'"{column}"' for column in columns)
                rows = connection.execute(sa.text(f'SELECT {selected} FROM "{table}" ORDER BY 1')).all()
                foreign_keys = sorted((tuple(key["constrained_columns"]), key["referred_table"], tuple(key["referred_columns"]))
                                      for key in inspector.get_foreign_keys(table))
                result[table] = (columns, [tuple(row) for row in rows], foreign_keys)
            return result

    def assert_legacy_preserved(self, before):
        self.assertEqual(self.snapshot(), before)
        with self.app.app_context():
            employee = db.session.get(Employee, 31)
            self.assertEqual(employee.name, LEGACY_NAME)
            self.assertEqual(employee.full_name, LEGACY_NAME)
            self.assertFalse(employee.has_structured_name)
            self.assertEqual(employee.number, "NAME-MIG-31")
            self.assertEqual(employee.public_id, "preserved-digital-id")
            self.assertEqual(employee.photo, "workforce/photos/preserved-employee.webp")
            self.assertEqual(employee.user.id, 17)
            self.assertEqual(employee.user.name, LEGACY_NAME)
            self.assertEqual(employee.user.photo, "workforce/photos/preserved-user.webp")
            self.assertEqual(employee.user.password_hash, "preserved-password-hash")
            self.assertEqual(employee.shift.id, 23)
            self.assertEqual([getattr(employee, field) for field in NAME_FIELDS], [None] * 4)

    def test_upgrade_is_repeatable_and_preserves_exact_legacy_identity_and_relationships(self):
        before = self.snapshot()
        self.migrate("upgrade", REVISION)
        self.assert_legacy_preserved(before)
        with self.app.app_context(), db.engine.connect() as connection:
            columns = {column["name"]: column for column in sa.inspect(connection).get_columns("employee")}
            for name, length in zip(NAME_FIELDS, (80, 8, 80, 12)):
                self.assertTrue(columns[name]["nullable"])
                self.assertEqual(columns[name]["type"].length, length)
            self.assertEqual(connection.scalar(sa.text("SELECT version_num FROM alembic_version")), REVISION)
        self.migrate("upgrade", REVISION)
        self.assert_legacy_preserved(before)

    def test_each_verified_name_field_prevents_a_lossy_downgrade(self):
        self.migrate("upgrade", REVISION)
        for field, value in zip(NAME_FIELDS, ("María del Carmen", "D.", "Dela Cruz", "Jr.")):
            with self.subTest(field=field):
                with self.app.app_context(), db.engine.begin() as connection:
                    connection.execute(sa.text("UPDATE employee SET first_name=NULL, middle_initial=NULL, last_name=NULL, name_extension=NULL"))
                    connection.execute(sa.text(f"UPDATE employee SET {field}=:value WHERE id=31"), {"value": value})
                before = self.snapshot()
                refused = self.runner.invoke(args=["db", "downgrade", PREVIOUS])
                self.assertNotEqual(refused.exit_code, 0)
                self.assertIn("Verified employee name parts exist", refused.output)
                self.assertEqual(self.snapshot(), before)
                with self.app.app_context(), db.engine.connect() as connection:
                    self.assertEqual(connection.scalar(sa.text("SELECT version_num FROM alembic_version")), REVISION)
                    columns = {column["name"] for column in sa.inspect(connection).get_columns("employee")}
                    self.assertTrue(set(NAME_FIELDS).issubset(columns))
                    self.assertEqual(connection.scalar(sa.text(f"SELECT {field} FROM employee WHERE id=31")), value)

    def test_legacy_only_downgrade_and_reupgrade_preserve_existing_records(self):
        before = self.snapshot()
        self.migrate("upgrade", REVISION)
        self.assert_legacy_preserved(before)
        self.migrate("downgrade", PREVIOUS)
        self.assertEqual(self.snapshot(), before)
        with self.app.app_context(), db.engine.connect() as connection:
            columns = {column["name"] for column in sa.inspect(connection).get_columns("employee")}
            self.assertTrue(set(NAME_FIELDS).isdisjoint(columns))
            self.assertEqual(connection.scalar(sa.text("SELECT version_num FROM alembic_version")), PREVIOUS)
            self.assertEqual(connection.scalar(sa.text("SELECT name FROM employee WHERE id=31")), LEGACY_NAME)
        self.migrate("upgrade", REVISION)
        self.assert_legacy_preserved(before)
