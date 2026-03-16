import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Context variables — set at the orchestration layer, readable everywhere
# ---------------------------------------------------------------------------
pipeline_run_id_var: ContextVar[str] = ContextVar("pipeline_run_id", default="")
current_entry_id_var: ContextVar[str] = ContextVar("current_entry_id", default="")
current_stage_var: ContextVar[str] = ContextVar("current_stage", default="")


# ---------------------------------------------------------------------------
# Logging filter that injects context vars into every LogRecord
# ---------------------------------------------------------------------------
class ContextInjectingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.pipeline_run_id = pipeline_run_id_var.get("")  # type: ignore[attr-defined]
        record.entry_id = current_entry_id_var.get("")  # type: ignore[attr-defined]
        record.stage = current_stage_var.get("")  # type: ignore[attr-defined]
        return True


# ---------------------------------------------------------------------------
# JSON formatter — one JSON object per line on stdout
# ---------------------------------------------------------------------------
_ALWAYS_FIELDS = ("ts", "level", "logger", "pipeline_run_id", "entry_id", "stage", "msg")
_EXTRA_KEYS = (
    "duration_ms", "model_name", "token_count",
    "similarity_score", "route_decision", "error",
)


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        obj: dict = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc)
                        .isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "pipeline_run_id": getattr(record, "pipeline_run_id", ""),
            "entry_id": getattr(record, "entry_id", ""),
            "stage": getattr(record, "stage", ""),
            "msg": record.getMessage(),
        }
        for key in _EXTRA_KEYS:
            val = getattr(record, key, None)
            if val is not None:
                obj[key] = val
        # Strip empty context fields to keep non-pipeline logs clean
        return json.dumps({k: v for k, v in obj.items() if v != ""}, default=str)


# ---------------------------------------------------------------------------
# Stage timer — context manager that sets stage, measures wall-clock time
# ---------------------------------------------------------------------------
_stage_logger = logging.getLogger("brainxtend.stage")


@contextmanager
def stage_timer(stage_name: str):
    token = current_stage_var.set(stage_name)
    t0 = time.perf_counter()
    try:
        yield
    finally:
        duration_ms = round((time.perf_counter() - t0) * 1000, 1)
        _stage_logger.info(
            "Stage completed: %s", stage_name,
            extra={"duration_ms": duration_ms},
        )
        current_stage_var.reset(token)


# ---------------------------------------------------------------------------
# Single entry-point called once at application startup
# ---------------------------------------------------------------------------
def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)

    # Avoid duplicate handlers on repeated calls (e.g. tests)
    if any(isinstance(h, logging.StreamHandler) and
           isinstance(h.formatter, JSONFormatter) for h in root.handlers):
        return

    handler = logging.StreamHandler()
    handler.setFormatter(JSONFormatter())
    handler.addFilter(ContextInjectingFilter())
    root.addHandler(handler)

    # Remove any pre-existing basic handlers so we don't get double output
    for h in root.handlers[:]:
        if h is not handler and isinstance(h, logging.StreamHandler):
            root.removeHandler(h)
