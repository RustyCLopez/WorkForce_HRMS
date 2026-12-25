"""Authorized scanner receipts reuse saved attendance and current employee identity."""
import base64
import unittest
from xml.etree import ElementTree
from datetime import datetime, timedelta
from html.parser import HTMLParser

from sqlalchemy import select

from app import db
from app.models import Attendance, QRToken
from app.services import to_utc
from tests.clock import frozen_time
from tests import test_employee_records as records


class ScannerMarkup(HTMLParser):
    """Track actual element ancestry so live replacement cannot destroy a camera."""
    void_tags = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self, html):
        super().__init__()
        self.nodes = []
        self.stack = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.nodes.append((tag, attrs, tuple(element_id for _, element_id in self.stack if element_id)))
        if tag not in self.void_tags:
            self.stack.append((tag, attrs.get("id")))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.void_tags:
            self.handle_endtag(tag)


class CameraReceiptTests(unittest.TestCase):
    setUp = records.EmployeeRecordTests.setUp
    tearDown = records.EmployeeRecordTests.tearDown
    csrf = records.EmployeeRecordTests.csrf
    login = records.EmployeeRecordTests.login
    upload = records.EmployeeRecordTests.upload

    def post(self, endpoint, data=None):
        return self.client.post(endpoint, json=data or {}, headers={"X-CSRFToken": self.csrf()})

    def issue(self):
        response = self.post(f"/api/qr/{self.employee_id}")
        self.assertEqual(response.status_code, 200, response.json)
        return response.json["token"]

    def test_attendance_qr_has_an_opaque_white_background(self):
        self.login("hr@example.com")
        response = self.post(f"/api/qr/{self.employee_id}")
        self.assertEqual(response.status_code, 200, response.json)
        svg = ElementTree.fromstring(base64.b64decode(response.json["image"].split(",", 1)[1]))
        background = svg.find("{http://www.w3.org/2000/svg}rect")
        self.assertIsNotNone(background)
        self.assertEqual(background.attrib["fill"], "white")
        self.assertEqual(background.attrib["width"], "100%")
        self.assertEqual(background.attrib["height"], "100%")

    def test_hr_receipt_uses_current_photo_identity_and_saved_server_timestamp(self):
        self.login("hr@example.com")
        self.assertEqual(self.upload().status_code, 200)
        self.employee.name = "Updated Employee Name"
        self.employee.department = "Updated Department"
        db.session.commit()
        expected_photo = self.employee.photo_url
        instant = datetime(2026, 12, 3, 9, 20, 30)
        with frozen_time(instant):
            token = self.issue()
            response = self.post("/api/scan", {"token": token, "time_in": "2026-12-03T08:00:00",
                "name": "Client supplied name", "photo_url": "https://example.com/photo.jpg"})
        self.assertEqual(response.status_code, 200, response.json)
        result = response.json
        self.assertEqual(result["presence_status"], "Present")
        self.assertEqual(result["punctuality_status"], "Late")
        self.assertEqual(result["late_seconds"], 4830)
        receipt = result["receipt"]
        self.assertEqual(receipt["employee"], {"name": "Updated Employee Name", "number": "EXISTING-RUSTY",
            "department": "Updated Department", "position": "Staff", "photo_url": expected_photo})
        self.assertTrue(receipt["employee"]["photo_url"].startswith("/media/employee/"))
        self.assertEqual(self.client.get(expected_photo).status_code, 200)
        saved = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
        self.assertEqual(saved.time_in, to_utc(instant))
        self.assertEqual(receipt["recorded_at"], saved.time_in.isoformat() + "Z")
        self.assertEqual(receipt["recorded_at_label"], "03 Dec 2026 · 09:20:30 AM PHT")
        self.assertEqual(receipt["shift_date"], "2026-12-03")
        self.assertEqual(receipt["shift_name"], "Morning")
        self.assertEqual(receipt["late_label"], saved.late_label)
        self.assertEqual(set(receipt), {"employee", "recorded_at", "recorded_at_label", "shift_date", "shift_name", "late_label"})

    def test_webcam_replay_and_cooldown_do_not_turn_time_in_into_time_out(self):
        instant = datetime(2026, 12, 3, 8, 5)
        with frozen_time(instant):
            token = self.issue()
            first = self.post("/api/scan", {"token": token})
            self.assertEqual(first.json["outcome"], "Time In")
            self.assertIsNone(first.json["receipt"]["employee"]["photo_url"])
            replay = self.post("/api/scan", {"token": token})
            self.assertEqual(replay.status_code, 422)
            self.assertEqual(replay.json["outcome"], "Duplicate")
            self.assertNotIn("receipt", replay.json)
            fresh = self.issue()
            cooldown = self.post("/api/scan", {"token": fresh})
            self.assertEqual(cooldown.json["outcome"], "Cooldown")
            self.assertNotIn("receipt", cooldown.json)
        saved = db.session.scalar(select(Attendance).where(Attendance.employee_id == self.employee_id))
        self.assertIsNone(saved.time_out)
        with frozen_time(instant + timedelta(seconds=61)):
            second = self.post("/api/scan", {"token": fresh})
        self.assertEqual(second.json["outcome"], "Time Out")
        db.session.refresh(saved)
        self.assertEqual(second.json["receipt"]["recorded_at"], saved.time_out.isoformat() + "Z")
        self.assertEqual(db.session.query(Attendance).filter_by(employee_id=self.employee_id).count(), 1)
        consumed = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id,
            QRToken.revoked.is_(False)))
        self.assertIsNotNone(consumed.consumed_at)

    def test_only_hr_roles_can_record_or_receive_kiosk_receipt(self):
        with frozen_time(datetime(2026, 12, 3, 8, 5)):
            token = self.issue()
            visitor = self.app.test_client()
            denied = visitor.post("/api/scan", json={"token": token}, headers={"X-CSRFToken": self.csrf(visitor)})
            self.assertEqual(denied.status_code, 401)
            self.assertNotIn("receipt", denied.json)
            self.login("rusty@example.com")
            denied = self.post("/api/scan", {"token": token})
            self.assertEqual(denied.status_code, 403)
            self.assertNotIn("receipt", denied.json)
        self.assertEqual(db.session.query(Attendance).filter_by(employee_id=self.employee_id).count(), 0)

    def test_public_phone_workflow_does_not_receive_hr_kiosk_receipt(self):
        with frozen_time(datetime(2026, 12, 3, 8, 5)):
            token = self.issue()
            visitor = self.app.test_client()
            self.assertEqual(visitor.get("/verify/" + token).status_code, 200)
            response = visitor.post("/api/phone/attendance/" + token,
                json={"action": "Time In", "include_receipt": True}, headers={"X-CSRFToken": self.csrf(visitor)})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["outcome"], "Time In")
        self.assertNotIn("receipt", response.json)
        self.assertNotIn("employee", response.json)
        self.assertIn("identity_html", response.json)
        self.assertNotIn("rusty@example.com", response.json["identity_html"])
        self.assertNotIn("09123456789", response.json["identity_html"])

    def test_camera_kiosk_markup_and_local_assets_are_scoped_to_hr_roles(self):
        scanner_ids = {"scanner-dialog", "scanner-title", "camera-stage", "camera-video", "camera-placeholder",
            "camera-device", "camera-start", "camera-stop", "camera-mirror", "camera-status", "scan-form", "scan-token", "scan-result", "scan-receipt"}
        assets = {"/static/camera-scanner.css", "/static/vendor/jsQR-1.4.0.js", "/static/camera-scanner.js"}
        for email, is_hr in [("admin@example.com", True), ("hr@example.com", True), ("rusty@example.com", False)]:
            with self.subTest(email=email):
                self.login(email)
                response = self.client.get("/attendance")
                self.assertEqual(response.status_code, 200)
                markup = ScannerMarkup(response.get_data(as_text=True))
                self.assertIn("media-src 'self' blob:", response.headers["Content-Security-Policy"])
                for element_id in scanner_ids:
                    matches = [node for node in markup.nodes if node[1].get("id") == element_id]
                    self.assertEqual(len(matches), 1 if is_hr else 0, element_id)
                    if is_hr:
                        self.assertNotIn("live-content", matches[0][2])
                        if element_id != "scanner-dialog":
                            self.assertIn("scanner-dialog", matches[0][2])
                loaded_assets = [attrs.get("src", attrs.get("href", "")).split("?", 1)[0]
                    for tag, attrs, _ in markup.nodes if tag in {"script", "link"}]
                for asset in assets:
                    self.assertEqual(loaded_assets.count(asset), 1 if is_hr else 0)
                if is_hr:
                    video = next(attrs for tag, attrs, _ in markup.nodes if attrs.get("id") == "camera-video")
                    for attribute in ["autoplay", "muted", "playsinline"]:
                        self.assertIn(attribute, video)
                    self.assertLess(loaded_assets.index("/static/vendor/jsQR-1.4.0.js"),
                        loaded_assets.index("/static/camera-scanner.js"))

