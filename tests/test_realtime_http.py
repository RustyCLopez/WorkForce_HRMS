"""Optional loopback HTTP integration; uses its own disposable SQLite database."""
import http.cookiejar
import io
import json
import os
import re
import threading
import time
import unittest
import uuid
from tempfile import TemporaryDirectory
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from PIL import Image
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

from app import create_app, db
from app.models import User
from tests.fixtures import TEST_PASSWORD


@unittest.skipUnless(os.getenv("WORKFORCE_HTTP_TESTS") == "1", "Set WORKFORCE_HTTP_TESTS=1 for the loopback transport check.")
class RealtimeHTTPTests(unittest.TestCase):
    def test_other_browser_receives_profile_commit_over_actual_http_stream(self):
        media_directory = self.enterContext(TemporaryDirectory(prefix="workforce-http-media-"))
        path = Path(__file__).resolve().parents[1] / "instance" / f"http-test-{uuid.uuid4().hex}.db"
        app = create_app({"TESTING": True, "MEDIA_ROOT": media_directory, "SECRET_KEY": "isolated-http-key-at-least-32-characters",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///" + path.as_posix(),
            "REALTIME_HEARTBEAT_SECONDS": 0.1, "REALTIME_STREAM_SECONDS": 3})
        closed = threading.Event()
        @app.after_request
        def track_stream_close(response):
            if response.mimetype == "text/event-stream":
                response.call_on_close(closed.set)
            return response

        server = None
        stream = None
        try:
            with app.app_context():
                db.create_all()
                for role, email in [("super_admin", "viewer@example.com"), ("hr_admin", "actor@example.com")]:
                    db.session.add(User(name=role, email=email, role=role, password_hash=generate_password_hash(TEST_PASSWORD)))
                db.session.commit()
            server = make_server("127.0.0.1", 0, app, threaded=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            def login(email):
                browser = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
                with browser.open(base + "/login", timeout=5) as response:
                    html = response.read().decode()
                csrf = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
                with browser.open(Request(base + "/login", data=urlencode({"email": email, "password": TEST_PASSWORD, "csrf_token": csrf}).encode()), timeout=5) as response:
                    response.read()
                return browser
            viewer, actor = login("viewer@example.com"), login("actor@example.com")
            with actor.open(base + "/profile", timeout=5) as response:
                csrf = re.search(r'name="csrf-token" content="([^"]+)"', response.read().decode()).group(1)
            stream = viewer.open(base + "/api/events", timeout=5)
            self.assertEqual(stream.headers.get_content_type(), "text/event-stream")
            def event():
                block = []
                while True:
                    line = stream.readline().decode()
                    if line == "\n" and block:
                        return "".join(block)
                    if not line:
                        self.fail("The live connection ended before the change arrived.")
                    block.append(line)
            initial = event()
            self.assertIn("event: change", initial)
            initial_revision = re.search(r'"revision": "([^"]+)"', initial).group(1)
            image = io.BytesIO()
            Image.new("RGB", (100, 140), "orange").save(image, format="PNG")
            boundary = "WorkForcePhotoBoundary"
            body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"photo.png\"\r\nContent-Type: image/png\r\n\r\n".encode()
                    + image.getvalue() + f"\r\n--{boundary}--\r\n".encode())
            started = time.monotonic()
            request = Request(base + "/api/profile/photo", data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "X-CSRFToken": csrf})
            with actor.open(request, timeout=5) as response:
                self.assertEqual(response.status, 200)
                response.read()
            while True:
                pushed = event()
                if "event: change" in pushed and initial_revision not in pushed:
                    break
            self.assertLess(time.monotonic() - started, 2)
            self.assertNotIn("actor@example.com", pushed)
            with viewer.open(base + "/api/live-view?page=settings", timeout=5) as response:
                live = json.load(response)
            self.assertIn("/media/user/", live["html"])
            self.assertIn("actor@example.com", live["html"])
        finally:
            if stream:
                stream.close()
                closed.wait(5)
            if server:
                server.shutdown()
                server.server_close()
            with app.app_context():
                db.session.remove()
                db.engine.dispose()
            path.unlink(missing_ok=True)
