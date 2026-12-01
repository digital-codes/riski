"""Feedback log (change: ai-act-feedback-ui).

Append-only JSON list log for summary feedback ("Gut"/"Schlecht"). The
file holds at most ``FEEDBACK_LOG_MAX`` entries; appends beyond the cap
drop the oldest entries first. Writes are serialized with a threading
lock and made durable via temp-file + ``os.replace`` (atomic on POSIX),
so a crash mid-write leaves the previous complete file in place. A
corrupt existing file is moved aside (``.bak``) and the log restarts
empty instead of poisoning every later append.

Single-worker assumption: the supervisor runs one uvicorn worker; if
that ever changes, replace the ``threading.Lock`` with an OS-level
lockfile (flock) around the read-modify-write section.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

FEEDBACK_LOG_MAX = 1000

_LOCK = threading.Lock()

# cwd-independent anchor: <repo root>/log/feedback.json
_DEFAULT_PATH = Path(__file__).resolve().parents[2] / "log" / "feedback.json"


def feedback_log_path() -> Path:
    """Log file location; ``RISKI_FEEDBACK_LOG`` overrides (tests)."""
    env = os.environ.get("RISKI_FEEDBACK_LOG")
    return Path(env) if env else _DEFAULT_PATH


def read_feedback() -> list[dict]:
    """Current log entries; [] when absent or unreadable (corrupt files
    are moved to ``<name>.bak`` first)."""
    return _read_entries(feedback_log_path())


def _read_entries(path: Path) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        try:  # keep the broken file for inspection, start fresh
            path.replace(path.with_suffix(path.suffix + ".bak"))
        except OSError:
            pass
        return []
    return data if isinstance(data, list) else []


def append_feedback(entry: dict) -> list[dict]:
    """Append one entry, trim to the last ``FEEDBACK_LOG_MAX`` entries,
    persist atomically, and return the resulting list."""
    path = feedback_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        entries = _read_entries(path)
        entries.append(entry)
        if len(entries) > FEEDBACK_LOG_MAX:
            entries = entries[-FEEDBACK_LOG_MAX:]
        fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                   prefix=".feedback-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(entries, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            # the log holds queries (personal data) — owner-only even if a
            # later umask change loosens the temp-file mode
            os.chmod(path, 0o600)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return entries
