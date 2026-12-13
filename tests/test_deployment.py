"""Serverless startup never uses XAMPP or an ephemeral photo directory."""
import os
import ssl
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import create_app, db
from app.deployment import mysql_tls_context, validate_serverless


class DeploymentTests(unittest.TestCase):
    def config(self, **updates):
        return {"SQLALCHEMY_DATABASE_URI": "mysql+pymysql://user:password@mysql.example.com/workforce",
                "MEDIA_STORAGE_BACKEND": "vercel_blob", "BLOB_READ_WRITE_TOKEN": "synthetic-test-token",
                "BLOB_STORE_ID": "synthetic-store", "SESSION_COOKIE_SECURE": True, **updates}

    def test_cloud_rejects_local_database_and_nonpersistent_media(self):
        for host in ("localhost", "127.0.0.1", "192.168.1.2", "0.0.0.0", "mysql.local"):
            with self.subTest(host=host), self.assertRaisesRegex(RuntimeError, "online MySQL"):
                validate_serverless(self.config(SQLALCHEMY_DATABASE_URI=f"mysql+pymysql://user:password@{host}/workforce"))
        with self.assertRaisesRegex(RuntimeError, "temporary"):
            validate_serverless(self.config(MEDIA_STORAGE_BACKEND="filesystem"))
        with self.assertRaisesRegex(RuntimeError, "private Vercel Blob"):
            validate_serverless(self.config(BLOB_READ_WRITE_TOKEN=""))
        with self.assertRaisesRegex(RuntimeError, "private MEDIA_S3_BUCKET"):
            validate_serverless(self.config(MEDIA_STORAGE_BACKEND="s3", MEDIA_S3_BUCKET=""))
        with self.assertRaisesRegex(RuntimeError, "SESSION_COOKIE_SECURE"):
            validate_serverless(self.config(SESSION_COOKIE_SECURE=False))
        validate_serverless(self.config())
        validate_serverless(self.config(MEDIA_STORAGE_BACKEND="s3", MEDIA_S3_BUCKET="private-bucket"))

    def test_tls_verifies_provider_certificates_and_hostnames(self):
        context = mysql_tls_context()
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_cloud_administration_requires_tls_without_serverless_mode(self):
        with patch.dict(os.environ, {"VERCEL": "0", "DATABASE_REQUIRE_TLS": "true"}):
            app = create_app({"TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "mysql+pymysql://synthetic:password@mysql.example.com/workforce"})
        self.assertEqual(app.config["REALTIME_TRANSPORT"], "sse")
        options = app.config["SQLALCHEMY_ENGINE_OPTIONS"]
        context = options["connect_args"]["ssl"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        with app.app_context():
            db.engine.dispose()

    def test_serverless_uses_temporary_instance_and_short_authorized_views(self):
        with TemporaryDirectory(prefix="workforce-vercel-") as temporary:
            with patch.dict(os.environ, {"VERCEL": "1"}), patch("app.tempfile.gettempdir", return_value=temporary):
                app = create_app({"TESTING": True, "SECRET_KEY": "synthetic-deployment-test-key-32-characters",
                    "SQLALCHEMY_DATABASE_URI": "sqlite://", "MEDIA_STORAGE_BACKEND": "filesystem"})
            self.assertEqual(Path(app.instance_path), Path(temporary) / "workforce-hrms")
            self.assertEqual(app.config["REALTIME_TRANSPORT"], "poll")
            with app.app_context():
                db.create_all()
                client = app.test_client()
                html = client.get("/login", base_url="https://workforce.example.com").get_data(as_text=True)
                self.assertIn('data-realtime-transport="poll"', html)
                denied = client.get("/api/events", base_url="https://workforce.example.com")
                self.assertEqual(denied.status_code, 401)
                from app.realtime import event_stream
                with app.test_request_context():
                    response = event_stream(lambda: True)
                    self.assertEqual(response.status_code, 204)
                    self.assertEqual(response.get_data(), b"")
                db.session.remove()
                db.drop_all()
                db.engine.dispose()


if __name__ == "__main__":
    unittest.main()
