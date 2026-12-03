"""Exercise the additive photo migration against an isolated old schema."""
import unittest
import uuid
from pathlib import Path

import sqlalchemy as sa

from app import create_app, db


class ProfileMigrationTests(unittest.TestCase):
    def test_upgrade_preserves_existing_accounts_and_employee_photos(self):
        path = Path(__file__).resolve().parents[1] / "instance" / f"migration-test-{uuid.uuid4().hex}.db"
        app = create_app({"TESTING": True, "SECRET_KEY": "isolated-migration-key-at-least-32-characters",
                          "SQLALCHEMY_DATABASE_URI": "sqlite:///" + path.as_posix()})
        runner = app.test_cli_runner()
        try:
            initial = runner.invoke(args=["db", "upgrade", "a000ca69048f"])
            self.assertEqual(initial.exit_code, 0, initial.output)
            with app.app_context():
                metadata = sa.MetaData()
                users = sa.Table("user", metadata, autoload_with=db.engine)
                employees = sa.Table("employee", metadata, autoload_with=db.engine)
                with db.engine.begin() as connection:
                    connection.execute(users.insert().values(id=1, email="migration@example.com", name="Migration User",
                        password_hash="existing-hash-must-be-preserved", role="employee", active=True, failed_logins=0))
                    from datetime import date
                    connection.execute(employees.insert().values(number="MIG-1", name="Migration User", email="migration@example.com",
                        department="Testing", position="Staff", employment_type="Full-time", status="Active", hired_on=date(2026, 11, 27),
                        salary=30000, leave_allowance=15, photo="existing-photo", public_id="migration-public-id", user_id=1))
            upgrade = runner.invoke(args=["db", "upgrade"])
            self.assertEqual(upgrade.exit_code, 0, upgrade.output)
            with app.app_context():
                with db.engine.connect() as connection:
                    row = connection.execute(sa.text("SELECT photo, password_hash FROM user WHERE id = 1")).one()
                    self.assertEqual(row.photo, "existing-photo")
                    self.assertEqual(row.password_hash, "existing-hash-must-be-preserved")
                    self.assertEqual(connection.scalar(sa.text("SELECT count(*) FROM employee")), 1)
                    self.assertIsNone(connection.scalar(sa.text("SELECT contact_number FROM employee")))
                db.session.remove()
                db.engine.dispose()
        finally:
            with app.app_context():
                db.session.remove()
                db.engine.dispose()
            path.unlink(missing_ok=True)
