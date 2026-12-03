"""Identity, media storage, seed safety and cross-module integration checks."""
import base64
import gzip
import io
import json
import re
import unittest
from types import SimpleNamespace
from datetime import date, datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from sqlalchemy import func, select
from werkzeug.security import generate_password_hash

from app import create_app, db
from app.backup import create_backup, restore_backup
from app.media import FileStorage, MediaError, S3Storage, photo_key, save_bytes, storage
from app.models import Attendance, Employee, Payroll, QRToken, ScanLog, Shift, User
from app.sample_data import SAMPLE_NAMES, seed_employees
from app.services import compute_payroll, local_date, to_utc
from tests.clock import frozen_time
from tests.test_workforce import IsolatedRequestClient

PASSWORD = "EmployeeRecordTest!2026"


def image_bytes(format="PNG", color="orange"):
    output = io.BytesIO()
    Image.new("RGB", (100, 80), color).save(output, format=format)
    return output.getvalue()


class EmployeeRecordTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(frozen_time())
        self.directory = self.enterContext(TemporaryDirectory(prefix="workforce-media-test-"))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "employee-record-test-secret-32-chars",
            "SQLALCHEMY_DATABASE_URI": "sqlite://", "MEDIA_ROOT": self.directory,
            "QR_BASE_URL": "http://192.168.1.20:5000"})
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()
        password_hash = generate_password_hash(PASSWORD)
        self.admin = User(name="Admin", email="admin@example.com", password_hash=password_hash, role="super_admin")
        self.hr = User(name="HR", email="hr@example.com", password_hash=password_hash, role="hr_admin")
        self.user = User(name="Rusty Lopez", email="rusty@example.com", password_hash=password_hash, role="employee")
        self.shift = Shift(name="Morning", start=time(8), end=time(17), break_minutes=60,
                           grace_minutes=15, weekdays="0,1,2,3,4,5,6")
        self.employee = Employee(number="EXISTING-RUSTY", name="Rusty Lopez", email=self.user.email,
            department="Operations", position="Staff", status="Active", hired_on=date(2026, 1, 1),
            salary=30000, shift=self.shift, user=self.user, contact_number="09123456789")
        self.noel = Employee(number="KEEP-NOEL", name="Noel", email="noel@example.com", department="Testing",
            position="Tester", status="Active", hired_on=date(2026, 1, 1), salary=16000, shift=self.shift)
        db.session.add_all([self.admin, self.hr, self.employee, self.noel])
        db.session.commit()
        self.employee_id, self.user_id = self.employee.id, self.user.id
        self.app.test_client_class = IsolatedRequestClient
        self.client = self.app.test_client()
        self.login(self.admin.email)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        self.context.pop()

    def csrf(self, client=None):
        html = (client or self.client).get("/login", follow_redirects=True).get_data(as_text=True)
        return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)

    def login(self, email):
        self.client.post("/logout", data={"csrf_token": self.csrf()})
        response = self.client.post("/login", data={"email": email, "password": PASSWORD, "csrf_token": self.csrf()})
        self.assertEqual(response.status_code, 302)

    def upload(self, filename="picture.png", raw=None, endpoint=None, fields=None):
        response = self.client.post(endpoint or f"/api/employees/{self.employee_id}/photo",
            data={"photo": (io.BytesIO(raw if raw is not None else image_bytes()), filename), **(fields or {})},
            headers={"X-CSRFToken": self.csrf()})
        response.request.input_stream.close()
        return response

    def employee_fields(self):
        return {"number": "NEW-001", "name": "New Employee", "email": "new@example.com", "contact_number": "+63 912 345 6789",
            "department": "Operations", "position": "Staff", "hired_on": "2026-12-03", "salary": "30000",
            "shift_id": str(self.shift.id), "employment_type": "Full-time", "status": "Active", "password": ""}

    def test_add_edit_remove_photo_and_contact_from_employee_form(self):
        fields = self.employee_fields()
        response = self.upload(endpoint="/api/employees", fields=fields)
        self.assertEqual(response.status_code, 200, response.json)
        employee = db.session.get(Employee, response.json["id"])
        employee_id, old_url = employee.id, employee.photo_url
        self.assertTrue(employee.photo.startswith("media:"))
        self.assertEqual(employee.contact_number, fields["contact_number"])
        self.assertEqual(self.client.get(old_url).status_code, 200)
        fields.update(name="Corrected Employee", contact_number="", remove_photo="on")
        response = self.client.post(f"/api/employees/{employee_id}", data=fields, headers={"X-CSRFToken": self.csrf()})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIsNone(employee.photo)
        self.assertIsNone(employee.contact_number)
        self.assertEqual(employee.name, "Corrected Employee")
        self.assertEqual(self.client.get(old_url).status_code, 404)
        self.assertIn("No employee photo", self.client.get(f"/id/{employee.public_id}").get_data(as_text=True))

    def test_all_supported_formats_are_normalized_to_private_jpeg_files(self):
        for extension, format in (("jpg", "JPEG"), ("jpeg", "JPEG"), ("png", "PNG"), ("webp", "WEBP")):
            with self.subTest(extension=extension):
                response = self.upload("../../unsafe." + extension, image_bytes(format))
                self.assertEqual(response.status_code, 200, response.json)
                key = photo_key(self.employee.photo)
                self.assertRegex(key, r"^[a-f0-9]{32}\.jpg$")
                saved = Path(self.directory) / key
                self.assertTrue(saved.is_file())
                with Image.open(saved) as image:
                    self.assertEqual((image.format, image.size), ("JPEG", (240, 240)))
                self.assertEqual(self.user.photo, self.employee.photo)

    def test_invalid_uploads_and_contact_preserve_existing_record(self):
        self.assertEqual(self.upload().status_code, 200)
        original = self.employee.photo
        for filename, raw in (("image.svg", image_bytes()), ("image.png", b"not an image"),
                              ("image.jpg", b"x" * (4 * 1024 * 1024 + 1))):
            response = self.upload(filename, raw)
            self.assertIn(response.status_code, (400, 413))
            self.assertEqual(self.employee.photo, original)
        fields = self.employee_fields()
        fields.update(number=self.employee.number, email=self.employee.email, name="Should not save", contact_number="-------")
        response = self.client.post(f"/api/employees/{self.employee_id}", json=fields, headers={"X-CSRFToken": self.csrf()})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.employee.name, "Rusty Lopez")

    def test_employee_self_service_cannot_edit_another_employee(self):
        self.login(self.user.email)
        response = self.upload(endpoint="/api/profile/photo", fields={"employee_id": self.noel.id})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.noel.photo)
        self.assertEqual(self.employee.photo, self.user.photo)
        self.assertEqual(self.upload(endpoint=f"/api/employees/{self.noel.id}/photo").status_code, 403)
        self.assertEqual(self.client.get(f"/api/employees/{self.noel.id}").status_code, 403)
        self.assertEqual(self.client.post("/api/profile/photo", data={}).status_code, 400)

    def test_hr_can_remove_employee_photo_but_cannot_change_admin_linked_photo(self):
        self.assertEqual(self.upload().status_code, 200)
        self.login(self.hr.email)
        response = self.client.post(f"/api/employees/{self.employee_id}/photo", data={"remove_photo": "on"},
                                    headers={"X-CSRFToken": self.csrf()})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.employee.photo)
        self.employee.user = self.admin
        db.session.commit()
        self.assertEqual(self.upload().status_code, 403)

    def test_photo_changes_preserve_qr_and_private_fields_stay_off_public_pages(self):
        response = self.client.post(f"/api/qr/{self.employee_id}", json={}, headers={"X-CSRFToken": self.csrf()})
        self.assertEqual(response.status_code, 200)
        token = response.json["token"]
        qr = db.session.scalar(select(QRToken).where(QRToken.employee_id == self.employee_id))
        digest = qr.digest
        self.assertEqual(self.upload().status_code, 200)
        guest = self.app.test_client()
        page = guest.get(f"/verify/{token}")
        self.assertEqual(page.status_code, 200)
        for url in (f"/verify/{token}", f"/id/{self.employee.public_id}", f"/api/phone/attendance/{token}", f"/api/id/live/{self.employee.public_id}"):
            html = guest.get(url).get_data(as_text=True)
            self.assertIn(self.employee.photo_url, html)
            for private in (self.employee.email, self.employee.contact_number, "30000", "password_hash"):
                self.assertNotIn(private, html)
        self.assertEqual(guest.get(self.employee.photo_url).mimetype, "image/jpeg")
        self.assertEqual(qr.digest, digest)
        self.assertFalse(qr.revoked)
        self.assertIsNone(qr.consumed_at)
        self.assertEqual(db.session.scalar(select(func.count()).select_from(Attendance)), 0)

    def test_replaced_and_inactive_photos_are_not_publicly_accessible(self):
        self.upload()
        old_url = self.employee.photo_url
        self.upload(raw=image_bytes(color="blue"))
        guest = self.app.test_client()
        self.assertEqual(guest.get(old_url).status_code, 404)
        current_url = self.employee.photo_url
        self.employee.status = "Inactive"
        db.session.commit()
        self.assertEqual(guest.get(current_url).status_code, 404)
        self.assertEqual(self.client.get(current_url).status_code, 200)

    def test_committed_photo_changes_update_live_identity_and_cross_module_views(self):
        employee_id, public_id = self.employee_id, self.employee.public_id
        row = Attendance(employee_id=employee_id, shift_id=self.shift.id, shift_date=local_date(),
                         time_in=to_utc(datetime.combine(local_date(), time(8))))
        db.session.add(row)
        db.session.commit()
        before = self.app.extensions["workforce_realtime"].revision
        self.upload()
        self.assertNotEqual(self.app.extensions["workforce_realtime"].revision, before)
        photo_url = self.employee.photo_url
        for page in ("employees", "attendance", "dashboard"):
            self.assertIn(photo_url, self.client.get("/" + page).get_data(as_text=True))
        self.assertIn(photo_url, self.client.get(f"/api/id/live/{public_id}").json["html"])
        self.login(self.user.email)
        for page in ("profile", "portal"):
            self.assertIn(photo_url, self.client.get("/" + page).get_data(as_text=True))

    def test_storage_failure_does_not_change_identity_or_qr(self):
        self.upload()
        previous = self.employee.photo
        with patch.object(storage(), "put", side_effect=MediaError("private failure")):
            response = self.upload(raw=image_bytes(color="blue"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.employee.photo, previous)
        self.assertEqual(self.user.photo, previous)

    def test_rollback_discards_only_new_media(self):
        self.upload()
        old_key = photo_key(self.employee.photo)
        reference = save_bytes(image_bytes())
        new_key = photo_key(reference)
        self.assertIsNotNone(storage().read(new_key))
        db.session.rollback()
        self.assertIsNone(storage().read(new_key))
        self.assertIsNotNone(storage().read(old_key))
        with self.assertRaises(MediaError):
            FileStorage(self.directory).read("../../outside.jpg")

    def test_legacy_photo_conversion_is_repeatable_and_synchronizes_linked_account(self):
        legacy = "data:image/png;base64," + base64.b64encode(image_bytes()).decode()
        self.employee.photo = self.user.photo = legacy
        db.session.commit()
        runner = self.app.test_cli_runner()
        result = runner.invoke(args=["migrate-photos"])
        self.assertEqual(result.exit_code, 0, result.output)
        db.session.expire_all()
        self.assertTrue(self.employee.photo.startswith("media:"))
        self.assertEqual(self.employee.photo, self.user.photo)
        reference = self.employee.photo
        self.assertEqual(runner.invoke(args=["migrate-photos"]).exit_code, 0)
        self.assertEqual(self.employee.photo, reference)

    def test_legacy_account_only_photo_migrates_to_employee_and_empty_account_is_synchronized(self):
        self.user.photo = "data:image/png;base64," + base64.b64encode(image_bytes()).decode()
        self.employee.photo = None
        db.session.commit()
        runner = self.app.test_cli_runner()
        self.assertEqual(runner.invoke(args=["migrate-photos"]).exit_code, 0)
        db.session.expire_all()
        self.assertEqual(self.employee.photo, self.user.photo)
        self.assertTrue(self.employee.photo.startswith("media:"))
        reference = self.employee.photo
        self.user.photo = None
        db.session.commit()
        self.assertEqual(runner.invoke(args=["migrate-photos"]).exit_code, 0)
        db.session.expire_all()
        self.assertEqual(self.employee.photo, reference)
        self.assertEqual(self.user.photo, reference)

    def test_seed_is_repeatable_preserves_ids_logins_financial_links_and_unrelated_employees(self):
        password_hash = self.user.password_hash
        noel_before = (self.noel.id, self.noel.name, self.noel.number, self.noel.email, self.noel.salary)
        payroll = Payroll(employee_id=self.employee_id, starts_on=date(2026, 11, 1), ends_on=date(2026, 11, 30),
            frequency="monthly", status="Finalized", figures={"employee_snapshot": {"name": "Rusty Lopez"}, "net": 28000}, created_by=self.admin.id)
        db.session.add(payroll)
        db.session.commit()
        result = seed_employees(existing_rusty=self.employee.number)
        self.assertEqual((result["created"], result["updated"]), (4, 1))
        again = seed_employees(existing_rusty=self.employee.number)
        self.assertEqual((again["created"], again["updated"]), (0, 0))
        self.assertEqual(set(db.session.scalars(select(Employee.name))), {*SAMPLE_NAMES, "Noel"})
        self.assertEqual(self.employee.id, self.employee_id)
        self.assertEqual(self.employee.user_id, self.user_id)
        self.assertEqual(self.user.password_hash, password_hash)
        self.assertEqual(self.user.name, SAMPLE_NAMES[0])
        self.assertEqual((self.noel.id, self.noel.name, self.noel.number, self.noel.email, self.noel.salary), noel_before)
        self.assertEqual(payroll.employee_id, self.employee_id)
        self.assertEqual(payroll.figures["net"], 28000)
        self.assertEqual(payroll.figures["employee_snapshot"]["name"], "Rusty Lopez")

    def test_seed_refuses_reserved_number_collision_and_wrong_adoption(self):
        self.noel.number = "WF-SAMPLE-002"
        db.session.commit()
        with self.assertRaisesRegex(ValueError, "reserved"):
            seed_employees(existing_rusty=self.employee.number)
        db.session.rollback()
        self.assertEqual(self.employee.name, "Rusty Lopez")
        self.assertEqual(db.session.scalar(select(func.count()).select_from(Employee)), 2)
        with self.assertRaisesRegex(ValueError, "safely identified"):
            seed_employees(existing_rusty=self.noel.number)
        db.session.rollback()

    def test_legacy_seed_adopts_only_exact_signatures(self):
        self.employee.number = "WF-0001"
        self.employee.name = "Isabella Reyes"
        self.employee.email = "employee@workforce.com"
        self.noel.number = "WF-0002"  # A coinciding number alone never identifies a sample.
        db.session.commit()
        result = seed_employees(adopt_legacy=True)
        self.assertEqual(result["created"], 4)
        self.assertEqual(self.employee.name, SAMPLE_NAMES[0])
        self.assertEqual(self.employee.id, self.employee_id)
        self.assertEqual(self.noel.name, "Noel")

    def test_scan_display_and_payslip_name_follow_employee_record_without_rewriting_snapshots(self):
        scan = ScanLog(employee=self.employee, outcome="Time In", detail="Rusty Lopez successfully clocked in.")
        self.employee.name = SAMPLE_NAMES[0]
        figures = compute_payroll(self.employee, {"starts_on": "2026-11-01", "ends_on": "2026-11-30", "frequency": "monthly"})
        figures["employee_snapshot"]["name"] = "Old Sample Name"
        payroll = Payroll(employee=self.employee, starts_on=date(2026, 11, 1), ends_on=date(2026, 11, 30), frequency="monthly", status="Finalized", figures=figures)
        from app.reports import payslip_pdf
        with patch("app.reports.pdf_document", side_effect=lambda title, blocks: blocks):
            blocks = payslip_pdf(payroll)
        self.assertIn(SAMPLE_NAMES[0], [b.getPlainText() for b in blocks if hasattr(b, "getPlainText")])
        self.assertEqual(scan.display_detail, SAMPLE_NAMES[0] + " successfully clocked in.")
        self.assertEqual(scan.detail, "Rusty Lopez successfully clocked in.")
        self.assertEqual(figures["employee_snapshot"]["name"], "Old Sample Name")

    def test_media_backup_restore_roundtrip_includes_actual_image(self):
        self.upload()
        reference, url = self.employee.photo, self.employee.photo_url
        key = photo_key(reference)
        original = storage().read(key)
        path = Path(self.directory) / "with-photos.json.gz"
        result = create_backup(path)
        with gzip.open(path, "rt") as stream:
            document = json.load(stream)
        self.assertEqual(base64.b64decode(document["media"][key]), original)
        db.session.remove()
        db.drop_all()
        db.create_all()
        storage().delete(key)
        self.assertEqual(restore_backup(path, db.engine.url.database), result["records"])
        self.assertEqual(storage().read(key), original)
        self.assertEqual(db.session.get(Employee, self.employee_id).photo, reference)
        self.assertEqual(self.app.test_client().get(url).status_code, 200)


class S3MediaTests(unittest.TestCase):
    def test_private_s3_adapter_uses_generated_keys_and_refuses_overwriting_different_bytes(self):
        class Missing(Exception):
            response = {"Error": {"Code": "NoSuchKey"}}
        class Client:
            def __init__(self):
                self.objects = {}
                self.uploads = []
            def get_object(self, Bucket, Key):
                if Key not in self.objects:
                    raise Missing()
                return {"Body": io.BytesIO(self.objects[Key])}
            def put_object(self, **kwargs):
                self.uploads.append(kwargs)
                self.objects[kwargs["Key"]] = kwargs["Body"]
            def delete_object(self, Bucket, Key):
                self.objects.pop(Key, None)
        client = Client()
        with patch.dict("sys.modules", {"boto3": SimpleNamespace(client=lambda *args, **kwargs: client)}):
            backend = S3Storage({"MEDIA_S3_BUCKET": "private-test-bucket", "MEDIA_S3_PREFIX": "photos"})
        key = "a" * 32 + ".jpg"
        self.assertTrue(backend.put(key, b"first image"))
        self.assertFalse(backend.put(key, b"first image"))
        with self.assertRaises(MediaError):
            backend.put(key, b"different image")
        with self.assertRaises(MediaError):
            backend.put("../escape.jpg", b"image")
        self.assertEqual(client.uploads[0]["IfNoneMatch"], "*")
        self.assertEqual(client.uploads[0]["ContentType"], "image/jpeg")
        self.assertNotIn("ACL", client.uploads[0])
        backend.delete(key)
        self.assertIsNone(backend.read(key))
