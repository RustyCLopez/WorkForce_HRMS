"""Fresh-clone setup, actual logins, atomic failure and existing-account safety."""
import re
import unittest
from datetime import date, time
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from app import create_app, db
from app.models import AuditLog, DefaultShiftHistory, Employee, Setting, Shift, User
from app.sample_data import SAMPLE_NAMES
from tests.clock import frozen_time
from tests.test_workforce import IsolatedRequestClient

PASSWORD = "FreshCloneTest!2026"


class LocalSetupTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(frozen_time())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "fresh-clone-setup-test-secret-32-chars",
            "SQLALCHEMY_DATABASE_URI": "sqlite://", "QR_BASE_URL": "http://192.168.1.20:5000"})
        self.context = self.app.app_context()
        self.context.push()
        self.app.test_client_class = IsolatedRequestClient
        db.create_all()
        self.runner = self.app.test_cli_runner()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        self.context.pop()

    def setup_accounts(self, password=PASSWORD):
        return self.runner.invoke(args=["setup-local"], input=password + "\n" + password + "\n")

    def count(self, model):
        return db.session.scalar(select(func.count()).select_from(model))

    def test_empty_clone_creates_linked_accounts_and_all_three_credentials_log_in(self):
        result = self.setup_accounts()
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn(PASSWORD, result.output)
        self.assertEqual([self.count(m) for m in (User, Employee, Shift, DefaultShiftHistory)], [3, 5, 3, 5])
        self.assertEqual(set(db.session.scalars(select(Employee.name))), set(SAMPLE_NAMES))
        accounts = db.session.scalars(select(User)).all()
        self.assertEqual({u.role for u in accounts}, {"super_admin", "hr_admin", "employee"})
        self.assertEqual(len({u.password_hash for u in accounts}), 3)
        for user in accounts:
            self.assertNotEqual(user.password_hash, PASSWORD)
            self.assertTrue(check_password_hash(user.password_hash, PASSWORD))
            client = self.app.test_client()
            page = client.get("/login").get_data(as_text=True)
            token = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)
            response = client.post("/login", data={"email": user.email, "password": PASSWORD, "csrf_token": token}, follow_redirects=True)
            self.assertEqual(response.status_code, 200)
            with client.session_transaction() as session:
                self.assertEqual(session["_user_id"], str(user.id))
            self.assertEqual(client.get("/api/live-view?page=profile").status_code, 200)
        employee = db.session.scalar(select(User).where(User.role == "employee"))
        self.assertEqual(employee.employee.name, SAMPLE_NAMES[0])
        self.assertEqual(employee.employee.email, employee.email)

    def test_rerunning_skips_password_prompt_and_preserves_existing_accounts_and_profiles(self):
        self.assertEqual(self.setup_accounts().exit_code, 0)
        admin = db.session.scalar(select(User).where(User.role == "super_admin"))
        admin.name, admin.active = "Changed Administrator", False
        employee = db.session.scalar(select(Employee).where(Employee.name == SAMPLE_NAMES[0]))
        employee.position = "Changed Position"
        db.session.commit()
        hashes = {u.id: u.password_hash for u in db.session.scalars(select(User))}
        result = self.runner.invoke(args=["setup-local"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn("Initial password:", result.output)
        self.assertIn("kept unchanged", result.output)
        self.assertEqual({u.id: u.password_hash for u in db.session.scalars(select(User))}, hashes)
        self.assertEqual(admin.name, "Changed Administrator")
        self.assertFalse(admin.active)
        self.assertEqual(employee.position, "Changed Position")
        self.assertEqual([self.count(m) for m in (User, Employee, Shift)], [3, 5, 3])

    def test_existing_employee_database_is_preserved_and_directed_to_create_admin(self):
        db.session.add(Employee(number="KEEP-1", name="Existing Person", email="existing@example.com",
            department="Operations", position="Staff", hired_on=date(2026, 1, 1), salary=16000))
        db.session.commit()
        result = self.setup_accounts()
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("create-admin", result.output)
        self.assertNotIn("Initial password:", result.output)
        self.assertEqual([self.count(m) for m in (User, Employee, Shift)], [0, 1, 0])
        self.assertEqual(db.session.scalar(select(Employee.name)), "Existing Person")

    def test_existing_administrator_without_employee_records_is_never_reset(self):
        account = User(name="Keep Admin", email="keep@example.com", role="super_admin",
                       password_hash=generate_password_hash("KeepOriginalPassword!"))
        db.session.add(account)
        db.session.commit()
        original = account.password_hash
        result = self.runner.invoke(args=["setup-local"])
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.count(User), 1)
        self.assertEqual(self.count(Employee), 0)
        self.assertEqual(account.password_hash, original)

    def test_existing_shift_configuration_is_used_without_rewriting_it(self):
        morning = Shift(name="Morning", start=time(9), end=time(18), break_minutes=45, grace_minutes=25, weekdays="0,1,2,3")
        db.session.add(morning)
        db.session.commit()
        original_id = morning.id
        self.assertEqual(self.setup_accounts().exit_code, 0)
        self.assertEqual((morning.id, morning.start, morning.end, morning.break_minutes, morning.grace_minutes, morning.weekdays),
                         (original_id, time(9), time(18), 45, 25, "0,1,2,3"))
        self.assertEqual(self.count(Shift), 3)
        self.assertEqual(set(db.session.scalars(select(Employee.shift_id))), {original_id})

    def test_invalid_or_cancelled_password_setup_leaves_the_database_empty(self):
        for password in ("too-short", "x" * 201):
            result = self.setup_accounts(password)
            self.assertNotEqual(result.exit_code, 0)
            self.assertNotIn(password, result.output)
            self.assertEqual([self.count(m) for m in (User, Employee, Shift, Setting)], [0, 0, 0, 0])
        result = self.runner.invoke(args=["setup-local"], input=PASSWORD + "\n")
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(self.count(User), 0)

    def test_failure_after_employee_seed_rolls_back_the_entire_setup(self):
        failure = IntegrityError("simulated account insert failure", {}, Exception("test failure"))
        with patch("app.local_setup.generate_password_hash", side_effect=failure):
            result = self.setup_accounts()
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual([self.count(m) for m in (User, Employee, Shift, Setting, AuditLog, DefaultShiftHistory)], [0] * 6)
        self.assertEqual(self.setup_accounts().exit_code, 0)

    def test_readiness_check_explains_missing_accounts_and_passes_after_setup(self):
        result = self.runner.invoke(args=["check-db", "--require-account"])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("no login accounts", result.output)
        self.assertIn("setup-local", result.output)
        self.assertEqual(self.setup_accounts().exit_code, 0)
        self.assertEqual(self.runner.invoke(args=["check-db", "--require-account"]).exit_code, 0)
