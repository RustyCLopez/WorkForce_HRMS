"""Preserve audit identities during the additive length migration."""
import unittest
import uuid
from pathlib import Path

import sqlalchemy as sa

from app import create_app, db


class AuditMigrationTests(unittest.TestCase):
    def test_upgrade_preserves_history_and_prevents_lossy_downgrade(self):
        path = Path(__file__).resolve().parents[1] / "instance" / f"audit-migration-{uuid.uuid4().hex}.db"
        app = create_app({"TESTING": True, "SECRET_KEY": "isolated-audit-migration-key-at-least-32-characters",
                          "SQLALCHEMY_DATABASE_URI": "sqlite:///" + path.as_posix()})
        runner = app.test_cli_runner()
        try:
            original = runner.invoke(args=["db", "upgrade", "f16ba58c9450"])
            self.assertEqual(original.exit_code, 0, original.output)
            with app.app_context(), db.engine.begin() as connection:
                connection.execute(sa.text("INSERT INTO audit_log (action,entity,created_at) VALUES (:action,:entity,:created)"),
                    {"action":"Signed in", "entity":"User old@example.com", "created":"2026-12-03 12:00:00"})
            upgraded = runner.invoke(args=["db", "upgrade"])
            self.assertEqual(upgraded.exit_code, 0, upgraded.output)
            with app.app_context():
                self.assertEqual(next(c for c in sa.inspect(db.engine).get_columns("audit_log") if c["name"]=="entity")["type"].length, 255)
                with db.engine.begin() as connection:
                    self.assertEqual(connection.scalar(sa.text("SELECT entity FROM audit_log")), "User old@example.com")
                    connection.execute(sa.text("INSERT INTO audit_log (action,entity,created_at) VALUES (:action,:entity,:created)"),
                        {"action":"Signed in", "entity":"User " + "a"*140, "created":"2026-12-03 12:01:00"})
            refused = runner.invoke(args=["db", "downgrade", "f16ba58c9450"])
            self.assertNotEqual(refused.exit_code, 0)
            self.assertIn("longer than 80", refused.output)
            with app.app_context(), db.engine.connect() as connection:
                self.assertEqual(connection.scalar(sa.text("SELECT count(*) FROM audit_log")), 2)
                self.assertEqual(connection.scalar(sa.text("SELECT version_num FROM alembic_version")), "a27cb69da561")
        finally:
            with app.app_context():
                db.session.remove()
                db.engine.dispose()
            path.unlink(missing_ok=True)
