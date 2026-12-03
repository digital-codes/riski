"""Unit tests: cumulative summary log (change: update-summary-log)."""

import json
from unittest import mock

import pytest
from sqlalchemy import create_engine

import src.riskiUpdate as ru


@pytest.fixture()
def log_path(tmp_path, monkeypatch):
    p = tmp_path / "update_summary.jsonl"
    monkeypatch.setattr(ru, "SUMMARY_LOG", p)
    monkeypatch.setattr(ru, "LOCK_FILE", str(tmp_path / "run.lock"))
    engine = create_engine("sqlite://")
    monkeypatch.setattr(ru, "StageLedger",
                        lambda *a, **k: __import__(
                            "src.db.stageLedger", fromlist=["StageLedger"]
                        ).StageLedger(engine=create_engine("sqlite://")))
    monkeypatch.setattr(ru, "get_engine", lambda *a, **k: engine)
    monkeypatch.setattr(ru, "create_snapshot_phase",
                        lambda: tmp_path / "snap.dump")
    monkeypatch.setattr(ru, "PHASE_TIMEOUT", 10.0)
    # mock every phase adapter incl. the grounding chain runner
    for name in ("_phase_sync", "_phase_ocr", "_phase_summaries",
                 "_phase_content", "_phase_teasers", "_phase_geo",
                 "_phase_tags", "_phase_pii_masks", "_phase_protocols",
                 "_phase_grounding"):
        monkeypatch.setattr(ru, name, lambda *a, **k: {})
    return p


def _lines(p):
    return [json.loads(line) for line in p.read_text().splitlines() if line]


def test_full_run_appends_one_record(log_path):
    code = ru.run_update(report_dir=str(log_path.parent))
    lines = _lines(log_path)
    assert code == ru.EXIT_OK
    assert len(lines) == 1
    rec = lines[0]
    assert rec["exit_code"] == ru.EXIT_OK
    assert rec["date"] and rec["finished_at"]
    names = {p["name"]: p["status"] for p in rec["phases"]}
    assert names["sync"] == "ok"
    assert names["grounding"] == "ok"
    assert "stages" in rec and "row_deltas" in rec


def test_second_run_appends_second_line(log_path):
    ru.run_update(report_dir=str(log_path.parent))
    ru.run_update(report_dir=str(log_path.parent))
    assert len(_lines(log_path)) == 2  # append-only growth


def test_partial_run_logs_failed_phase(log_path, monkeypatch):
    def failing_teasers(ctx, ledger):
        raise RuntimeError("llm 500")

    monkeypatch.setattr(ru, "_phase_teasers", failing_teasers)
    code = ru.run_update(report_dir=str(log_path.parent))
    rec = _lines(log_path)[-1]
    statuses = {p["name"]: p["status"] for p in rec["phases"]}
    assert code == ru.EXIT_PARTIAL
    assert rec["exit_code"] == ru.EXIT_PARTIAL
    assert statuses["teasers"] == "failed"


def test_append_failure_does_not_break_run(log_path, monkeypatch, capsys):
    # parent occupied by a FILE: mkdir fails with NotADirectoryError —
    # the run must finish with its original exit code
    blocker = log_path.parent / "blocker"
    blocker.write_text("not a directory")
    monkeypatch.setattr(ru, "SUMMARY_LOG", blocker / "log.jsonl")
    code = ru.run_update(report_dir=str(str(log_path.parent)))
    assert code == ru.EXIT_OK
    err = capsys.readouterr().err
    assert "append failed" in err
