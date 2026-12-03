"""Upgrade old attendance data without replacing identities or saved payslips."""
import unittest
import uuid
from datetime import date, datetime, time
from pathlib import Path

import sqlalchemy as sa

from app import create_app, db


class LateMigrationTests(unittest.TestCase):
    def test_backfill_preserves_relationships_timestamps_and_finalized_payroll(self):
        path = Path(__file__).resolve().parents[1]/"instance"/f"late-migration-{uuid.uuid4().hex}.db"
        app = create_app({"TESTING":True,"SECRET_KEY":"late-migration-key-at-least-32-characters",
                          "SQLALCHEMY_DATABASE_URI":"sqlite:///"+path.as_posix()})
        runner = app.test_cli_runner()
        frozen = {"net":12345.67,"attendance_summary":{"late":15},"preserved":"saved payroll basis"}
        try:
            previous = runner.invoke(args=["db","upgrade","c83e725d9612"])
            self.assertEqual(previous.exit_code,0,previous.output)
            with app.app_context():
                metadata=sa.MetaData(); metadata.reflect(bind=db.engine)
                # MariaDB reflects JSON as LONGTEXT; retain JSON binding semantics in this test.
                metadata.tables["payroll"].c.figures.type=sa.JSON()
                with db.engine.begin() as connection:
                    connection.execute(metadata.tables["user"].insert(),dict(id=1,email="old@example.com",name="Old Employee",
                        password_hash="preserve-hash",role="employee",active=True,failed_logins=0))
                    connection.execute(metadata.tables["shift"].insert(),dict(id=1,name="Morning",start=time(8),end=time(17),
                        break_minutes=60,grace_minutes=15,weekdays="0,1,2,3,4"))
                    connection.execute(metadata.tables["employee"].insert(),dict(id=1,number="MIG-LATE",name="Old Employee",
                        email="old@example.com",department="Operations",position="Staff",employment_type="Full-time",status="Active",
                        hired_on=date(2026,1,1),salary=30000,leave_allowance=15,public_id="preserve-public-id",user_id=1,shift_id=1))
                    for number,clock,status,source in [(1,time(0,15),"Present","QR Scan"),
                                                       (2,time(0,15,1),"Present","QR Scan"),
                                                       (3,time(0,45),"Official Business","HR Adjusted")]:
                        connection.execute(metadata.tables["attendance"].insert(),dict(id=number,employee_id=1,shift_id=1,
                            shift_date=date(2026,12,number),time_in=datetime.combine(date(2026,12,number),clock),
                            status=status,source=source,late_minutes=15 if number<3 else 45,
                            undertime_minutes=0,overtime_minutes=0,worked_minutes=0))
                    connection.execute(metadata.tables["payroll"].insert(),dict(id=1,employee_id=1,starts_on=date(2026,12,1),
                        ends_on=date(2026,12,3),frequency="monthly",status="Finalized",figures=frozen,created_at=datetime(2026,12,4),created_by=1))
            result=runner.invoke(args=["db","upgrade"])
            self.assertEqual(result.exit_code,0,result.output)
            with app.app_context(),db.engine.connect() as connection:
                rows=connection.execute(sa.text("SELECT id, employee_id, shift_id, time_in, presence_status, punctuality_status, late_seconds, late_minutes, status FROM attendance ORDER BY id")).mappings().all()
                self.assertEqual([(r["employee_id"],r["shift_id"]) for r in rows],[(1,1)]*3)
                self.assertEqual([r["presence_status"] for r in rows],["Present"]*3)
                self.assertEqual([r["punctuality_status"] for r in rows],["On time","Late","Late"])
                self.assertEqual([r["late_seconds"] for r in rows],[0,901,2700])
                self.assertAlmostEqual(float(rows[1]["late_minutes"]),15.0167,places=4)
                self.assertEqual(rows[2]["status"],"Official Business")
                payroll=sa.Table("payroll",sa.MetaData(),autoload_with=connection)
                payroll.c.figures.type=sa.JSON()
                self.assertEqual(connection.scalar(sa.select(payroll.c.figures)),frozen)
                self.assertEqual(connection.scalar(sa.text("SELECT password_hash FROM user WHERE id=1")),"preserve-hash")
                self.assertEqual(connection.scalar(sa.text("SELECT public_id FROM employee WHERE id=1")),"preserve-public-id")
                baseline=connection.execute(sa.text("SELECT employee_id, shift_id FROM default_shift_history")).one()
                self.assertEqual(tuple(baseline),(1,1))
            # Downgrade is tested only on this isolated database, then upgrade again.
            down=runner.invoke(args=["db","downgrade","c83e725d9612"])
            self.assertEqual(down.exit_code,0,down.output)
            up=runner.invoke(args=["db","upgrade"])
            self.assertEqual(up.exit_code,0,up.output)
        finally:
            with app.app_context():
                db.session.remove(); db.engine.dispose()
            path.unlink(missing_ok=True)
