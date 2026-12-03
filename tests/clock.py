"""Deterministic fixture time; individual tests can override specific boundaries."""
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch

from app.services import PH

TEST_NOW = datetime(2026,12,3,20,0)


@contextmanager
def frozen_time(at=TEST_NOW):
    instant = at.replace(tzinfo=PH)
    def now(tz=None):
        return instant.astimezone(tz) if tz else instant.astimezone(timezone.utc).replace(tzinfo=None)
    # Patch the clock, retaining real parsing/combining/types throughout the app.
    # Column-default callbacks and already-imported utcnow/local_now also use it.
    with patch("app.models.datetime", wraps=datetime) as models_clock, patch("app.services.datetime", wraps=datetime) as services_clock:
        models_clock.now.side_effect = services_clock.now.side_effect = now
        yield
