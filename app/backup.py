"""Local logical backups; restore is transactional and accepts empty databases only."""
import base64
import gzip
import hashlib
import json
import re
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path

import click
from sqlalchemy import JSON, MetaData, func, inspect, select
from sqlalchemy.exc import SQLAlchemyError

from . import db
from .media import KEY, MediaError, normalize_image, photo_key, storage

FORMAT = "workforce-logical-backup-v1"
MAX_RESTORE_BYTES = 256 * 1024 * 1024


def encode(value):
    if isinstance(value, (datetime, date, time, Decimal)):
        return {"$type": type(value).__name__, "value": str(value)}
    if isinstance(value, bytes):
        return {"$type": "bytes", "value": base64.b64encode(value).decode("ascii")}
    raise TypeError("Unsupported database value")


def decode(value):
    if set(value) != {"$type", "value"}:
        return value
    decoders = {"datetime": datetime.fromisoformat, "date": date.fromisoformat,
                "time": time.fromisoformat, "Decimal": Decimal,
                "bytes": lambda s: base64.b64decode(s, validate=True)}
    if value["$type"] not in decoders:
        raise ValueError("Unknown backup value type")
    return decoders[value["$type"]](value["value"])


def reflected_schema(connection):
    metadata = MetaData()
    metadata.reflect(bind=connection)
    tables = [table for table in metadata.sorted_tables if table.name != "alembic_version"]
    signature = {table.name: [{"name": c.name, "type": str(c.type), "nullable": c.nullable,
                               "primary_key": c.primary_key} for c in table.columns] for table in tables}
    return tables, signature


def logical_json_column(table_name, column_name):
    table = db.metadata.tables.get(table_name)
    return table is not None and column_name in table.c and isinstance(table.c[column_name].type, JSON)


def comparable_schema(signature):
    """Compare logical columns across MariaDB JSON aliases and native MySQL JSON.

    Lengths, nullability, primary keys, column order and migration revision still
    have to match. Only inherited text collations and known JSON storage aliases
    differ when moving the same migrated application from XAMPP to TiDB.
    """
    if not isinstance(signature, dict):
        return None
    result = {}
    for name, columns in signature.items():
        if not isinstance(columns, list):
            return None
        result[name] = []
        for column in columns:
            if not isinstance(column, dict) or not isinstance(column.get("name"), str) or not isinstance(column.get("type"), str):
                return None
            item = dict(column)
            kind = re.sub(r" COLLATE [A-Za-z0-9_]+$", "", item["type"])
            if logical_json_column(name, item["name"]) and kind in ("LONGTEXT", "JSON"):
                kind = "JSON"
            item["type"] = kind
            result[name].append(item)
    return result


def restore_row_values(table, row, source_columns):
    """Avoid double-encoding JSON when the source used MariaDB LONGTEXT aliases."""
    result = dict(row)
    source_types = {c["name"]: c["type"].split(" COLLATE ", 1)[0] for c in source_columns}
    for column in table.columns:
        value = result[column.name]
        if value is None or not logical_json_column(table.name, column.name):
            continue
        if source_types[column.name] == "LONGTEXT":
            try:
                value = json.loads(value)
            except (ValueError, TypeError):
                raise ValueError("Backup contains invalid JSON in an application JSON column.") from None
        result[column.name] = value if isinstance(column.type, JSON) else json.dumps(value, ensure_ascii=True)
    return result


def canonical(value):
    return json.dumps(value, default=encode, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def create_backup(destination):
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError("The backup destination already exists. Choose a new filename.")
    with db.engine.connect() as connection:
        if connection.dialect.name == "mysql":
            connection = connection.execution_options(isolation_level="REPEATABLE READ")
        with connection.begin():
            tables, signature = reflected_schema(connection)
            rows = {table.name: [dict(row) for row in connection.execute(select(table)).mappings()] for table in tables}
            revision = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() if inspect(connection).has_table("alembic_version") else None
    data = {"format": FORMAT, "created_at": datetime.now(timezone.utc).isoformat(),
            "revision": revision, "schema": signature, "rows": rows}
    images = {}
    for key in referenced_media(rows):
        raw = storage().read(key)
        if raw is None:
            raise ValueError("A referenced employee photo is missing. Restore its media file before backing up.")
        images[key] = base64.b64encode(raw).decode("ascii")
    data["media"] = images
    data["sha256"] = hashlib.sha256(canonical(data)).hexdigest()
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents accidental overwrites, including existing symlinks.
    created = False
    try:
        with destination.open("xb") as output:
            created = True
            with gzip.GzipFile(fileobj=output, mode="wb", mtime=0) as compressed:
                compressed.write(canonical(data))
    except Exception:
        if created and destination.is_file():
            destination.unlink()
        raise
    return {"path": str(destination), "tables": len(rows), "records": sum(len(r) for r in rows.values()), "sha256": data["sha256"]}


def restore_backup(source, confirmed_database):
    if confirmed_database != db.engine.url.database:
        raise ValueError("The confirmation must exactly match the configured target database name.")
    try:
        with gzip.open(source, "rb") as stream:
            raw = stream.read(MAX_RESTORE_BYTES + 1)
        if len(raw) > MAX_RESTORE_BYTES:
            raise ValueError("Backup exceeds the 256 MB restore limit.")
        document = json.loads(raw)
        if not isinstance(document, dict):
            raise ValueError("This file is not a valid WorkForce backup.")
        digest = document.pop("sha256", None)
        if document.get("format") != FORMAT or digest != hashlib.sha256(canonical(document)).hexdigest():
            raise ValueError("Backup format or checksum is invalid.")
        # Decode tagged SQL values only after validating the original document bytes.
        data = json.loads(json.dumps(document), object_hook=decode)
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as error:
        raise ValueError("This file is not a valid WorkForce backup.") from error
    images = restore_images(data)
    created_images = []
    try:
        return restore_rows(data, images, created_images)
    except Exception:
        for key in created_images:
            try:
                storage().delete(key)
            except MediaError:
                pass
        raise


def referenced_media(rows):
    return {key for table in ("employee", "user") for row in rows.get(table, [])
            if (key := photo_key(row.get("photo")))}


def restore_images(data):
    images = data.get("media", {})
    if not isinstance(images, dict) or set(images) != referenced_media(data.get("rows", {})):
        raise ValueError("Backup media references are incomplete or invalid.")
    decoded = {}
    for key, encoded in images.items():
        if not isinstance(key, str) or not KEY.fullmatch(key) or not isinstance(encoded, str):
            raise ValueError("Backup media identifier is invalid.")
        try:
            raw = base64.b64decode(encoded, validate=True)
            normalize_image(raw)
        except (ValueError, TypeError) as error:
            raise ValueError("Backup contains an invalid image.") from error
        decoded[key] = raw
    return decoded


def restore_rows(data, images, created_images):
    with db.engine.begin() as connection:
        tables, signature = reflected_schema(connection)
        if comparable_schema(data.get("schema", {})) != comparable_schema(signature) or set(data.get("rows", {})) != {t.name for t in tables}:
            raise ValueError("Backup schema differs from this database. Migrate the empty target to the backup's schema version first.")
        revision = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() if inspect(connection).has_table("alembic_version") else None
        if data.get("revision") != revision:
            raise ValueError("Backup migration revision differs from the target database.")
        for table in tables:
            if connection.scalar(select(func.count()).select_from(table)):
                raise ValueError("Restore requires an empty database. Existing records were preserved. Use a separate empty database as the target.")
        for key, raw in images.items():
            if storage().put(key, raw):
                created_images.append(key)
        for table in tables:
            rows = data["rows"][table.name]
            if not isinstance(rows, list) or any(not isinstance(row, dict) or set(row) != set(table.columns.keys()) for row in rows):
                raise ValueError("Backup row columns are invalid.")
            if rows:
                values = [restore_row_values(table, row, data["schema"][table.name]) for row in rows]
                connection.execute(table.insert(), values)
    return sum(len(rows) for rows in data["rows"].values())


def register_backup_commands(app):
    @app.cli.command("backup-db")
    @click.option("--output", type=click.Path(path_type=Path), help="Optional new .json.gz destination; defaults to instance/backups.")
    def backup_db(output):
        """Create a local backup containing application records and account hashes."""
        output = output or Path(app.instance_path) / "backups" / ("WorkForce-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json.gz")
        try:
            result = create_backup(output)
        except (ValueError, SQLAlchemyError, OSError, MediaError) as error:
            if isinstance(error, ValueError):
                raise click.ClickException(str(error)) from None
            raise click.ClickException("Backup failed. Check database access and the destination directory.") from None
        click.echo(f"Backup saved: {result['path']}\n{result['tables']} tables; {result['records']} records. SHA256: {result['sha256']}")

    @app.cli.command("restore-db")
    @click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
    @click.option("--confirm-database", required=True, help="Exact name of the configured empty target database.")
    def restore_db(source, confirm_database):
        """Restore a checked backup into an empty, matching schema. Never overwrite records."""
        try:
            count = restore_backup(source, confirm_database)
        except (ValueError, SQLAlchemyError, OSError, MediaError) as error:
            if isinstance(error, ValueError):
                raise click.ClickException(str(error)) from None
            raise click.ClickException("Restore failed and its transaction was rolled back. Check the target schema and backup file.") from None
        click.echo(f"Restore completed: {count} records. Start WorkForce against the restored database.")
