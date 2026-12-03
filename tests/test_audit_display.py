"""Audit UI regressions: readable export/changes, privacy, original records intact."""
import copy
import unittest
from types import SimpleNamespace

from sqlalchemy import select

from app import db
from app.audit_display import audit_changes
from app.models import AuditLog
from tests import test_workforce as baseline


class AuditFormattingTests(unittest.TestCase):
    def test_nested_updates_show_only_changed_values_with_local_time_and_amounts(self):
        log = SimpleNamespace(before={"name": "Keep name", "salary": 30000,
            "attendance": {"time_in": "2026-12-04T00:00:00", "late_seconds": 0}},
            after={"name": "Keep name", "salary": 31000,
            "attendance": {"time_in": "2026-12-04T00:20:30", "late_seconds": 1230}})
        result = audit_changes(log)
        self.assertTrue(result["comparison"])
        self.assertEqual(len(result["rows"]), 3)
        self.assertEqual(result["rows"][0]["after"], "PHP 31,000.00")
        self.assertIn("08:20:30 AM PHT", result["rows"][1]["after"])
        self.assertEqual(result["rows"][2]["after"], "20 min 30 sec")
        self.assertNotIn("Keep name", str(result))

    def test_empty_logs_and_large_snapshots_have_bounded_details(self):
        self.assertEqual(audit_changes(SimpleNamespace(before=None, after=None))["rows"], [])
        result = audit_changes(SimpleNamespace(before=None, after={"days": list(range(150))}))
        self.assertTrue(result["limited"])
        self.assertEqual(len(result["rows"]), 100)

    def test_nested_values_and_removed_fields_never_render_python_or_json_structures(self):
        result = audit_changes(SimpleNamespace(before={"policy": None, "contact_number": "09123456789"},
            after={"policy": {"deduct_lateness": False, "role": "hr_admin"}, "contact_number": None}))
        rows = {row["label"]: row for row in result["rows"]}
        self.assertEqual(rows["Policy / Deduct lateness"]["after"], "No")
        self.assertEqual(rows["Policy / Role"]["after"], "HR Admin")
        self.assertEqual(rows["Contact number"]["after"], "Not set")


class AuditDisplayTests(unittest.TestCase):
    setUp = baseline.WorkForceTests.setUp
    tearDown = baseline.WorkForceTests.tearDown
    csrf = baseline.WorkForceTests.csrf
    login = baseline.WorkForceTests.login
    post = baseline.WorkForceTests.post
    as_role = baseline.WorkForceTests.as_role

    def test_export_details_render_readably_on_page_and_live_view_without_mutating_log(self):
        original = {"start": "2026-12-01", "end": "2026-12-04", "format": "pdf"}
        log = AuditLog(action="DTR exported", entity="AUDIT-EXPORT-REGRESSION", after=copy.deepcopy(original))
        db.session.add(log)
        db.session.commit()
        log_id = log.id
        for html in (self.client.get("/audit?q=AUDIT-EXPORT-REGRESSION").get_data(as_text=True),
                     self.client.get("/api/live-view?page=audit&q=AUDIT-EXPORT-REGRESSION").json["html"]):
            for expected in ("Start date", "01 Dec 2026", "End date", "04 Dec 2026", "File format", "PDF", f'audit-changes-{log_id}'):
                self.assertIn(expected, html)
            for unexpected in ("<pre>", "null", '&quot;format&quot;', '<strong>Before</strong>'):
                self.assertNotIn(unexpected, html)
        self.assertEqual(db.session.get(AuditLog, log_id).after, original)
        self.assertIsNone(db.session.get(AuditLog, log_id).before)

    def test_changes_are_escaped_and_legacy_photos_and_security_values_are_hidden(self):
        after = {"name": '<script>alert("bad")</script>', "photo": "data:image/jpeg;base64,PRIVATEIMAGE",
                 "password_hash": "PRIVATEHASH", "active": True}
        log = AuditLog(action="Employee updated", entity="AUDIT-PRIVACY-REGRESSION",
                       before={"name": "Old name", "photo": None, "active": False}, after=after)
        db.session.add(log)
        db.session.commit()
        html = self.client.get("/audit?q=AUDIT-PRIVACY-REGRESSION").get_data(as_text=True)
        for expected in ("Before", "After", "Old name", "&lt;script&gt;", "Not set", "Available", "Yes", "No", "Hidden for security"):
            self.assertIn(expected, html)
        for unexpected in ('<script>alert(', "PRIVATEIMAGE", "PRIVATEHASH", "data:image/jpeg;base64,PRIVATEIMAGE", "<pre>"):
            self.assertNotIn(unexpected, html)
        self.assertEqual(db.session.get(AuditLog, log.id).after, after)

    def test_audit_page_and_live_details_keep_super_admin_permissions(self):
        for email in ("hr@workforce.com", "employee@workforce.com"):
            self.as_role(email)
            self.assertEqual(self.client.get("/audit").status_code, 403)
            self.assertEqual(self.client.get("/api/live-view?page=audit").status_code, 403)
