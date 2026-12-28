"""Unit tests for the pii_masks phase's erasure stage
(src/update/pgPiiMask.py run_stage / run_erasure_stage, change:
pii-person-erasure-mirrors tasks 4.1-4.3). All file/DB/subprocess
dependencyies are monkeypatched - no live DB, no erasure run."""

from __future__ import annotations

import json

import pytest

from src.update import pgPiiMask

pytestmark = pytest.mark.unit


@pytest.fixture
def stage_env(monkeypatch, tmp_path):
    monkeypatch.setattr(pgPiiMask, "ERASURE_STATE_PATH",
                        tmp_path / "pii" / "watermark.json")
    monkeypatch.setattr(pgPiiMask, "ERASURE_ARTIFACTS_DIR",
                        tmp_path / "pii" / "artifacts")
    return tmp_path


class _FakeConn:
    def __init__(self, stale):
        self._stale = stale

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, stmt, *a, **k):
        class _R:
            def fetchall(self):
                return [(s,) for s in self._stale]
        _R._stale = self._stale
        return _R()


class _FakeEngine:
    def __init__(self, stale):
        self._stale = stale

    def connect(self):
        conn = _FakeConn(self._stale)
        return conn


def test_watermark_bootstrap_sets_max_sid(stage_env, monkeypatch):
    """First run without a state file: the watermark bootstraps to the
    current max sid (rows predating the stage keep their producer
    mirrors; documented residual), so the run has nothing to do."""
    monkeypatch.setattr(pgPiiMask, "get_engine",
                        lambda *a, **k: _FakeEngine(stale=[]))
    monkeypatch.setattr(pgPiiMask, "_max_file_sid", lambda conn: 4242)
    out = pgPiiMask.run_erasure_stage()
    assert out["bootstrap"] == 4242
    assert out["erasure"] == "nothing to do"
    assert pgPiiMask._load_watermark() == 4242


def test_scope_union_cap_and_deferred(stage_env, monkeypatch):
    """Scope = stale chunk sids union new sids above the watermark,
    ascending-ordered and capped at ERASURE_MAX_FILES; the deferred count
    lands in the counters."""
    monkeypatch.setattr(pgPiiMask, "ERASURE_MAX_FILES", 2)
    monkeypatch.setattr(pgPiiMask, "get_engine",
                        lambda *a, **k: _FakeEngine(stale=[900, 100]))
    monkeypatch.setattr(pgPiiMask, "_max_file_sid", lambda conn: 502)
    pgPiiMask._save_watermark(500)
    seen = {}

    def fake_pass(conn, table, sids, artifacts_dir):
        seen.setdefault(table, []).append(sids)
        return {"table": table, "stats": {"rows": len(sids or [])}}

    monkeypatch.setattr(pgPiiMask, "_run_erasure_pass", fake_pass)
    out = pgPiiMask.run_erasure_stage()
    assert out["scoped_files"] == 2
    assert out["deferred_files"] == 2
    # oldest first: union = {100, 900, 501, 502} sorted capped to [100, 501]
    assert seen["File"][-1] == [100, 501]
    assert seen["File_chunks"][-1] == [100, 501]
    # watermark advances only over the PROCESSED sids (both passes ok)
    assert pgPiiMask._load_watermark() == 501


def test_force_is_full_rebuild_without_cap(stage_env, monkeypatch):
    monkeypatch.setattr(pgPiiMask, "ERASURE_MAX_FILES", 0)
    captured = {}

    def fake_pass(conn, table, sids, artifacts_dir):
        captured[table] = sids
        return {"table": table, "stats": {}}

    monkeypatch.setattr(pgPiiMask, "_run_erasure_pass", fake_pass)
    monkeypatch.setattr(pgPiiMask, "get_engine",
                        lambda *a, **k: _FakeEngine(stale=[7]))
    out = pgPiiMask.run_erasure_stage(force=True)
    assert out["scope"] == "full-rebuild"
    assert captured["File"] is None          # unrestricted pass
    assert "deferred_files" not in out
    assert pgPiiMask._load_watermark() == -1  # untouched by force


def test_pass_failure_keeps_watermark(stage_env, monkeypatch):
    """Interrupted/mis-failing passes leave the watermark untouched so the
    next run resumes (spec: interrupted runs resume)."""
    monkeypatch.setattr(pgPiiMask, "get_engine",
                        lambda *a, **k: _FakeEngine(stale=[5]))
    monkeypatch.setattr(pgPiiMask, "_max_file_sid", lambda conn: 6)
    pgPiiMask._save_watermark(4)

    def boom(conn, table, sids, artifacts_dir):
        raise RuntimeError("spaCy down")

    monkeypatch.setattr(pgPiiMask, "_run_erasure_pass", boom)
    out = pgPiiMask.run_erasure_stage()
    assert "erasure_errors" in out
    assert pgPiiMask._load_watermark() == 4


def test_kill_switch_disables_stage(stage_env, monkeypatch):
    monkeypatch.setenv("RISKI_PII_ERASURE", "0")
    monkeypatch.setattr(pgPiiMask, "get_engine",
                        lambda *a, **k: _FakeEngine(stale=[0]))
    monkeypatch.setattr(pgPiiMask, "run_backfill",
                        lambda conn, **k: (0, 0))
    out = pgPiiMask.run_stage()
    assert "disabled" in out["erasure"]
    assert out["chunk_mirrors"] == 0


def test_run_stage_combines_backfill_and_erasure(stage_env, monkeypatch):
    """Task 4.1: the stage runs the vocabulary backfill first, then the
    erasure refinement; both counters land in one dict for the report."""
    monkeypatch.setattr(pgPiiMask, "get_engine",
                        lambda *a, **k: _FakeEngine(stale=[11]))
    monkeypatch.setattr(pgPiiMask, "_max_file_sid", lambda conn: 11)
    calls = []
    monkeypatch.setattr(
        pgPiiMask, "run_backfill",
        lambda conn, **k: calls.append(("backfill", k)) or (1, 2))
    monkeypatch.setattr(pgPiiMask, "_run_erasure_pass",
                        lambda c, t, s, d: {"table": t, "stats": {}})
    out = pgPiiMask.run_stage()
    assert calls == [("backfill", {"force": False, "limit": None,
                                   "batch_size": pgPiiMask.BATCH_SIZE})]
    assert out["chunk_mirrors"] == 1 and out["teaser_mirrors"] == 2
    # new sids above watermark 11 → none; stale sid 11 scoped
    assert out["scoped_files"] == 1 and out["stale_chunk_files"] == 1


def test_stats_json_shape(tmp_path, monkeypatch):
    """Task 4.2: the engine's stats JSON merges to the report counters
    with a combined mask count (verdict classes) and the artifact path."""
    import scripts.pii_person_mask as engine  # noqa: F401 - import path

    pd = tmp_path / "stats.json"

    class _Args:
        stats_json = str(pd)
        table = "File"

    red = object.__new__(engine.Redactor)
    red.args = _Args()
    red.stats = {"rows": 3, "changed": 1, "mask": 2, "ctx": 1, "weak": 0,
                 "ctxloc": 0, "llm_windows": 4, "llm_fail": 1, "rows_err": 0}
    red._write_stats()
    payload = json.loads(pd.read_text())
    assert payload["table"] == "File"
    assert payload["stats"]["masks"] == 3
