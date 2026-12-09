"""Structured logs: one JSON object per line, every line tagged with the current request ID.

The request ID lives in a context variable. asyncio copies the context into every task it starts,
so the ID set by the API middleware (or by the pipeline for each station) follows the request into
every parallel upstream call without being passed by hand. To trace one request:

    grep '"request_id": "3f9c..."' api.log        # locally
    filter request_id = "3f9c..."                 # CloudWatch Logs Insights, S6
"""

import contextvars
import json
import logging
import sys
from datetime import UTC, datetime

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

# Stamp the ID when the record is created, not when it is formatted: a buffered or queued handler
# formats later, on another task or thread, where the context would name a different request.
_factory = logging.getLogRecordFactory()


def _stamped(*args, **kwargs) -> logging.LogRecord:
    record = _factory(*args, **kwargs)
    record.request_id = request_id.get()
    return record


if not getattr(_factory, "stamps_request_id", False):
    _stamped.stamps_request_id = True
    logging.setLogRecordFactory(_stamped)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        out.update(getattr(record, "fields", {}))
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def setup(level: str = "INFO") -> None:
    """Send the app's loggers to stderr as JSON. Idempotent, and leaves other handlers alone."""
    root = logging.getLogger("weather")
    if not any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    root.setLevel(level.upper())
    root.propagate = False
