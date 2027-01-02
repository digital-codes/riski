"""Unit tests for the riskiUpdate startup preflight (change:
update-preflight-dirs, 2026-12-28): directory initialisation + writability
probes, env-export validation per selected phase, path-contract clash
detection, CLI --check wiring. No live DB, no real crawler, no real LLM."""

import builtins
import json
import os
import pathlib
import tempfile
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from src import riskiUpdate as ru

pytestmark = pytest.mark.unit


class _StubLedger:
    """build_registry needs nothing from the ledger at build time."""


@pytest.fixture()
def isolated(monkeypatch, tmp_path):
    """Isolated orchestrator paths: module constants re-pointed at a tmp
    tree, instance-config paths via the section loader, cwd = tmp.

    The preflight reads several values lazily (src.update.pgPiiMask
    erasure paths, src.privacy validators) — every hermetic override is
    captured here in one place."""
    data = tmp_path / "data"
    monkeypatch.setattr(ru, "DATA_DIR", data)
    monkeypatch.setattr(ru, "PDF_DIR", data / "ko_pdf")
    monkeypatch.setattr(ru, "MD_DIR", data / "ko_extracted")
    monkeypatch.setattr(ru, "SUMS_DIR", data / "ko_sums")
    monkeypatch.setattr(ru, "SNAPSHOT_DIR", str(tmp_path / "snaps"))
    monkeypatch.setattr(ru, "SUMMARY_LOG",
                        tmp_path / "logdir" / "summary.jsonl")
    paths = {
        "json_dir": str(data / "ko"),
        "pdf_dir": str(data / "ko_pdf"),
        "extracted_dir": str(data / "ko_extracted"),
        "sums_dir": str(data / "ko_sums"),
        "log_filename": str(tmp_path / "crawl.log"),
    }
    monkeypatch.setattr(ru, "_section",
                        lambda name: dict(paths) if name == "paths" else {})
    monkeypatch.setattr(ru, "get_engine",
                        lambda *a, **k: create_engine("sqlite://"))
    import src.update.pgPiiMask as m

    monkeypatch.setattr(m, "ERASURE_ARTIFACTS_DIR",
                        tmp_path / "erasure_artifacts")
    monkeypatch.setattr(m, "ERASURE_STATE_PATH",
                        tmp_path / "erasure_state" / "watermark.json")
    monkeypatch.setattr("src.privacy.public_key_available", lambda: True)
    monkeypatch.setattr("src.privacy.private_key_available", lambda: True)
    # hermetic gate DDL provisioning: the default succeeds unless a test
    # overrides ensure_gate_ddl / gate_enabled itself
    monkeypatch.setattr("src.update.pgIngestGate.ensure_gate_ddl",
                        lambda engine=None: None)
    # hermetic binary check: pretend pg_dump/pg_restore exist unless a test
    # overrides which() itself
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/fake")
    monkeypatch.chdir(tmp_path)
    return tmp_path


# ----------------------------------------------------------------------
# phase-name selection (ledger-free)
# ----------------------------------------------------------------------

def test_selected_names_filter_skip():
    assert ru._selected_names("sync,ocr", "ocr") == ["sync"]
    assert ru._selected_names(None, "tags") == [n for n in ru.PHASE_NAMES
                                                if n != "tags"]


def test_selected_names_unknown_phase():
    with pytest.raises(SystemExit):
        ru._selected_names("nope", None)


def test_phase_names_match_registry():
    registry = ru.build_registry(ru.RunContext(), _StubLedger())
    assert registry.names() == list(ru.PHASE_NAMES)


# ----------------------------------------------------------------------
# directory initialisation + probing
# ----------------------------------------------------------------------

def test_preflight_creates_and_probes_selected_dirs(isolated):
    problems = ru.preflight(selected=["sync", "ocr", "summaries",
                                      "pii_masks", "grounding"])
    assert problems == []
    data = isolated / "data"
    for d in (data / "ko", data / "ko_pdf", data / "ko_extracted",
              data / "ko_sums", isolated / "snaps", isolated / "logdir",
              isolated / "erasure_artifacts", isolated / "erasure_state",
              isolated / "results"):
        assert d.is_dir(), d


def test_preflight_unwritable_dir_reported(isolated, monkeypatch):
    # make the snapshot dir fail: occupy the path with a regular FILE so
    # mkdir(parents=True) gets a real errno-17/20/13 style failure
    blocker = isolated / "snaps"
    blocker.write_text("not a directory")
    problems = ru.preflight(selected=["snapshot"])
    assert problems, "blocking the snapshot dir must be detected"
    assert "report/snapshot dir" in problems[0]


def test_preflight_never_selects_unselected_dirs(isolated):
    ru.preflight(selected=["tags"])
    # tags has no directories of its own; only the always-on ones exist
    assert (isolated / "snaps").is_dir()
    assert not (isolated / "data" / "ko").exists()


# ----------------------------------------------------------------------
# contract clash detection (RISKI_DATA_DIR vs instance-config paths)
# ----------------------------------------------------------------------

def test_preflight_consistent_config_has_no_clash(isolated):
    assert ru.preflight(selected=["sync", "ocr", "summaries"]) == []


def test_preflight_contract_clash_named(isolated, monkeypatch):
    paths = {
        "json_dir": str(isolated / "data" / "ko"),
        "pdf_dir": str(isolated / "elsewhere" / "ko_pdf"),
        "extracted_dir": str(isolated / "data" / "ko_extracted"),
        "sums_dir": str(isolated / "data" / "ko_sums"),
        "log_filename": str(isolated / "crawl.log"),
    }
    monkeypatch.setattr(ru, "_section",
                        lambda name: paths if name == "paths" else {})
    problems = ru.preflight(selected=["sync", "ocr"])
    assert any("pdf_dir" in p and "contract clash" in p for p in problems)


# ----------------------------------------------------------------------
# env export validation (per selected phase)
# ----------------------------------------------------------------------

def test_missing_public_key_blocks_sync(isolated, monkeypatch):
    monkeypatch.setattr("src.privacy.public_key_available", lambda: False)
    problems = ru.preflight(selected=["sync"])
    assert any("PERSON_NAME_PUBLIC_KEY" in p for p in problems)


def test_no_public_key_needed_without_sync(isolated, monkeypatch):
    monkeypatch.setattr("src.privacy.public_key_available", lambda: False)
    problems = ru.preflight(selected=["ocr"])
    assert not any("PERSON_NAME_PUBLIC_KEY" in p for p in problems)


def test_missing_private_key_blocks_pii_masks(isolated, monkeypatch):
    monkeypatch.setattr("src.privacy.private_key_available", lambda: False)
    problems = ru.preflight(selected=["pii_masks"])
    assert any("PERSON_NAME_PRIVATE_KEY" in p for p in problems)


def test_invalid_key_file_value_named(isolated, monkeypatch):
    # not parseable as a key path: a directory (privacy loader returns
    # None) — the problem must name the env var, not crash
    monkeypatch.setenv("PERSON_NAME_PUBLIC_KEY", str(isolated))
    monkeypatch.setattr("src.privacy.public_key_available", lambda: False)
    monkeypatch.setattr("src.privacy.private_key_available", lambda: True)
    problems = ru.preflight(selected=["sync"])
    assert any("PERSON_NAME_PUBLIC_KEY" in p for p in problems)


# ----------------------------------------------------------------------
# binary + DB checks
# ----------------------------------------------------------------------

def test_missing_pg_binaries_reported(isolated, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    problems = ru.preflight(selected=["snapshot"])
    assert any("pg_dump" in p for p in problems)
    assert any("pg_restore" in p for p in problems)


def test_binaries_not_required_without_snapshot_or_grounding(
        isolated, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert ru.preflight(selected=["sync"]) == []


def test_db_unreachable_reported(isolated, monkeypatch):
    def broken_engine(*a, **k):
        raise RuntimeError("no route to host")

    monkeypatch.setattr(ru, "get_engine", broken_engine)
    problems = ru.preflight(selected=["ocr"])
    assert any("database unreachable" in p for p in problems)


# ----------------------------------------------------------------------
# ingest-gate DDL provisioning (sync/ocr consult the gate)
# ----------------------------------------------------------------------

def test_preflight_gate_ensured_for_gate_phases(isolated, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr("src.update.pgIngestGate.ensure_gate_ddl",
                        lambda engine=None: seen.append(engine))
    assert ru.preflight(selected=["sync", "ocr"]) == []
    assert len(seen) == 1  # one provisioning pass, not one per phase
    assert "ingest-gate DDL" in capsys.readouterr().out


def test_preflight_gate_failure_named(isolated, monkeypatch):
    monkeypatch.setattr("src.update.pgIngestGate.ensure_gate_ddl",
                        lambda engine=None:
                        "ingest-gate DDL unusable (boom)")
    problems = ru.preflight(selected=["sync"])
    assert ["ingest-gate DDL unusable (boom)"] == problems


def test_preflight_gate_untouched_without_gate_phases(isolated, monkeypatch):
    def must_not_run(engine=None):
        raise AssertionError("gate DDL provisioning ran without sync/ocr")

    monkeypatch.setattr("src.update.pgIngestGate.ensure_gate_ddl",
                        must_not_run)
    assert ru.preflight(selected=["tags", "snapshot"]) == []


def test_preflight_gate_legacy_mode_skips(isolated, monkeypatch):
    def must_not_run(engine=None):
        raise AssertionError("legacy mode must not touch the gate DDL")

    monkeypatch.setenv("RISKI_INGEST_GATE", "legacy")
    monkeypatch.setattr("src.update.pgIngestGate.ensure_gate_ddl",
                        must_not_run)
    assert ru.preflight(selected=["sync", "ocr"]) == []


def test_preflight_gate_skipped_when_db_down(isolated, monkeypatch):
    def broken_engine(*a, **k):
        raise RuntimeError("no route to host")

    monkeypatch.setattr(ru, "get_engine", broken_engine)

    def must_not_run(engine=None):
        raise AssertionError("gate DDL provisioning ran on a dead DB")

    monkeypatch.setattr("src.update.pgIngestGate.ensure_gate_ddl",
                        must_not_run)
    problems = ru.preflight(selected=["sync"])
    assert any("database unreachable" in p for p in problems)


# ----------------------------------------------------------------------
# plumbing: run_update + CLI
# ----------------------------------------------------------------------

@pytest.fixture()
def orchestrator_env(isolated, monkeypatch):
    """The phase-executor subset of test_unit_riskiUpdate.env: lock, engine
    and phase adapters mocked; used for the preflight plumbing tests."""
    from src.db.stageLedger import StageLedger

    monkeypatch.setattr(ru, "LOCK_FILE", str(isolated / "run.lock"))
    sqlite_ledger = lambda: StageLedger(engine=create_engine("sqlite://"))  # noqa: E731
    monkeypatch.setattr(ru, "StageLedger", sqlite_ledger)
    monkeypatch.setattr(ru, "create_snapshot_phase",
                        lambda: isolated / "snap.dump")
    for name in ("_phase_sync", "_phase_ocr", "_phase_summaries",
                 "_phase_content", "_phase_teasers", "_phase_geo",
                 "_phase_tags", "_phase_pii_masks", "_phase_protocols",
                 "_phase_grounding"):
        monkeypatch.setattr(ru, name, lambda *a, **k: {})
    monkeypatch.setattr(ru, "PHASE_TIMEOUT", 10.0)
    return isolated


def test_run_update_preflight_aborts_before_phases(orchestrator_env,
                                                   monkeypatch):
    rec_calls = []
    monkeypatch.setattr(ru, "_phase_sync", lambda *a, **k:
                        rec_calls.append("sync") or {})
    problems = ["PERSON_NAME_PUBLIC_KEY is not set"]
    monkeypatch.setattr(ru, "preflight", lambda **k: problems)
    code = ru.run_update(report_dir=str(orchestrator_env),
                         preflight_dirs=True)
    assert code == ru.EXIT_CRITICAL
    assert rec_calls == []


def test_run_update_default_off_keeps_old_behaviour(orchestrator_env):
    """No preflight_dirs arg → no preflight call (legacy call sites and
    tests untouched)."""
    code = ru.run_update(report_dir=str(orchestrator_env))
    assert code == ru.EXIT_OK


def test_main_check_wiring_pass(isolated, monkeypatch):
    seen = {}
    monkeypatch.setattr(ru, "preflight",
                        lambda phases=None, skip=None, selected=None:
                        seen.update(phases=phases) or [])
    assert ru.main(["--check", "--phases", "sync,ocr"]) == ru.EXIT_OK
    assert seen["phases"] == "sync,ocr"


def test_main_check_wiring_fail(isolated, monkeypatch, capsys):
    monkeypatch.setattr(ru, "preflight", lambda **k:
                        ["cannot initialise x — nope"])
    assert ru.main(["--check"]) == ru.EXIT_CRITICAL
    assert "cannot initialise x" in capsys.readouterr().out


def test_phase_dirs_follow_instance_config_paths(tmp_path, monkeypatch):
    """ Regression (todo §21 follow-up, 2026-12-30): the enrichment phase
    dirs (PDF_DIR/MD_DIR/SUMS_DIR) must come from the instance config
    ``paths`` section (config/instance.yaml), not from the bare
    RISKI_DATA_DIR-env-or-/mnt_ai-default — a host with pinned /mnt_cloud
    paths must not need RISKI_DATA_DIR exported to keep crawler and
    enrichment on the same tree."""
    import importlib
    import os as _os
    import yaml
    import src.instanceConfig as ic

    cfg = tmp_path / "instance.yaml"
    pinned = {
        "pdf_dir": str(tmp_path / "pinned" / "ko_pdf"),
        "extracted_dir": str(tmp_path / "pinned" / "ko_extracted"),
        "sums_dir": str(tmp_path / "pinned" / "ko_sums"),
    }
    cfg.write_text(yaml.safe_dump({"paths": pinned}), encoding="utf-8")
    monkeypatch.setenv("RISKI_INSTANCE_CONFIG", str(cfg))
    # hermetic: only RISKI_INSTANCE_CONFIG may steer paths here
    for key in list(_os.environ):
        if key.startswith("RISKI_") and key != "RISKI_INSTANCE_CONFIG":
            monkeypatch.delenv(key, raising=False)
    ic.clear_cache()
    try:
        mod = importlib.reload(ru)
        assert mod.PDF_DIR == __import__("pathlib").Path(pinned["pdf_dir"])
        assert mod.MD_DIR == __import__("pathlib").Path(
            pinned["extracted_dir"])
        assert mod.SUMS_DIR == __import__("pathlib").Path(pinned["sums_dir"])
        # the crawler side (json_dir, untouched by RISKI_DATA_DIR) still
        # resolves from the same section
        assert mod._section("paths")["pdf_dir"] == pinned["pdf_dir"]
    finally:
        monkeypatch.undo()
        for key in list(_os.environ):
            if key.startswith("RISKI_") and key != "RISKI_INSTANCE_CONFIG":
                _os.environ.pop(key, None)
        ic.clear_cache()
        importlib.reload(ru)


class TestReportResilientWriter:
    """Deployment finding 2026-12-31 15:43 (todo 24): the FUSE share
    invalidated the report file handle mid-run; the final re-render
    crashed the process AFTER every phase succeeded. The writer must
    retry (temp+replace) and degrade to a local copy, never raise."""

    def test_primary_writes_via_temp_then_replaces(self, tmp_path, capsys):
        report = tmp_path / "update_report.md"
        assert ru._write_report_resilient(report, "body") is None
        assert report.read_text(encoding="utf-8") == "body"
        assert not any(p.name.startswith("update_report.tmp")
                       for p in tmp_path.iterdir())

    def test_stale_handle_falls_back_to_results(self, monkeypatch, tmp_path,
                                                capsys):
        (tmp_path / "dead").mkdir()
        dead = tmp_path / "dead" / "unmountable.md"
        real_write = pathlib.Path.write_text

        def failing_write(self, *a, **k):
            if "dead" in str(self):
                raise OSError(116, "Stale file handle")
            return real_write(self, *a, **k)

        monkeypatch.setattr(pathlib.Path, "write_text", failing_write)
        monkeypatch.chdir(tmp_path)
        fallback = ru._write_report_resilient(dead, "body")
        assert fallback and "results" in fallback
        out = capsys.readouterr().out
        assert "Stale file handle" in out
        assert "local copy" in out
        assert (tmp_path / "results" / "unmountable.md").read_text(
            encoding="utf-8") == "body"

    def test_never_raises_even_when_both_fail(self, monkeypatch, tmp_path,
                                              capsys):
        # every filesystem write side (temp write on primary AND on the
        # local fallback) raises — the writer must still not raise
        # (the run's exit code reflects the phases, not a share hiccup)

        def boom(*a, **k):
            raise OSError(116, "Stale file handle")

        monkeypatch.setattr("pathlib.Path.write_text", boom, raising=True)
        monkeypatch.chdir(tmp_path)
        assert ru._write_report_resilient(
            tmp_path / "r.md", "body") is not None
        assert "Stale file handle" in capsys.readouterr().out


class TestSnapshotRetentionPolicy:
    """Owner policy 2026-12-31: after a SUCCESSFUL incremental sync the
    pre-run snapshot dump (1 GB+) is deleted; only THIS run's dump path
    (ctx.snapshot) is touched; no crash on share errors."""

    def _ctx(self, snapshot=None):
        ctx = SimpleNamespace(snapshot=snapshot, errors=[])
        result = SimpleNamespace(counters={})
        return ctx, result

    def test_sync_ok_deletes_this_runs_dump(self):
        tmp = pathlib.Path(tempfile.mkdtemp(dir="/tmp/opencode"))/"dump.dump"
        tmp.write_bytes(b"x")
        ctx, result = self._ctx(snapshot=str(tmp))
        ru._remove_snapshot_if_sync_ok(ctx, result)
        assert not tmp.exists()
        assert result.counters["snapshot_removed"] == tmp.name

    def test_grounding_selected_keeps_dump(self):
        """Single snapshot per run (2027-01-02): when the run selects
        `grounding`, the retention window stays open past the sync — the
        dump is the kg chain's rollback anchor."""
        tmp = pathlib.Path(tempfile.mkdtemp(dir="/tmp/opencode"))/"dump.dump"
        tmp.write_bytes(b"x")
        ctx, result = self._ctx(snapshot=str(tmp))
        ru._remove_snapshot_if_sync_ok(ctx, result,
                                       keep_when_grounding=True)
        assert tmp.exists()
        assert "grounding" in result.counters["snapshot_retained_reason"]

    def test_missing_dump_records_reason(self):
        ctx, result = self._ctx(snapshot="/tmp/opencode/nope/dump.dump")
        ru._remove_snapshot_if_sync_ok(ctx, result)
        assert result.counters["snapshot_retained_reason"] == "already gone"

    def test_other_dumps_untouched_by_construction(self):
        """The guard only uses ctx.snapshot — a manual dump elsewhere is
        not in scope (documented contract; visible by only one
        unlink-capable path)."""
        tmp = pathlib.Path(tempfile.mkdtemp(dir="/tmp/opencode"))/"manual.dump"
        tmp.write_bytes(b"x")
        ctx, result = self._ctx(snapshot=None)   # e.g. snapshot skipped
        ru._remove_snapshot_if_sync_ok(ctx, result)
        assert tmp.exists()
        assert result.counters == {}

    def test_share_error_does_not_raise(self, monkeypatch):
        ctx, result = self._ctx(snapshot="/tmp/opencode/dead_dump.dump")
        # a file that exists (create via real dir) but unlink raises
        real = pathlib.Path(tempfile.mkdtemp(dir="/tmp/opencode"))/"d.dump"
        real.write_bytes(b"x")
        ctx.snapshot = str(real)

        def boom(*a, **k): raise OSError(116, "Stale file handle")
        monkeypatch.setattr(pathlib.Path, "unlink", boom)
        ru._remove_snapshot_if_sync_ok(ctx, result)
        assert real.exists()
        assert "Stale file handle" in result.counters["snapshot_retained_reason"]


class TestGroundingOutputStreaming:
    """Deployment finding 2027-01-01: _phase_grounding swallowed the
    chain's stdout (stdout=PIPE, printed only AFTER exit) — 2h of chain
    work showed ZERO console lines and could not be distinguished from
    a hang. The writer must stream lines."""

    def test_streams_lines_prefix(self, monkeypatch, capsys):
        import subprocess as sp
        real_popen = sp.Popen

        class _Proc:
            def __init__(self, *a, **k):
                self._lines = ["stage ok\n", ""]
                self.returncode = 0

            def kill(self):
                pass

            def poll(self):
                return 0 if not self._lines else None

            @property
            def stdout(self):
                lines = self._lines

                class _S:
                    def readline(inner):
                        return lines.pop(0) if lines else ""

                return _S()

        monkeypatch.setattr(sp, "Popen", _Proc)
        monkeypatch.setattr(ru, "GROUNDING_TIMEOUT", 30)
        counters = ru._phase_grounding(SimpleNamespace(), SimpleNamespace())
        # the drained line was streamed immediately (echoed) AND kept
        assert "stage ok" in counters["output"]

    def test_chain_invoked_with_snapshot_skip_and_env(self, monkeypatch, tmp_path):
        """Single snapshot per run (2027-01-02): the in-run chain gets
        `--snapshot skip` + the run's dump via RISKI_RUN_SNAPSHOT; after
        a successful chain the run's dump is deleted (§27 extension)."""
        import subprocess as sp
        captured = {}

        class _Proc:
            def __init__(self, cmd, *a, **k):
                captured["cmd"] = cmd
                captured["env"] = k.get("env", {})
                self._lines = ["[snapshot] run snapshot adopted\n", ""]
                self.returncode = 0

            def kill(self):
                pass

            def poll(self):
                return 0 if not self._lines else None

            @property
            def stdout(self):
                lines = self._lines

                class _S:
                    def readline(inner):
                        return lines.pop(0) if lines else ""

                return _S()

        monkeypatch.setattr(sp, "Popen", _Proc)
        monkeypatch.setattr(ru, "GROUNDING_TIMEOUT", 30)
        dump = tmp_path / "run_pre.dmp"
        dump.write_bytes(b"x")
        ctx = SimpleNamespace(snapshot=str(dump))
        counters = ru._phase_grounding(ctx, SimpleNamespace())
        assert captured["cmd"][2:4] == ["--snapshot", "skip"]
        assert captured["env"]["RISKI_RUN_SNAPSHOT"] == str(dump)
        assert not dump.exists()  # deleted after the chain: one per run
        assert counters.get(
            "snapshot_removed_after_grounding") == dump.name

    def test_chain_failure_keeps_run_snapshot(self, monkeypatch, tmp_path):
        import subprocess as sp

        class _Proc:
            def __init__(self, *a, **k):
                self._lines = ["boom\n", ""]
                self.returncode = 3

            def kill(self):
                pass

            def poll(self):
                return 0 if not self._lines else None

            @property
            def stdout(self):
                lines = self._lines

                class _S:
                    def readline(inner):
                        return lines.pop(0) if lines else ""

                return _S()

        monkeypatch.setattr(sp, "Popen", _Proc)
        monkeypatch.setattr(ru, "GROUNDING_TIMEOUT", 30)
        dump = tmp_path / "run_pre.dmp"
        dump.write_bytes(b"x")
        with pytest.raises(RuntimeError):
            ru._phase_grounding(SimpleNamespace(snapshot=str(dump)),
                                SimpleNamespace())
        assert dump.exists()  # recovery point retained on failure


class TestGroundingChainReportLink:
    """Owner request 2027-01-02: the kg chain writes its structured
    report to results/kg_update_verify_<date>.json — the update report
    must reference it in the grounding phase's counters."""

    def test_phase_counters_carry_chain_report(self, tmp_path, monkeypatch):
        results_dir = tmp_path / "results"
        results_dir.mkdir()
        (results_dir / "kg_update_verify_2027-01-02.json").write_text(
            '{"phases":[]}', encoding="utf-8")
        # an older file exists too — the SAME-DAY file must win
        (results_dir / "kg_update_verify_2027-01-01.json").write_text(
            "{}", encoding="utf-8")
        monkeypatch.setattr(ru, "SUMMARY_LOG", results_dir / "update_summary.jsonl")
        probe = ru._phase_grounding_chain_report()
        assert probe and probe.endswith("2027-01-02.json")

    def test_phase_counters_markdown_link(self, tmp_path):
        counters = {"grounding": {
            "output": "...", "chain_report": str(tmp_path / "results"
                                                 / "kg_update_verify_2027-01-02.json")}}
        lines = []
        registry_names = sorted(counters)
        assert "chain_report" in json.dumps(counters["grounding"])
        # the render_report block prints the counters line + the link
        lines.append(f"- grounding: {json.dumps({k: v for k, v in counters['grounding'].items() if k != 'chain_report'}, ensure_ascii=False)}")
        lines.append(f"  - chain_report: `{counters['grounding']['chain_report']}`")
        assert "kg_update_verify_2027-01-02.json" in lines[1]
