"""HTTPS QR forms keep CSRF checks without disclosing the token in Referer."""
import re
import unittest
from datetime import datetime
from urllib.parse import urlparse

from sqlalchemy import select

from app import db
from app.models import Attendance, QRToken
from app.services import to_utc
from tests import test_employee_records as records
from tests.clock import frozen_time


class QRReferrerTests(unittest.TestCase):
    ORIGIN = "https://workforce.example"
    tearDown = records.EmployeeRecordTests.tearDown

    def setUp(self):
        records.EmployeeRecordTests.setUp(self)
        self.app.config.update(QR_BASE_URL=self.ORIGIN, SESSION_COOKIE_SECURE=True)
        self.assertTrue(self.app.config["WTF_CSRF_ENABLED"])
        self.assertTrue(self.app.config["WTF_CSRF_SSL_STRICT"])

    def csrf(self, client=None, path="/login"):
        response = (client or self.client).get(path, base_url=self.ORIGIN, follow_redirects=True)
        return re.search(r'name="csrf-token" content="([^"]+)"', response.get_data(as_text=True)).group(1)

    def login(self, email):
        self.client.post("/logout", base_url=self.ORIGIN, data={"csrf_token": self.csrf()},
                         headers={"Referer": self.ORIGIN + "/"})
        response = self.client.post("/login", base_url=self.ORIGIN,
            data={"email": email, "password": records.PASSWORD, "csrf_token": self.csrf()},
            headers={"Referer": self.ORIGIN + "/"})
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True)[:300])

    def issue(self):
        response = self.client.post(f"/api/qr/{self.employee_id}", base_url=self.ORIGIN,
            json={}, headers={"X-CSRFToken": self.csrf(), "Referer": self.ORIGIN + "/"})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True)[:300])
        return response.json["token"]

    def refresh_form(self, token):
        response = self.client.get("/verify/" + token, base_url=self.ORIGIN)
        html = response.get_data(as_text=True)
        form = re.search(r'<form[^>]+action="([^"]+/refresh)"[^>]*>(.*?)</form>', html, re.S)
        self.assertIsNotNone(form, html[:300])
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', form.group(2)).group(1)
        return response, form.group(1), csrf

    def test_token_pages_send_only_origin_referrer_and_remain_nonindexable(self):
        token = self.issue()
        for path in ("/verify/" + token, "/api/phone/attendance/" + token):
            with self.subTest(path=path.split(token)[0]):
                response = self.client.get(path, base_url=self.ORIGIN)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["Referrer-Policy"], "strict-origin")
                self.assertEqual(response.headers["X-Robots-Tag"], "noindex, nofollow, noarchive")
                self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_owner_can_submit_refresh_form_with_origin_only_referrer(self):
        self.login(self.user.email)
        token = self.issue()
        page, action, csrf = self.refresh_form(token)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["Referrer-Policy"], "strict-origin")
        response = self.client.post(action, base_url=self.ORIGIN, data={"csrf_token": csrf},
                                    headers={"Referer": self.ORIGIN + "/"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response.location).netloc, "workforce.example")
        self.assertNotEqual(urlparse(response.location).path, "/verify/" + token)
        self.assertEqual(self.client.get(response.location).status_code, 200)
        self.assertEqual(db.session.query(QRToken).count(), 2)
        self.assertEqual(db.session.query(Attendance).count(), 0)

    def test_expired_owner_form_can_renew_with_origin_only_referrer(self):
        self.login(self.user.email)
        at = datetime(2026, 12, 3, 9)
        with frozen_time(at):
            token = self.issue()
            qr = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id))
            qr.expires_at = to_utc(at)
            db.session.commit()
            page, action, csrf = self.refresh_form(token)
            self.assertEqual(page.status_code, 410)
            self.assertEqual(page.headers["Referrer-Policy"], "strict-origin")
            response = self.client.post(action, base_url=self.ORIGIN, data={"csrf_token": csrf},
                                       headers={"Referer": self.ORIGIN + "/"})
            self.assertEqual(response.status_code, 302)
            self.assertNotEqual(urlparse(response.location).path, "/verify/" + token)
            self.assertEqual(self.client.get(response.location).status_code, 200)
        self.assertEqual(db.session.query(Attendance).count(), 0)

    def test_refresh_still_rejects_missing_or_cross_origin_referrer_and_bad_csrf(self):
        self.login(self.user.email)
        _, action, csrf = self.refresh_form(self.issue())
        cases = (
            ({"csrf_token": csrf}, {}, "referrer header is missing"),
            ({"csrf_token": csrf}, {"Referer": "https://attacker.example/"}, "referrer does not match"),
            ({}, {"Referer": self.ORIGIN + "/"}, "CSRF token is missing"),
            ({"csrf_token": "invalid-token"}, {"Referer": self.ORIGIN + "/"}, "CSRF token is invalid"),
        )
        for data, headers, message in cases:
            with self.subTest(message=message):
                response = self.client.post(action, base_url=self.ORIGIN, data=data, headers=headers)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.get_data(as_text=True))
                self.assertEqual(db.session.query(QRToken).count(), 1)
                self.assertEqual(db.session.query(Attendance).count(), 0)

    def test_origin_only_referrer_does_not_grant_other_employee_ownership(self):
        self.login(self.user.email)
        response = self.client.post(f"/attendance/qr/{self.noel.id}/refresh", base_url=self.ORIGIN,
            data={"csrf_token": self.csrf()}, headers={"Referer": self.ORIGIN + "/"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(db.session.query(QRToken).count(), 0)

    def test_public_phone_actions_accept_origin_only_referrer_and_keep_strict_csrf(self):
        phone = self.app.test_client()
        with frozen_time(datetime(2026, 12, 3, 9)):
            token = self.issue()
            csrf = self.csrf(phone, "/verify/" + token)
            endpoint = "/api/phone/attendance/" + token
            rejected = phone.post(endpoint, base_url=self.ORIGIN, json={"action": "Time In"},
                                  headers={"X-CSRFToken": csrf})
            self.assertEqual(rejected.status_code, 400)
            self.assertEqual(db.session.query(Attendance).count(), 0)
            response = phone.post(endpoint, base_url=self.ORIGIN, json={"action": "Time In"},
                headers={"X-CSRFToken": csrf, "Referer": self.ORIGIN + "/"})
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json["outcome"], "Time In")
            self.assertEqual(response.json["presence_status"], "Present")
            self.assertEqual(response.json["punctuality_status"], "Late")
        with frozen_time(datetime(2026, 12, 3, 17)):
            token = self.issue()
            csrf = self.csrf(phone, "/verify/" + token)
            response = phone.post("/api/phone/attendance/" + token, base_url=self.ORIGIN,
                json={"action": "Time Out"}, headers={"X-CSRFToken": csrf, "Referer": self.ORIGIN + "/"})
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json["outcome"], "Time Out")
        row = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
        self.assertEqual(row.time_in, to_utc(datetime(2026, 12, 3, 9)))
        self.assertEqual(row.time_out, to_utc(datetime(2026, 12, 3, 17)))


if __name__ == "__main__":
    unittest.main()
