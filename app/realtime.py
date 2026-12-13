"""Commit-driven invalidations for the local, single-process WorkForce server."""
import hashlib
import json
import threading
import time
import uuid

from flask import Response, current_app, has_app_context, jsonify, request
from flask_wtf.csrf import generate_csrf
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session


def live_response(data):
    """Conditional private views: always authorize first, then avoid unchanged payloads."""
    def stable(value):
        if isinstance(value, dict):
            return {key: stable(item) for key, item in value.items()
                    if key not in {"csrf_token", "updated_at", "server_time"}}
        if isinstance(value, list):
            return [stable(item) for item in value]
        return value

    from .services import local_time
    from .models import utcnow
    etag = hashlib.sha256(json.dumps(stable(data), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    response = jsonify(data) if not request.if_none_match.contains(etag) else Response(status=304)
    response.set_etag(etag)
    response.headers["X-CSRF-Token"] = generate_csrf()
    response.headers["X-WorkForce-Time"] = local_time(utcnow(), "%I:%M:%S %p")
    return response


class ChangeBroker:
    def __init__(self):
        self.condition = threading.Condition()
        self.revision = uuid.uuid4().hex

    def publish(self):
        with self.condition:
            self.revision = uuid.uuid4().hex
            self.condition.notify_all()

    def wait(self, previous, timeout):
        with self.condition:
            self.condition.wait_for(lambda: self.revision != previous, timeout=timeout)
            return self.revision


@event.listens_for(Session, "after_flush")
def track_flushed_changes(session, flush_context):
    session.info["workforce_changed"] = True


@event.listens_for(Session, "do_orm_execute")
def track_bulk_changes(execution):
    if execution.is_update or execution.is_delete or execution.is_insert:
        execution.session.info["workforce_changed"] = True


@event.listens_for(Session, "after_commit")
def broadcast_committed_changes(session):
    if session.in_nested_transaction():
        return
    changed = session.info.pop("workforce_changed", False)
    if changed and has_app_context():
        broker = current_app.extensions.get("workforce_realtime")
        if broker:
            broker.publish()


@event.listens_for(Session, "after_soft_rollback")
def discard_rolled_back_changes(session, previous_transaction):
    if previous_transaction.parent is None:
        session.info.pop("workforce_changed", None)


def event_stream(authorized):
    """Stream opaque signals only; authorized JSON views supply the actual data.

    The generator deliberately retains no request context or SQL connection
    during waits. Reconnection revalidates the signed session/QR every 30s.
    """
    app = current_app._get_current_object()
    if app.config.get("REALTIME_TRANSPORT") == "poll":
        # Each short, authorized live-view request reads the shared database.
        # A process-local stream cannot broadcast to other serverless workers.
        return Response(status=204)
    broker = app.extensions["workforce_realtime"]
    heartbeat = app.config["REALTIME_HEARTBEAT_SECONDS"]
    lifetime = app.config["REALTIME_STREAM_SECONDS"]

    def signal(event_name, revision):
        return f"id: {revision}\nevent: {event_name}\ndata: {json.dumps({'revision': revision})}\n\n"

    def generate():
        revision = broker.revision
        deadline = time.monotonic() + lifetime
        yield "retry: 1000\n" + signal("change", revision)
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            next_revision = broker.wait(revision, min(heartbeat, max(0, remaining)))
            if time.monotonic() >= deadline:
                break
            try:
                with app.app_context():
                    permitted = authorized()
            except SQLAlchemyError:
                yield "event: unavailable\ndata: {}\n\n"
                return
            if not permitted:
                yield "event: access\ndata: {}\n\n"
                return
            yield signal("change" if next_revision != revision else "clock", next_revision)
            revision = next_revision

    return Response(generate(), mimetype="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no",
    })
