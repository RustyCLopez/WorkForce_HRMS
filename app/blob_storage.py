"""Private Vercel Blob photos, served only through the existing media routes.

The pinned official SDK provides bounded streaming reads and conditional creates.
SQL keeps the same opaque ``media:<uuid>.jpg`` references as other backends.
"""
import re

from .media import KEY, MAX_PHOTO_BYTES, MediaError


class VercelBlobStorage:
    def __init__(self, config):
        try:
            from vercel.api import session
            from vercel.blob import sync as blob
        except ImportError as error:
            raise RuntimeError("Install requirements-media.txt before selecting Vercel Blob storage.") from error

        token = config.get("BLOB_READ_WRITE_TOKEN", "")
        store_id = config.get("BLOB_STORE_ID", "")
        if not isinstance(token, str) or not token.strip() or not isinstance(store_id, str) or not store_id.strip():
            raise RuntimeError("Set BLOB_READ_WRITE_TOKEN and BLOB_STORE_ID for private Vercel Blob storage.")
        prefix = config.get("MEDIA_BLOB_PREFIX", "workforce/photos")
        if not isinstance(prefix, str):
            raise RuntimeError("Use a relative folder name for MEDIA_BLOB_PREFIX.")
        prefix = prefix.strip("/")
        if not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", prefix):
            raise RuntimeError("Use a relative folder name for MEDIA_BLOB_PREFIX.")
        self.prefix = prefix + "/"
        self.client = blob
        self._session = session
        credentials = blob.BlobCredentials(token=token, store_id=store_id)
        self._options = blob.SyncBlobServiceOptions(credentials_factory=lambda: credentials)

    def object_key(self, key):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise MediaError("Invalid media identifier.")
        return self.prefix + key

    def read(self, key):
        path = self.object_key(key)
        try:
            # A synchronous SDK context keeps credentials scoped to this app,
            # closes every response, and never changes process environment values.
            with self._session(service_options=[self._options]):
                with self.client.stream_blob(path, access="private") as download:
                    if download.metadata.status_code != 200:
                        raise MediaError("Media storage is unavailable.")
                    size = download.metadata.size
                    if size is not None and size > MAX_PHOTO_BYTES:
                        raise MediaError("Stored image is too large.")
                    data = bytearray()
                    for chunk in download:
                        if len(data) + len(chunk) > MAX_PHOTO_BYTES:
                            raise MediaError("Stored image is too large.")
                        data.extend(chunk)
                    return bytes(data)
        except self.client.BlobNotFoundError:
            return None
        except MediaError:
            raise
        except Exception as error:
            raise MediaError("Media storage is unavailable.") from error

    def put(self, key, data):
        path = self.object_key(key)
        if not isinstance(data, bytes) or not data or len(data) > MAX_PHOTO_BYTES:
            raise MediaError("Choose a photo up to 4 MB.")
        existing = self.read(key)
        if existing is not None:
            if existing != data:
                raise MediaError("Media identifier already exists.")
            return False
        try:
            with self._session(service_options=[self._options]):
                self.client.put_blob(path, data, access="private", content_type="image/jpeg",
                                     add_random_suffix=False, allow_overwrite=False)
        except Exception as error:
            # A concurrent create, or a lost upload response, must never overwrite
            # an existing object. Re-reading also makes backup restores repeatable.
            existing = self.read(key)
            if existing == data:
                return False
            if existing is not None:
                raise MediaError("Media identifier already exists.") from error
            raise MediaError("Media storage is unavailable.") from error
        return True

    def delete(self, key):
        path = self.object_key(key)
        try:
            with self._session(service_options=[self._options]):
                self.client.delete_blob(path)
        except self.client.BlobNotFoundError:
            return
        except Exception as error:
            raise MediaError("Media storage is unavailable.") from error
