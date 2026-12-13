"""Private Blob contract tests; no cloud store, token, or network is used."""
from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import create_app, db
from app.blob_storage import VercelBlobStorage
from app.media import MAX_PHOTO_BYTES, MediaError, save_bytes, storage
from app.models import User


KEY = "a" * 32 + ".jpg"
OTHER_KEY = "b" * 32 + ".jpg"
PREFIX = "workforce/photos/"
CONFIG = {"BLOB_READ_WRITE_TOKEN": "isolated-test-token", "BLOB_STORE_ID": "isolated-test-store"}


class MissingBlob(Exception):
    pass


class Download:
    def __init__(self, chunks, size=None):
        self.chunks = chunks
        self.metadata = SimpleNamespace(status_code=200, size=size)
        self.closed = False
        self.chunks_read = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def __iter__(self):
        for chunk in self.chunks:
            self.chunks_read += 1
            yield chunk


class BlobStorageTests(unittest.TestCase):
    def setUp(self):
        self.objects = {}
        self.downloads = []
        self.client = SimpleNamespace(BlobNotFoundError=MissingBlob, BlobCredentials=SimpleNamespace,
            SyncBlobServiceOptions=SimpleNamespace, stream_blob=Mock(side_effect=self.stream),
            put_blob=Mock(side_effect=self.put), delete_blob=Mock(side_effect=self.delete))
        self.session = Mock(side_effect=lambda **kwargs: nullcontext())
        self.enterContext(patch.dict("sys.modules", {
            "vercel.api": SimpleNamespace(session=self.session),
            "vercel.blob": SimpleNamespace(sync=self.client),
        }))
        self.backend = VercelBlobStorage(CONFIG)

    def stream(self, path, **kwargs):
        self.assertEqual(kwargs, {"access": "private"})
        if path not in self.objects:
            raise MissingBlob()
        data = self.objects[path]
        download = Download([data], size=len(data))
        self.downloads.append(download)
        return download

    def put(self, path, data, **kwargs):
        self.assertEqual(kwargs, {"access": "private", "content_type": "image/jpeg",
                                  "add_random_suffix": False, "allow_overwrite": False})
        if path in self.objects:
            raise RuntimeError("Object already exists")
        self.objects[path] = data

    def delete(self, path):
        self.objects.pop(path, None)

    def test_private_upload_read_exact_delete_and_same_content_restore(self):
        self.assertIsNone(self.backend.read(KEY))
        self.assertTrue(self.backend.put(KEY, b"photo"))
        self.assertEqual(self.backend.read(KEY), b"photo")
        self.assertFalse(self.backend.put(KEY, b"photo"))
        self.assertEqual(self.client.put_blob.call_count, 1)
        self.objects[PREFIX + OTHER_KEY] = b"keep"
        self.backend.delete(KEY)
        self.client.delete_blob.assert_called_once_with(PREFIX + KEY)
        self.assertEqual(self.objects, {PREFIX + OTHER_KEY: b"keep"})
        self.assertTrue(all(download.closed for download in self.downloads))
        credentials = self.backend._options.credentials_factory()
        self.assertEqual(credentials.store_id, CONFIG["BLOB_STORE_ID"])
        self.assertEqual(credentials.token, CONFIG["BLOB_READ_WRITE_TOKEN"])

    def test_existing_identifier_never_overwritten(self):
        self.objects[PREFIX + KEY] = b"original"
        with self.assertRaisesRegex(MediaError, "already exists"):
            self.backend.put(KEY, b"replacement")
        self.client.put_blob.assert_not_called()
        self.assertEqual(self.objects[PREFIX + KEY], b"original")

    def test_concurrent_create_remains_safe_and_idempotent(self):
        def race(path, data, **kwargs):
            self.objects[path] = b"other photo"
            raise RuntimeError("Conditional create failed")
        self.client.put_blob.side_effect = race
        with self.assertRaisesRegex(MediaError, "already exists"):
            self.backend.put(KEY, b"my photo")
        self.assertEqual(self.objects[PREFIX + KEY], b"other photo")
        self.objects.clear()

        def lost_response(path, data, **kwargs):
            self.objects[path] = data
            raise RuntimeError("Response lost")
        self.client.put_blob.side_effect = lost_response
        self.assertFalse(self.backend.put(KEY, b"same photo"))
        self.assertEqual(self.objects[PREFIX + KEY], b"same photo")

    def test_invalid_keys_never_reach_sdk(self):
        for key in ("../photo.jpg", "https://other.invalid/photo.jpg", KEY + "/..", KEY.upper(), None):
            for operation in (lambda: self.backend.read(key), lambda: self.backend.put(key, b"photo"),
                              lambda: self.backend.delete(key)):
                with self.subTest(key=key), self.assertRaisesRegex(MediaError, "identifier"):
                    operation()
        self.session.assert_not_called()

    def test_missing_configuration_and_unsafe_prefix_rejected(self):
        for changes in ({"BLOB_READ_WRITE_TOKEN": ""}, {"BLOB_STORE_ID": ""},
                        {"MEDIA_BLOB_PREFIX": "../private"}, {"MEDIA_BLOB_PREFIX": "https://outside"},
                        {"MEDIA_BLOB_PREFIX": "photos//other"}, {"MEDIA_BLOB_PREFIX": None}):
            with self.subTest(changes=list(changes)), self.assertRaises(RuntimeError):
                VercelBlobStorage({**CONFIG, **changes})
        self.session.assert_not_called()

    def test_bounded_download_closes_when_header_reports_oversized_file(self):
        download = Download([b"unused"], size=MAX_PHOTO_BYTES + 1)
        self.client.stream_blob.side_effect = None
        self.client.stream_blob.return_value = download
        with self.assertRaisesRegex(MediaError, "too large"):
            self.backend.read(KEY)
        self.assertTrue(download.closed)
        self.assertEqual(download.chunks_read, 0)

    def test_bounded_download_closes_with_missing_or_false_size_header(self):
        for size in (None, 1):
            download = Download((b"x" * 65536 for _ in range(100)), size=size)
            self.client.stream_blob.side_effect = None
            self.client.stream_blob.return_value = download
            with self.subTest(size=size), self.assertRaisesRegex(MediaError, "too large"):
                self.backend.read(KEY)
            self.assertTrue(download.closed)
            self.assertEqual(download.chunks_read, MAX_PHOTO_BYTES // 65536 + 1)

    def test_upload_size_is_validated_before_read_or_write(self):
        for data in (b"", b"x" * (MAX_PHOTO_BYTES + 1), "not bytes"):
            with self.assertRaisesRegex(MediaError, "4 MB"):
                self.backend.put(KEY, data)
        self.session.assert_not_called()

    def test_storage_errors_are_not_reported_as_missing_images(self):
        self.client.stream_blob.side_effect = RuntimeError("secret provider error")
        with self.assertRaisesRegex(MediaError, "^Media storage is unavailable.$"):
            self.backend.read(KEY)
        self.client.delete_blob.side_effect = RuntimeError("secret provider error")
        with self.assertRaisesRegex(MediaError, "^Media storage is unavailable.$"):
            self.backend.delete(KEY)

    def test_failed_upload_is_reported_without_exposing_provider_detail(self):
        self.client.put_blob.side_effect = RuntimeError("secret provider error")
        with self.assertRaisesRegex(MediaError, "^Media storage is unavailable.$"):
            self.backend.put(KEY, b"photo")

    def test_sql_rollback_deletes_new_photo_but_commit_keeps_photo(self):
        app = create_app({"TESTING": True, "SECRET_KEY": "blob-test-secret-with-32-characters",
            "SQLALCHEMY_DATABASE_URI": "sqlite://", "MEDIA_STORAGE_BACKEND": "vercel_blob", **CONFIG})
        with app.app_context():
            db.create_all()
            try:
                self.assertIsInstance(storage(), VercelBlobStorage)
                db.session.add(User(name="Upload", email="upload@example.com", role="employee", password_hash="unused"))
                db.session.flush()
                rolled_back = save_bytes(b"temporary photo").removeprefix("media:")
                db.session.rollback()
                self.assertNotIn(PREFIX + rolled_back, self.objects)
                self.client.delete_blob.assert_called_with(PREFIX + rolled_back)
                db.session.add(User(name="Keep", email="keep@example.com", role="employee", password_hash="unused"))
                db.session.flush()
                committed = save_bytes(b"committed photo").removeprefix("media:")
                db.session.commit()
                db.session.rollback()
                self.assertEqual(self.objects[PREFIX + committed], b"committed photo")
                self.assertEqual(self.client.delete_blob.call_count, 1)
            finally:
                db.session.remove()
                db.drop_all()
                db.engine.dispose()


if __name__ == "__main__":
    unittest.main()
