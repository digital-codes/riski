"""Unit test: grounding phase composition in riskiUpdate (nemotron-import D8).

Registry-level only — the phase body (kgUpdateVerify subprocess) is mocked.
"""

from unittest import mock

import src.riskiUpdate as ru


def _registry(monkeypatch, tmp_path):
    monkeypatch.setattr(ru, "_stage_defs", lambda ledger: {})
    monkeypatch.setattr(ru, "create_snapshot_phase", lambda: tmp_path / "snap.dmp")
    ctx = ru.RunContext()
    return ru.build_registry(ctx, mock.Mock())


def test_grounding_phase_registered_best_effort_after_protocols(monkeypatch, tmp_path):
    reg = _registry(monkeypatch, tmp_path)
    assert "grounding" in reg.names()
    entries = reg._phases
    names = [p["name"] for p in entries]
    assert names.index("grounding") == names.index("protocols") + 1
    g = entries[names.index("grounding")]
    assert g["criticality"] == ru.BEST_EFFORT


def test_grounding_phase_runs_chain_script(monkeypatch, tmp_path):
    reg = _registry(monkeypatch, tmp_path)
    g = reg._phases[[p["name"] for p in reg._phases].index("grounding")]

    called = {}

    class _Done:
        returncode = 0
        stdout = "ok"

    def fake_run(cmd, **kw):
        called["cmd"] = cmd
        return _Done()

    monkeypatch.setattr(ru.subprocess, "run", fake_run)
    out = g["fn"]()
    assert called["cmd"][1].endswith("kgUpdateVerify.py")
    assert out["output"] == "ok"


def test_grounding_phase_surfaces_chain_failure(monkeypatch, tmp_path):
    reg = _registry(monkeypatch, tmp_path)
    g = reg._phases[[p["name"] for p in reg._phases].index("grounding")]

    class _Fail:
        returncode = 3
        stdout = "gate failed"

    monkeypatch.setattr(ru.subprocess, "run", lambda cmd, **kw: _Fail())
    import pytest

    with pytest.raises(RuntimeError, match="kgUpdateVerify exited 3"):
        g["fn"]()
