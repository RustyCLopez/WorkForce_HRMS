"""Private images with opaque references in SQL and replaceable storage."""
import base64
import io
import re
import uuid
from pathlib import Path

from flask import Blueprint, abort, current_app, has_request_context, send_file, url_for
from flask_login import current_user, login_required
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from . import db

media = Blueprint("media", __name__)
MAX_PHOTO_BYTES = 4 * 1024 * 1024
KEY = re.compile(r"^[a-f0-9]{32}\.jpg$")
LEGACY = re.compile(r"^data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$")


class MediaError(Exception):
    pass


def photo_key(reference):
    key = (reference or "").removeprefix("media:")
    return key if (reference or "").startswith("media:") and KEY.fullmatch(key) else None


class FileStorage:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def path(self, key):
        if not KEY.fullmatch(key):
            raise MediaError("Invalid media identifier.")
        path = (self.root / key).resolve()
        if path.parent != self.root:
            raise MediaError("Invalid media path.")
        return path

    def read(self, key):
        try:
            with self.path(key).open("rb") as stream:
                data = stream.read(MAX_PHOTO_BYTES + 1)
            if len(data) > MAX_PHOTO_BYTES:
                raise MediaError("Stored image is too large.")
            return data
        except FileNotFoundError:
            return None
        except OSError as error:
            raise MediaError("Media storage is unavailable.") from error

    def put(self, key, data):
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with self.path(key).open("xb") as output:
                output.write(data)
            return True
        except FileExistsError:
            if self.read(key) != data:
                raise MediaError("Media identifier already exists.")
            return False
        except OSError as error:
            raise MediaError("Media storage is unavailable.") from error

    def delete(self, key):
        try:
            self.path(key).unlink(missing_ok=True)
        except OSError as error:
            raise MediaError("Media storage is unavailable.") from error


class S3Storage:
    """Optional private S3-compatible backend; images are served by Flask."""
    def __init__(self, config):
        try:
            import boto3
        except ImportError as error:
            raise RuntimeError("Install boto3 before selecting S3 media storage.") from error
        self.bucket = config.get("MEDIA_S3_BUCKET")
        if not self.bucket:
            raise RuntimeError("Set MEDIA_S3_BUCKET for S3 media storage.")
        self.prefix = config.get("MEDIA_S3_PREFIX", "workforce/photos").strip("/") + "/"
        self.client = boto3.client("s3", endpoint_url=config.get("MEDIA_S3_ENDPOINT_URL") or None,
                                  region_name=config.get("MEDIA_S3_REGION") or None)

    def object_key(self, key):
        if not KEY.fullmatch(key):
            raise MediaError("Invalid media identifier.")
        return self.prefix + key

    def read(self, key):
        try:
            stream = self.client.get_object(Bucket=self.bucket, Key=self.object_key(key))["Body"]
            try:
                data = stream.read(MAX_PHOTO_BYTES + 1)
            finally:
                stream.close()
            if len(data) > MAX_PHOTO_BYTES:
                raise MediaError("Stored image is too large.")
            return data
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                return None
            raise MediaError("Media storage is unavailable.") from error

    def put(self, key, data):
        existing = self.read(key)
        if existing is not None:
            if existing != data:
                raise MediaError("Media identifier already exists.")
            return False
        try:
            self.client.put_object(Bucket=self.bucket, Key=self.object_key(key), Body=data,
                                   ContentType="image/jpeg", IfNoneMatch="*")
        except Exception as error:
            raise MediaError("Media storage is unavailable.") from error
        return True

    def delete(self, key):
        try:
            self.client.delete_object(Bucket=self.bucket, Key=self.object_key(key))
        except Exception as error:
            raise MediaError("Media storage is unavailable.") from error


def storage():
    backend = current_app.extensions.get("workforce_media")
    if backend is None:
        config = current_app.config
        kind = config["MEDIA_STORAGE_BACKEND"]
        if kind == "filesystem":
            backend = FileStorage(config["MEDIA_ROOT"])
        elif kind == "s3":
            backend = S3Storage(config)
        elif kind == "vercel_blob":
            from .blob_storage import VercelBlobStorage
            backend = VercelBlobStorage(config)
        else:
            raise RuntimeError("Choose filesystem, s3, or vercel_blob for MEDIA_STORAGE_BACKEND.")
        current_app.extensions["workforce_media"] = backend
    return backend


def normalize_image(raw):
    if not raw or len(raw) > MAX_PHOTO_BYTES:
        raise ValueError("Choose a photo up to 4 MB.")
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > 16000000:
                raise ValueError("Use a JPG, PNG, or WebP image up to 16 megapixels.")
            image = ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"), (240, 240))
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=85)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ValueError("That file is not a supported image.") from error


def save_bytes(raw):
    key = uuid.uuid4().hex + ".jpg"
    backend = storage()
    if backend.put(key, raw):
        db.session.info.setdefault("new_media", []).append((backend, key))
    return "media:" + key


def save_upload(upload):
    if not upload or Path(upload.filename or "").suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
        abort(400, "Choose a JPG, JPEG, PNG, or WebP photo.")
    try:
        raw = upload.stream.read(MAX_PHOTO_BYTES + 1)
        if len(raw) > MAX_PHOTO_BYTES:
            abort(413, "Choose a photo up to 4 MB.")
        return save_bytes(normalize_image(raw))
    except ValueError as error:
        abort(400, str(error))
    except MediaError:
        abort(503, "Photo storage is unavailable. Please try again.")


@event.listens_for(Session, "after_commit")
def keep_committed_media(session):
    if not session.in_nested_transaction():
        session.info.pop("new_media", None)


@event.listens_for(Session, "after_transaction_end")
def discard_uncommitted_media(session, transaction):
    if transaction.parent is not None:
        return
    for backend, key in session.info.pop("new_media", []):
        try:
            backend.delete(key)
        except MediaError:
            pass  # A private orphan remains inaccessible through the media routes.


def photo_url(reference, *, employee=None, user=None):
    if not reference:
        return None
    if LEGACY.fullmatch(reference):
        return reference
    key = photo_key(reference)
    if not key:
        return None
    if has_request_context():
        if employee is not None:
            return url_for("media.employee_image", public_id=employee.public_id, key=key)
        return url_for("media.user_image", user_id=user.id, key=key)
    root = current_app.config.get("APPLICATION_ROOT", "/").rstrip("/")
    return f"{root}/media/employee/{employee.public_id}/{key}" if employee is not None else f"{root}/media/user/{user.id}/{key}"


def image_response(reference, key):
    if photo_key(reference) != key or not KEY.fullmatch(key):
        abort(404)
    try:
        raw = storage().read(key)
    except MediaError:
        abort(503, "Photo storage is unavailable. Please try again.")
    if raw is None:
        abort(404)
    return send_file(io.BytesIO(raw), mimetype="image/jpeg", download_name="employee-photo.jpg")


@media.get("/media/employee/<public_id>/<key>")
def employee_image(public_id, key):
    from .models import Employee
    employee = db.session.scalar(select(Employee).where(Employee.public_id == public_id))
    if employee is None or (employee.status != "Active" and not (current_user.is_authenticated and
            (current_user.is_hr or employee.user_id == current_user.id))):
        abort(404)
    return image_response(employee.photo, key)


@media.get("/media/user/<int:user_id>/<key>")
@login_required
def user_image(user_id, key):
    from .models import User
    if current_user.id != user_id and current_user.role != "super_admin":
        abort(404)
    user = db.get_or_404(User, user_id)
    return image_response(user.photo, key)


def register_media(app):
    app.register_blueprint(media)

    @app.cli.command("migrate-photos")
    def migrate_photos():
        """Move legacy inline photos into the configured private media storage."""
        import click
        from .models import Employee, User
        converted = 0
        try:
            for model in (Employee, User):
                query = select(model) if model is User else select(model).where(model.photo.is_not(None))
                for row in db.session.scalars(query).all():
                    reference = (row.employee.photo or row.photo) if isinstance(row, User) and row.employee else row.photo
                    if LEGACY.fullmatch(reference or ""):
                        raw = base64.b64decode(reference.split(",", 1)[1], validate=True)
                        reference = save_bytes(normalize_image(raw))
                        converted += 1
                    row.photo = reference
                    if isinstance(row, User) and row.employee:
                        row.employee.photo = reference
            db.session.commit()
        except (ValueError, MediaError):
            db.session.rollback()
            raise click.ClickException("Photo migration failed; existing references were preserved.") from None
        click.echo(f"Migrated {converted} photo(s).")
