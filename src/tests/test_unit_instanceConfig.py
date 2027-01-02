"""Unit tests for the instance config loader (src.instanceConfig,
change: instance-agnostic-config)."""

from __future__ import annotations

import pytest
import yaml

import src.instanceConfig as ic
from src.instanceConfig import (
    DEFAULTS,
    _deep_merge,
    _env_overrides,
    clear_cache,
    config_path,
    get_instance_config,
    section,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """No stray RISKI_* overrides and no instance config file: every test
    starts from the pure defaults."""
    for key in list(__import__("os").environ):
        if key.startswith("RISKI_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(ic, "DEFAULT_CONFIG_PATH", "/nonexistent/instance.yaml")
    clear_cache()
    yield
    clear_cache()


class TestDefaults:
    def test_no_config_means_karlsruhe_defaults(self):
        cfg = get_instance_config()
        assert cfg == DEFAULTS
        assert cfg["oparl"]["system_url"] == "https://web2.karlsruhe.de/ris/oparl"  # change: oparl-endpoint-web2
        assert cfg["oparl"]["bodies"] == []
        assert cfg["geo"]["city"] == "Karlsruhe"
        assert cfg["geo"]["map_center"] == [49.0069, 8.4037]
        assert cfg["paths"]["log_filename"] == "ko_update_crawl.log"
        assert cfg["rules"]["haushalt_codes"] is True

    def test_section_helper(self):
        assert section("geo")["map_zoom"] == 12
        assert section("does_not_exist") == {}

    def test_pii_flag_defaults_on(self):
        # change: mask-pii-text — masked mirrors are consumed by default
        assert section("pii")["use_pii_text"] is True

    def test_shipped_example_file_equals_defaults(self):
        """config/instance.yaml.template documents the defaults — it must
        parse to exactly them (parity guard against drift). The LIVE
        config/instance.yaml is deployment-local (git-ignored) and may
        pin whatever the instance needs."""
        import os

        template = "config/instance.yaml.template"
        assert os.path.exists(template)
        with open(template) as f:
            data = yaml.safe_load(f)
        assert data == DEFAULTS

    def test_shipped_file_loads_identically(self, tmp_path, monkeypatch):
        """The template as a deployment starting point: copying it to the
        live config path yields exactly DEFAULTS."""
        import shutil

        target = tmp_path / "instance.yaml"
        shutil.copy("config/instance.yaml.template", target)
        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", str(target))
        clear_cache()
        assert get_instance_config() == DEFAULTS

    def test_live_config_file_is_not_tracked(self):
        """Repos must not ship the live instance configuration — only the
        template is tracked; config/instance.yaml is git-ignored."""
        from pathlib import Path

        assert Path("config/instance.yaml.template").is_file()
        ignore = Path(".gitignore").read_text(encoding="utf-8")
        assert "config/instance.yaml" in ignore


class TestEnvOverride:
    def test_env_wins_over_defaults(self, monkeypatch):
        monkeypatch.setenv("RISKI_OPARL__SYSTEM_URL", "https://oparl.dresden.de/system")
        monkeypatch.setenv("RISKI_GEO__CITY", "München")
        monkeypatch.setenv("RISKI_OPARL__PAGE_LIMIT", "100")
        monkeypatch.setenv("RISKI_RULES__HAUSHALT_CODES", "false")
        cfg = get_instance_config()
        assert cfg["oparl"]["system_url"] == "https://oparl.dresden.de/system"
        assert cfg["geo"]["city"] == "München"
        assert cfg["oparl"]["page_limit"] == 100  # scalar parsed as int
        assert cfg["rules"]["haushalt_codes"] is False

    def test_env_preserves_unset_keys(self, monkeypatch):
        monkeypatch.setenv("RISKI_GEO__CITY", "Dresden")
        cfg = get_instance_config()
        assert cfg["geo"]["map_center"] == [49.0069, 8.4037]
        assert cfg["oparl"]["system_url"] == DEFAULTS["oparl"]["system_url"]

    def test_non_riski_env_ignored(self, monkeypatch):
        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", "/x/y")
        monkeypatch.setenv("OPARL__SYSTEM_URL", "https://evil")
        cfg = get_instance_config()
        # RISKI_INSTANCE_CONFIG only changes the file path (nonexistent →
        # defaults), never becomes a config value
        assert cfg == DEFAULTS


class TestConfigFile:
    def test_file_overrides_defaults(self, tmp_path):
        p = tmp_path / "instance.yaml"
        p.write_text(yaml.safe_dump({"geo": {"city": "Dresden"}}))
        monkey = pytest.MonkeyPatch()
        monkey.setenv("RISKI_INSTANCE_CONFIG", str(p))
        try:
            clear_cache()
            cfg = get_instance_config()
            assert cfg["geo"]["city"] == "Dresden"
            assert cfg["geo"]["map_zoom"] == 12  # untouched default
        finally:
            monkey.undo()
            clear_cache()

    def test_env_beats_file(self, tmp_path, monkeypatch):
        p = tmp_path / "instance.yaml"
        p.write_text(yaml.safe_dump({"geo": {"city": "Dresden"}}))
        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", str(p))
        monkeypatch.setenv("RISKI_GEO__CITY", "Hamburg")
        clear_cache()
        assert get_instance_config()["geo"]["city"] == "Hamburg"

    def test_env_disables_pii_flag(self, monkeypatch):
        # change: mask-pii-text — env kill switch beats the default `true`
        monkeypatch.setenv("RISKI_PII__USE_PII_TEXT", "false")
        assert section("pii")["use_pii_text"] is False

    def test_malformed_file_raises(self, tmp_path):
        p = tmp_path / "instance.yaml"
        p.write_text("- just\n- a\n- list\n")
        monkey = pytest.MonkeyPatch()
        monkey.setenv("RISKI_INSTANCE_CONFIG", str(p))
        try:
            clear_cache()
            with pytest.raises(ValueError, match="mapping"):
                get_instance_config()
        finally:
            monkey.undo()
            clear_cache()


class TestHelpers:
    def test_deep_merge_nested(self):
        out = _deep_merge({"a": {"b": 1, "c": 2}, "d": 3}, {"a": {"b": 9}})
        assert out == {"a": {"b": 9, "c": 2}, "d": 3}

    def test_env_overrides_empty_without_riski_vars(self, monkeypatch):
        assert _env_overrides() == {}

    def test_config_path_from_env(self, monkeypatch):
        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", "/tmp/other.yaml")
        assert config_path() == "/tmp/other.yaml"

    def test_cache_cleared_by_helper(self, monkeypatch):
        monkeypatch.setenv("RISKI_GEO__CITY", "A")
        assert get_instance_config()["geo"]["city"] == "A"
        monkeypatch.setenv("RISKI_GEO__CITY", "B")
        assert get_instance_config()["geo"]["city"] == "A"  # cached
        clear_cache()
        assert get_instance_config()["geo"]["city"] == "B"


class TestDataDirContract:
    """change: update-preflight-dirs (2026-12-28): the coarse
    RISKI_DATA_DIR contract of riskiUpdate/pgIngestGate rewrites the
    paths defaults; precedence env > file > defaults, with the
    fine-grained RISKI_PATHS__* env winning over the coarse var."""

    def test_data_dir_rewrites_path_defaults(self, monkeypatch):
        monkeypatch.setenv("RISKI_DATA_DIR", "/data/riski")
        cfg = get_instance_config()
        assert cfg["paths"]["json_dir"] == "/data/riski/ko"
        assert cfg["paths"]["pdf_dir"] == "/data/riski/ko_pdf"
        assert cfg["paths"]["extracted_dir"] == "/data/riski/ko_extracted"
        assert cfg["paths"]["sums_dir"] == "/data/riski/ko_sums"
        # other path keys untouched
        assert cfg["paths"]["log_filename"] == "ko_update_crawl.log"

    def test_no_data_dir_keeps_karlsruhe_defaults(self):
        assert get_instance_config()["paths"]["json_dir"] == \
            DEFAULTS["paths"]["json_dir"]
        assert get_instance_config()["paths"]["pdf_dir"] == \
            DEFAULTS["paths"]["pdf_dir"]

    def test_defaults_dict_itself_untouched(self, monkeypatch):
        monkeypatch.setenv("RISKI_DATA_DIR", "/data/riski")
        get_instance_config()
        assert DEFAULTS["paths"]["json_dir"] == "/mnt_ai/data/odd26/ris/ko"

    def test_fine_grained_env_beats_data_dir(self, monkeypatch):
        monkeypatch.setenv("RISKI_DATA_DIR", "/data/riski")
        monkeypatch.setenv("RISKI_PATHS__PDF_DIR", "/other/pdf")
        cfg = get_instance_config()
        assert cfg["paths"]["pdf_dir"] == "/other/pdf"
        assert cfg["paths"]["json_dir"] == "/data/riski/ko"

    def test_data_dir_beats_config_file(self, monkeypatch, tmp_path):
        """The deployment failure mode this change fixes: a cloned-config
        file pinning foreign paths — a host exporting only RISKI_DATA_DIR
        must not be quarantined back."""
        monkeypatch.setenv("RISKI_DATA_DIR", "/data/riski")
        p = tmp_path / "instance.yaml"
        p.write_text(yaml.safe_dump({"paths": {"json_dir": "/file/json"}}))
        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", str(p))
        clear_cache()
        cfg = get_instance_config()
        assert cfg["paths"]["json_dir"] == "/data/riski/ko"
        assert cfg["paths"]["pdf_dir"] == "/data/riski/ko_pdf"

    def test_file_without_paths_beats_nothing_odd(self, monkeypatch, tmp_path):
        """A config file that does not touch paths cannot interfere with
        the derivation."""
        monkeypatch.setenv("RISKI_DATA_DIR", "/data/riski")
        p = tmp_path / "instance.yaml"
        p.write_text(yaml.safe_dump({"geo": {"city": "Dresden"}}))
        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", str(p))
        clear_cache()
        cfg = get_instance_config()
        assert cfg["geo"]["city"] == "Dresden"
        assert cfg["paths"]["json_dir"] == "/data/riski/ko"


class TestEnvBeatsPrivate:
    """change: instance-agnostic-config (task 5.3): every private.py
    credential/endpoint is resolvable via environment variable, and the
    environment wins — a second instance needs no edited source file."""

    def test_remote_env_wins_over_private(self, monkeypatch):
        import src.private as pr
        import src.remote as remote

        monkeypatch.setattr(remote, "_pr", pr)
        monkeypatch.setenv("EMBED_BASE_URL", "https://env.example/v1")
        assert remote._get("EMB_URL", "EMBED_BASE_URL") == "https://env.example/v1"

    def test_remote_private_when_no_env(self, monkeypatch):
        import src.private as pr
        import src.remote as remote

        monkeypatch.delenv("EMBED_BASE_URL", raising=False)
        monkeypatch.setattr(remote, "_pr", pr)
        private_value = getattr(pr, "EMB_URL", None)
        if not private_value:
            pytest.skip("private.py has no EMB_URL")
        assert remote._get("EMB_URL", "EMBED_BASE_URL") == private_value

    def test_db_env_wins_over_private(self, monkeypatch):
        import src.db as db

        monkeypatch.setenv("DB_NAME", "riski_dresden")
        assert db._resolve_config()["DB_NAME"] == "riski_dresden"

    def test_db_private_when_no_env(self, monkeypatch):
        import src.db as db
        import src.private as pr

        for key in ("DB_NAME", "DB_USER", "DB_PWD", "DB_HOST", "RO_USER", "RO_PWD"):
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("POSTGRES_URL", "")
        monkeypatch.setenv("POSTGRES_RO_URL", "")
        monkeypatch.setattr(db, "_load_private", lambda: pr)
        cfg = db._resolve_config()
        assert cfg["DB_NAME"] == getattr(pr, "DB_NAME", "riski_agentic")


class TestOllamaPreloadKnobs:
    """change: restart-api-preload-ollama-embed — the restart-time ollama
    embedding warmup knobs resolve through the standard anchoring chain
    (ALIASES rows + shipped-template anchor), never a verbatim default."""

    ANCHORS = {
        "RISKI_OLLAMA_PRELOAD": ("remote", "ollama_preload"),
        "RISKI_OLLAMA_PRELOAD_TIMEOUT": ("remote", "ollama_preload_timeout"),
        "RISKI_OLLAMA_KEEP_ALIVE": ("remote", "ollama_keep_alive"),
    }

    def test_aliases_map_to_the_remote_keys(self):
        for env_name, anchor in self.ANCHORS.items():
            assert ic.config_key_for_env(env_name) == anchor

    def test_template_is_the_defaults_source(self):
        """The shipped template (== DEFAULTS) carries the three new keys."""
        assert DEFAULTS["remote"]["ollama_preload"] is True
        assert DEFAULTS["remote"]["ollama_preload_timeout"] == 120
        assert DEFAULTS["remote"]["ollama_keep_alive"] == "-1"

    def test_helpers_resolve_from_the_anchor(self):
        assert ic.flag("remote", "ollama_preload",
                       env="RISKI_OLLAMA_PRELOAD") is True
        assert ic.setting("remote", "ollama_preload_timeout",
                          env="RISKI_OLLAMA_PRELOAD_TIMEOUT") == 120
        assert ic.setting("remote", "ollama_keep_alive",
                          env="RISKI_OLLAMA_KEEP_ALIVE") == "-1"

    def test_env_alias_beats_file_and_kills_the_switch(self, tmp_path,
                                                       monkeypatch):
        p = tmp_path / "instance.yaml"
        p.write_text(yaml.safe_dump(
            {"remote": {"ollama_preload": False,
                        "ollama_preload_timeout": 30,
                        "ollama_keep_alive": "5m"}}))
        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", str(p))
        clear_cache()
        assert ic.flag("remote", "ollama_preload",
                       env="RISKI_OLLAMA_PRELOAD") is False  # file applies
        assert ic.setting("remote", "ollama_preload_timeout",
                          env="RISKI_OLLAMA_PRELOAD_TIMEOUT") == 30
        assert ic.setting("remote", "ollama_keep_alive",
                          env="RISKI_OLLAMA_KEEP_ALIVE") == "5m"
        monkeypatch.setenv("RISKI_OLLAMA_PRELOAD", "1")
        assert ic.flag("remote", "ollama_preload",
                       env="RISKI_OLLAMA_PRELOAD") is True  # env wins


class TestDefaultsSingleSource:
    """change defaults-single-source-instance-yaml: the shipped template
    is the ONLY defaults carrier; code keeps structural wiring only."""

    def test_defaults_built_from_shipped_template(self):
        import yaml
        shipped = yaml.safe_load(
            open("config/instance.yaml.template", encoding="utf-8"))
        assert ic.DEFAULTS == shipped  # code-side copy gone

    def test_required_manifest_fails_when_key_missing(self):
        broken = ic.copy.deepcopy(ic.DEFAULTS)
        del broken["update"]["grounding_timeout"]
        with pytest.raises(RuntimeError) as exc:
            ic._require_completeness(broken)
        assert "update.grounding_timeout" in str(exc.value)

    def test_required_manifest_fails_on_mapping_leaf(self):
        broken = ic.copy.deepcopy(ic.DEFAULTS)
        broken["update"]["summary_log"] = {"stale": "map"}   # type inversion
        with pytest.raises(RuntimeError) as exc:
            ic._require_completeness(broken)
        assert "update.summary_log" in str(exc.value)

    def test_missing_shipped_file_fails_named(self, monkeypatch, tmp_path):
        with pytest.raises(RuntimeError) as exc:
            ic._require_completeness({})
        assert "no defaults available" in str(exc.value)
