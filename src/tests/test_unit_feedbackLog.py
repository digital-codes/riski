"""Unit tests for src.search.feedbackLog (change: ai-act-feedback-ui).

Each test redirects the log to a per-test temp file via
``RISKI_FEEDBACK_LOG``; nothing touches the real ``log/feedback.json``.
"""

import json
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from src.search import feedbackLog  # noqa: E402

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _log_file(monkeypatch, tmp_path):
    monkeypatch.setenv("RISKI_FEEDBACK_LOG", str(tmp_path / "feedback.json"))
    return tmp_path / "feedback.json"


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class TestAppend:
    def test_append_creates_file_and_preserves_order(self, _log_file):
        for i in range(3):
            feedbackLog.append_feedback({"n": i})
        entries = _read(_log_file)
        assert [e["n"] for e in entries] == [0, 1, 2]

    def test_append_returns_resulting_log(self, _log_file):
        out = feedbackLog.append_feedback({"n": 1})
        assert out == [{"n": 1}]

    def test_creates_missing_parent_dirs(self, _log_file):
        nested = _log_file.parent / "deep" / "dir" / "feedback.json"
        os.environ["RISKI_FEEDBACK_LOG"] = str(nested)
        feedbackLog.append_feedback({"n": 0})
        assert nested.exists()


class TestCap:
    def test_cap_at_1000_drops_oldest(self, _log_file):
        for i in range(1001):
            feedbackLog.append_feedback({"n": i})
        entries = _read(_log_file)
        assert len(entries) == feedbackLog.FEEDBACK_LOG_MAX
        assert entries[0]["n"] == 1       # oldest (0) dropped
        assert entries[-1]["n"] == 1000

    def test_repeated_appends_stay_at_cap(self, _log_file):
        for i in range(1010):
            feedbackLog.append_feedback({"n": i})
        entries = _read(_log_file)
        assert len(entries) == feedbackLog.FEEDBACK_LOG_MAX

    def test_file_mode_owner_only(self, _log_file):
        # change: ai-act-feedback-ui — the log holds queries (personal
        # data): created 0600 regardless of the process umask
        import stat
        feedbackLog.append_feedback({"n": 0})
        mode = stat.S_IMODE(os.stat(_log_file).st_mode)
        assert mode & 0o077 == 0, f"log must be owner-only, got {oct(mode)}"


class TestConcurrency:
    def test_concurrent_appends_keep_valid_json(self, _log_file):
        n_threads, n_each = 4, 50

        def worker(base):
            for i in range(n_each):
                feedbackLog.append_feedback({"t": base, "i": i})

        threads = [threading.Thread(target=worker, args=(t,))
                   for t in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        entries = _read(_log_file)  # must be valid JSON
        assert len(entries) == n_threads * n_each
        assert len({(e["t"], e["i"]) for e in entries}) == n_threads * n_each


class TestCorruptionRecovery:
    def test_corrupt_file_backed_up_and_log_restarts(self, _log_file):
        _log_file.write_text("{not json", encoding="utf-8")
        feedbackLog.append_feedback({"n": 0})
        entries = _read(_log_file)
        assert entries == [{"n": 0}]
        bak = _log_file.with_suffix(_log_file.suffix + ".bak")
        assert bak.exists()
        assert "not json" in bak.read_text(encoding="utf-8")

    def test_non_list_json_treated_as_corrupt(self, _log_file):
        _log_file.write_text('{"nope": true}', encoding="utf-8")
        feedbackLog.append_feedback({"n": 0})
        assert _read(_log_file) == [{"n": 0}]

    def test_missing_file_reads_empty(self, _log_file):
        assert feedbackLog.read_feedback() == []
