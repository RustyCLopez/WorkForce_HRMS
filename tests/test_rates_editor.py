import re
import unittest
from copy import deepcopy
from datetime import timedelta

from sqlalchemy import select

from app import db
from app.models import PayrollRateVersion
from app.services import DEFAULT_RATES, local_date
from app.workflow_services import DEFAULT_POLICY
from tests import test_workforce as baseline


class RatesEditorTests(unittest.TestCase):
    setUp = baseline.WorkForceTests.setUp
    tearDown = baseline.WorkForceTests.tearDown
    csrf = baseline.WorkForceTests.csrf
    login = baseline.WorkForceTests.login
    post = baseline.WorkForceTests.post
    as_role = baseline.WorkForceTests.as_role

    def test_settings_render_percentages_and_readable_saved_history(self):
        rates = deepcopy(DEFAULT_RATES)
        rates["version"] = "Saved employee share configuration"
        # Older JSON settings accepted numeric strings; their display stays usable.
        rates["philhealth_rate"] = "0.02675"
        rates["sss_min"] = "5000"
        rates["monthly_tax"][1][2] = "0.15"
        db.session.add(PayrollRateVersion(effective_from=local_date(), rates=rates,
            policy=DEFAULT_POLICY, reason="Verified configuration for display testing."))
        db.session.commit()
        html = self.client.get("/settings").get_data(as_text=True)
        self.assertIn("data-rates-editor", html)
        self.assertNotIn('id="rates-json"', html)
        input_html = re.search(r'<input[^>]*id="rate-philhealth_rate"[^>]*>', html).group(0)
        self.assertIn('value="2.675"', input_html)
        self.assertEqual(html.count('data-tax-row="monthly_tax"'), 6)
        self.assertEqual(html.count('data-tax-row="semi_monthly_tax"'), 6)
        self.assertIn("2.675%", html)
        self.assertIn("₱10,000.00 floor", html)
        self.assertNotIn("&#34;semi_monthly_tax&#34;", html)
        self.assertNotIn('"monthly_tax":', html)

    def test_rate_editor_payload_preserves_fractional_shares_and_effective_date(self):
        rates = deepcopy(DEFAULT_RATES)
        rates["version"] = "Reviewed employee share configuration"
        rates["philhealth_rate"] = 0.02675
        effective = local_date() + timedelta(days=1)
        payload = dict(rates=rates, effective_from=str(effective), policy=deepcopy(DEFAULT_POLICY),
            reason="Verified official schedules for the applicable payroll period.")
        response = self.post("/api/settings/rates", payload)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        saved = db.session.scalar(select(PayrollRateVersion).where(PayrollRateVersion.effective_from == effective))
        self.assertEqual(saved.rates["philhealth_rate"], 0.02675)
        self.assertFalse(saved.policy["deduct_lateness"])
        self.assertEqual(self.post("/api/settings/rates", payload).status_code, 409)
        self.as_role("hr@workforce.com")
        self.assertEqual(self.client.get("/settings").status_code, 403)
        self.assertEqual(self.post("/api/settings/rates", payload).status_code, 403)
