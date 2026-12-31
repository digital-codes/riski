"""Unit tests for the config-anchored environment defaults (change:
config-anchored-env-defaults): flag()/setting() resolution (env > config
file > DEFAULTS anchor), legacy alias table, shipped-yaml parity of the
new sections, and the verbatim `os.getenv` literal-default guard."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

import src.instanceConfig as ic

pytestmark = pytest.mark.unit


@pytest.fixture()
def isolated_config(monkeypatch, tmp_path):
    """Point RISKI_INSTANCE_CONFIG at an empty temp yaml: resolution runs
    env > (empty file → all DEFAULTS) without touching the repo config."""
    cfg = tmp_path / "instance.yaml"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("RISKI_INSTANCE_CONFIG", str(cfg))
    ic.clear_cache()
    yield cfg
    ic.clear_cache()


class TestFlagSettingResolution:
    def test_defaults_anchor_when_nothing_set(self, monkeypatch, isolated_config):
        monkeypatch.delenv("REMOTE_LLM_LOG", raising=False)
        monkeypatch.delenv("RISKI_GROUNDING_TIMEOUT", raising=False)
        assert ic.flag("remote", "llm_log", env="REMOTE_LLM_LOG") is True
        assert ic.setting(
            "update", "grounding_timeout", env="RISKI_GROUNDING_TIMEOUT",
            cast=float) == 10800.0

    def test_env_wins_over_default(self, monkeypatch, isolated_config):
        monkeypatch.setenv("REMOTE_LLM_LOG", "0")
        monkeypatch.setenv("RISKI_GROUNDING_TIMEOUT", "99")
        assert ic.flag("remote", "llm_log", env="REMOTE_LLM_LOG") is False
        assert ic.setting(
            "update", "grounding_timeout", env="RISKI_GROUNDING_TIMEOUT",
            cast=float) == 99.0

    def test_config_file_value_applies_when_env_unset(
            self, monkeypatch, isolated_config):
        monkeypatch.delenv("REMOTE_LLM_LOG", raising=False)
        monkeypatch.delenv("RISKI_STORY_DI_MODEL", raising=False)
        isolated_config.write_text(
            "remote:\n  llm_log: false\n"
            "stories:\n  di_model: my/local-model\n", encoding="utf-8")
        ic.clear_cache()
        assert ic.flag("remote", "llm_log", env="REMOTE_LLM_LOG") is False
        assert ic.setting(
            "stories", "di_model", env="RISKI_STORY_DI_MODEL") == "my/local-model"

    def test_truthy_off_parsing_matches_call_sites(self, monkeypatch, isolated_config):
        for raw, expected in (("1", True), ("true", True), ("YES", True),
                              ("", True), ("0", False), ("false", False),
                              ("No", False), ("off", False), ("garbage", True)):
            monkeypatch.setenv("REMOTE_LLM_LOG", raw)
            assert ic.flag("remote", "llm_log", env="REMOTE_LLM_LOG") is expected, raw

    def test_cast_raises_on_garbage_like_before(self, monkeypatch, isolated_config):
        monkeypatch.setenv("RISKI_PHASE_TIMEOUT", "not-a-number")
        with pytest.raises(ValueError):
            ic.setting("update", "phase_timeout",
                       env="RISKI_PHASE_TIMEOUT", cast=float)

    def test_env_alt_chain(self, monkeypatch, isolated_config):
        monkeypatch.delenv("EMB_DIM", raising=False)
        monkeypatch.setenv("EMBED_DIM", "768")
        assert ic.setting("remote", "embed_dim",
                          env="EMB_DIM", env_alt=("EMBED_DIM",),
                          cast=int) == 768

    def test_alias_table_maps_every_legacy_name(self):
        for env_name, target in ic.ALIASES.items():
            anchors = ic._alias_anchors(env_name)
            assert anchors, env_name
            section_name, key = anchors[0]
            assert section_name in ic.DEFAULTS, env_name
            assert key in ic.DEFAULTS[section_name], env_name
            first = ic.config_key_for_env(env_name)
            assert first == (section_name, key)

    def test_gate_fraction_env_has_two_anchors(self):
        """One env, two historical effective defaults (drift check 0.01,
        crawl-side inline pass 0.0) — setting the env overrides both."""
        anchors = ic._alias_anchors("RISKI_GATE_VERIFY_FRACTION")
        assert anchors == [("update", "gate_verify_fraction"),
                           ("update", "gate_verify_fraction_crawl")]

    def test_repos_yaml_mirrors_defaults(self):
        shipped = yaml.safe_load(open("config/instance.yaml.template",
                                      encoding="utf-8"))
        for section_name in ("remote", "telemetry", "update", "stories"):
            assert shipped.get(section_name) == ic.DEFAULTS[section_name], section_name


class TestVerbatimEnvDefaultGuard:
    """The spec rule as a test: module code (src/ + scripts/, tests
    excluded) must not carry verbatim os.getenv literal defaults outside
    the bootstrap allowlist."""

    GUARD_RE = re.compile(
        r"(?:getenv|environ\.get)\(\s*['\"]([A-Za-z_][A-Za-z_0-9]*)['\"]\s*,\s*"
        r"('[^']*'|\"[^\"]*\"|[^)'\s][^)]*)")


    def _sites(self):
        for root in (Path("src"), Path("scripts")):
            for path in sorted(root.rglob("*.py")):
                if any(part.startswith("test") or part == "__pycache__"
                       for part in path.parts):
                    continue
                for no, line in enumerate(
                        path.read_text(encoding="utf-8").splitlines(), 1):
                    for match in self.GUARD_RE.finditer(line):
                        yield path, no, match.group(1), match.group(2).strip()

    def test_no_verbatim_env_defaults_outside_allowlist(self):
        offenders = []
        for path, no, name, default in self._sites():
            if name in ic.ALLOWED_ENV_BOOTSTRAP:
                continue
            if default in ('""', "''", "None", ""):
                continue          # absence sentinels carry no default value
            offenders.append(f"{path}:{no}: getenv({name!r}, {default})")
        assert not offenders, (
            "verbatim env defaults must move to instanceConfig.DEFAULTS "
            "(ALIASES) — offenders:\n" + "\n".join(offenders))

    def test_guard_bites_on_synthetic_offender(self, tmp_path):
        scratch = tmp_path / "protected_src"
        (scratch / "sub").mkdir(parents=True)
        (scratch / "sub" / "mod.py").write_text(
            'import os\nX = os.getenv("RISKI_SOME_KNOB", "1")\n',
            encoding="utf-8")
        offenders = []
        for path in sorted(scratch.rglob("*.py")):
            for no, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), 1):
                for match in self.GUARD_RE.finditer(line):
                    if match.group(1) not in ic.ALLOWED_ENV_BOOTSTRAP:
                        offenders.append((path, no))
        assert offenders          # the guard would flag a new verbatim site


class TestPathLiteralGuard:
    """Owner rule (2026-12-31): module code must not carry hard-coded
    HOST paths (/mnt_ai…, /home/agent…, /home/okl…). Everything
    location-specific lives in instanceConfig DEFAULTS (mirrored by
    config/instance.yaml.template) or the 3.12/3.11 freeze files. The
    earlier config-anchored sweep only watched os.getenv defaults —
    plain constants (DEFAULT_NEWSLETTER_DIR) and sys.path bootstraps
    slipped through (todo 25)."""

    ALLOWED: set[str] = set()   # the anchor ITSELF derives from the
    # shipped template now — no code file may carry a host path literal

    PATH_RE = re.compile(
        r"['\"](/mnt_ai|/home/agent|/home/okl)[^'\"]*['\"]")

    def test_no_host_path_literals_outside_the_anchor(self):
        offenders = []
        for root in (Path("src"), Path("scripts")):
            for path in sorted(root.rglob("*.py")):
                rel = str(path)
                if "/tests/" in rel or "__pycache__" in rel:
                    continue
                if rel in self.ALLOWED:
                    continue
                for i, line in enumerate(
                        path.read_text(encoding="utf-8").splitlines(), 1):
                    if self.PATH_RE.search(line):
                        offenders.append(f"{rel}:{i}: {line.strip()}")
        assert not offenders, (
            "hard-coded host paths in module code — anchor them in "
            "instanceConfig DEFAULTS:/ the config template "
            f"(offenders: {offenders})")
