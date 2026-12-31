"""Unit tests for src.oparlUpdate – HTTP stubbed, filesystem via tmp_path."""

import json

import pytest
import requests

from src.update import oparlUpdate as ou
# ---------------------------------------------------------------------------
# URL fixing
# ---------------------------------------------------------------------------



# change: oparl-endpoint-web2 — web1 "/ris prefix restore" is a LEGACY
# rewrite rule; the mechanism (not the default) is what tests here cover.
_WEB1_RULE = [{"pattern": r"(https?://web1\.karlsruhe\.de)(?!/ris(/|$))",
               "replacement": r"\1/ris"}]


class TestFixKarlsruheUrl:
    def test_inserts_ris_segment(self):
        # legacy web1 mechanism test (when a config re-adds the rule)
        url = "https://web1.karlsruhe.de/oparl/bodies"
        fixed = ou.rewrite_url(url, rules=_WEB1_RULE)
        assert fixed == "https://web1.karlsruhe.de/ris/oparl/bodies"

    def test_leaves_correct_url_untouched(self):
        url = "https://web2.karlsruhe.de/ris/oparl/bodies"
        assert ou.fix_karlsruhe_url(url) == url

    def test_leaves_foreign_hosts_untouched(self):
        url = "https://schema.oparl.org/1.1/Meeting"
        assert ou.fix_karlsruhe_url(url) == url

    def test_web2_needs_no_ris_restore(self):
        # change: oparl-endpoint-web2 — with the empty default rule list
        # web2 URLs pass through unchanged
        assert ou.rewrite_url("https://web2.karlsruhe.de/ris/oparl/bodies",
                              rules=[]) == "https://web2.karlsruhe.de/ris/oparl/bodies"


class TestUrlRewrites:
    """Instance-configured URL rewrites (change: instance-agnostic-config):
    change: oparl-endpoint-web2 — the DEFAULT rule list is empty (web2
    serves proper /ris/oparl paths); the web1 insert rule stays as a
    legacy-mechanism test
    the Karlsruhe default reproduces fix_karlsruhe_url; an empty rule list
    disables rewriting."""

    def test_empty_rules_disable_rewriting(self):
        url = "https://web1.karlsruhe.de/oparl/bodies"
        assert ou.rewrite_url(url, rules=[]) == url

    def test_empty_default_and_legacy_config_rule(self, monkeypatch):
        # change: oparl-endpoint-web2 — the DEFAULT rule list is empty
        # (web2 needs no /ris restore); the web1 rule is instance-config
        import src.instanceConfig as ic

        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", "/nonexistent")
        ic.clear_cache()
        try:
            url = "https://web2.karlsruhe.de/ris/oparl/bodies"
            assert ou.rewrite_url(url) == url          # default: pass-through
            assert ou.rewrite_url(
                "https://web2.karlsruhe.de/ris/oparl/bodies") == \
                "https://web2.karlsruhe.de/ris/oparl/bodies"
            assert ou.rewrite_url("https://example.org/x") == "https://example.org/x"
            # a config-provided web1 rule still works (second instance /
            # rollback: RISKI_OPARL__SYSTEM_URL back to web1 + this rule)
            assert ou.rewrite_url(
                "https://web1.karlsruhe.de/oparl/bodies", rules=_WEB1_RULE) == \
                "https://web1.karlsruhe.de/ris/oparl/bodies"
        finally:
            ic.clear_cache()

    def test_custom_rule_set(self):
        rules = [{"pattern": r"http://old\.example", "replacement": "https://new.example"}]
        assert ou.rewrite_url(
            "http://old.example/a", rules=rules) == "https://new.example/a"

    def test_invalid_rules_skipped(self):
        url = "https://x.example/a"
        assert ou.rewrite_url(
            url, rules=[{"nope": 1}, {"pattern": "([", "replacement": "x"}]) == url


class TestBodyEnumeration:
    """Bodies come from the system's bodies collection, never a hardcoded
    ID (change: instance-agnostic-config)."""

    def _bodies_page(self, ids, next_url=None):
        data = {"data": [{"id": f"https://x/oparl/bodies/{i}"} for i in ids]}
        if next_url:
            data["next"] = next_url
        return _json_response(data)

    def test_enumerates_from_bodies_collection(self, monkeypatch):
        requested = []

        def fake_get(url, timeout=None):
            requested.append(url)
            if "page=2" in url:
                return self._bodies_page(["0002"])
            return self._bodies_page(["0001"], next_url="https://x/oparl/bodies?page=2")

        monkeypatch.setattr(ou.requests, "get", fake_get)
        assert ou.resolve_body_ids("https://x/oparl") == ["0001", "0002"]
        assert any(u.startswith("https://x/oparl/bodies?") for u in requested)

    def test_bodies_link_from_system_object(self, monkeypatch):
        """Spec-conformant root (the system URL itself, e.g. Dresden):
        the bodies collection URL comes from the system object's
        ``bodies`` link, not from {root}/bodies."""
        requested = []

        def fake_get(url, timeout=None):
            requested.append(url)
            if url.startswith("https://oparl.example/system"):
                return _json_response({"id": url, "bodies": "http://oparl.example/bodies"})
            if "bodies?" in url or url.endswith("/bodies"):
                return self._bodies_page(["0042"])
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        assert ou.resolve_body_ids("https://oparl.example/system") == ["0042"]
        assert any(u.startswith("http://oparl.example/bodies?") for u in requested)
        assert not any("oparl.example/system/bodies" in u for u in requested)

    def test_singular_body_link_accepted(self, monkeypatch):
        """Non-conformant backends (Dresden/SOMACOS) advertise the bodies
        collection under the singular ``body`` key."""
        monkeypatch.setattr(
            ou.requests, "get",
            lambda url, timeout=None: _json_response(
                {"id": url, "body": "http://oparl.example/bodies"})
            if url.startswith("https://oparl.example/system")
            else self._bodies_page(["0001"]))
        assert ou.resolve_body_ids("https://oparl.example/system") == ["0001"]

    def test_system_fetch_failure_falls_back(self, monkeypatch):
        def fake_get(url, timeout=None):
            if url.startswith("https://x/oparl/system"):
                raise requests.ConnectionError("no system object")
            return self._bodies_page(["0001"])

        monkeypatch.setattr(ou.requests, "get", fake_get)
        assert ou.resolve_body_ids("https://x/oparl") == ["0001"]

    def test_configured_subset_filters(self, monkeypatch):
        import src.instanceConfig as ic

        monkeypatch.setenv("RISKI_OPARL__BODIES", '["0001"]')
        ic.clear_cache()
        try:
            monkeypatch.setattr(
                ou.requests, "get",
                lambda url, timeout=None: self._bodies_page(["0001", "0002"]))
            assert ou.resolve_body_ids("https://x/oparl") == ["0001"]
        finally:
            ic.clear_cache()

    def test_aborts_when_no_bodies(self, monkeypatch):
        monkeypatch.setattr(
            ou.requests, "get",
            lambda url, timeout=None: _json_response({"data": [], "links": {}}))
        with pytest.raises(RuntimeError, match="no OParl bodies"):
            ou.resolve_body_ids("https://x/oparl")

    def test_aborts_when_configured_subset_missing(self, monkeypatch):
        import src.instanceConfig as ic

        monkeypatch.setenv("RISKI_OPARL__BODIES", '["0099"]')
        ic.clear_cache()
        try:
            monkeypatch.setattr(
                ou.requests, "get",
                lambda url, timeout=None: self._bodies_page(["0001"]))
            with pytest.raises(RuntimeError, match="not among"):
                ou.resolve_body_ids("https://x/oparl")
        finally:
            ic.clear_cache()

    def test_crawl_targets_enumerated_bodies(self, crawl_env, monkeypatch):
        """The crawl queue builds per-body collection URLs from the
        enumerated IDs (Dresden-style zero-padded IDs must not be
        constructed)."""
        requested, _ = crawl_env
        monkeypatch.setattr(ou, "resolve_body_ids",
                            lambda root_url: ["0042", "0043"])

        def fake_get(url, timeout=None):
            requested.append(url)
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z",
                       recorder=_FakeRecorder())
        assert any("/bodies/0042/papers?" in u for u in requested)
        assert any("/bodies/0043/papers?" in u for u in requested)
        assert not any("/bodies/0001/" in u for u in requested)

    def test_fixes_urls_recursively_in_data(self):
        data = {
            "links": ["https://web1.karlsruhe.de/oparl/a", "https://other.example/x"],
            "nested": {"next": "https://web1.karlsruhe.de/oparl/b"},
        }
        rule = {"pattern": r"(https?://web1\.karlsruhe\.de)(?!/ris(/|$))",
                "replacement": r"\1/ris"}
        ou.fix_urls_in_data(data, rules=_WEB1_RULE)
        assert data["links"][0] == "https://web1.karlsruhe.de/ris/oparl/a"
        assert data["links"][1] == "https://other.example/x"
        assert data["nested"]["next"] == "https://web1.karlsruhe.de/ris/oparl/b"
        # defaults: rewrite_url applies no web1 rewrite anymore
        untouched = {"links": ["https://web1.karlsruhe.de/oparl/a"]}
        ou.fix_urls_in_data(untouched)
        assert untouched["links"][0] == "https://web1.karlsruhe.de/oparl/a"


# ---------------------------------------------------------------------------
# Filename helpers
# ---------------------------------------------------------------------------


class TestFilenames:
    def test_sanitize_filename(self):
        assert ou.sanitize_filename("a b/c$d.pdf") == "a_b_c_d.pdf"

    def test_hash_filename(self):
        name = ou.hash_filename_from_url("https://x/y")
        assert name.endswith(".json") and len(name) == 32 + 5

    def test_descriptive_filename(self):
        data = {
            "id": "https://web2.karlsruhe.de/ris/oparl/bodies/0001/meetings/1234",
            "type": "https://schema.oparl.org/1.1/Meeting",
            "date": "2024-07-23T18:00:00",
        }
        name = ou.generate_descriptive_filename(data, "https://fallback")
        assert name == "Meeting_2024-07-23_1234.json"

    def test_fallback_for_non_dict(self):
        name = ou.generate_descriptive_filename([1, 2], "https://fallback")
        assert name.endswith(".json")


# ---------------------------------------------------------------------------
# Run-state bookkeeping (no file-based state; tracking table is the only source)
# ---------------------------------------------------------------------------


class TestRunState:
    def test_no_file_based_state_exists(self):
        """last_run.txt support must be fully removed from the crawler."""
        assert not hasattr(ou, "load_last_run")
        assert not hasattr(ou, "save_last_run")
        assert not hasattr(ou, "LAST_RUN_FILE")

    def test_get_resource_timestamp_fields(self):
        assert ou.get_resource_timestamp({"modified": "2024-01-02T03:04:05Z"}).year == 2024
        assert ou.get_resource_timestamp({"date": "2024-05-06"}).month == 5
        assert ou.get_resource_timestamp([]) is not None  # list fallback

    def test_should_save_newer_wins(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ou, "OUTPUT_FOLDER", str(tmp_path))
        # constant 'date' keeps the descriptive filename stable across versions
        base = {"id": "https://x/1", "type": "https://schema.oparl.org/1.1/Meeting",
                "date": "2024-07-23T18:00:00"}
        data = dict(base, modified="2025-01-01T00:00:00Z")
        assert ou.should_save(data, "https://x/1") is True
        ou.save_json(data, "https://x/1")
        older = dict(base, modified="2024-01-01T00:00:00Z")
        assert ou.should_save(older, "https://x/1") is False
        newer = dict(base, modified="2026-01-01T00:00:00Z")
        assert ou.should_save(newer, "https://x/1") is True


class _FakeRecorder:
    """Minimal recorder capturing all interactions (no DB)."""

    def __init__(self):
        self.started = None
        self.end_state = None
        self.finished = None
        self.items = []
        self.errors = 0
        self.full_fetches = []
        self.available = True

    def start(self, baseline):
        self.started = baseline

    def record_item(self, element_type, oparl_id, oparl_key=None, status="modified"):
        self.items.append({
            "element_type": element_type,
            "oparl_id": oparl_id,
            "oparl_key": oparl_key,
            "status": status,
        })

    def record_error(self):
        self.errors += 1

    def record_full_fetch(self, element_type):
        self.full_fetches.append(element_type)

    def set_end_state(self, state):
        self.end_state = state

    def finish(self, success=True):
        self.finished = success


@pytest.fixture()
def crawl_env(tmp_path, monkeypatch):
    """Shared crawl environment: output folders in tmp_path, no politeness
    sleep, and a stubbed body enumeration (the real enumeration has its
    own tests below). The stubbed system has one body "0001" — the
    Karlsruhe-style ID, so existing URL assertions stay valid."""
    import src.instanceConfig as ic

    monkeypatch.setattr(ou, "OUTPUT_FOLDER", str(tmp_path / "json"))
    monkeypatch.setattr(ou, "OUTPUT_PDF_FOLDER", str(tmp_path / "pdf"))
    monkeypatch.setenv("RISKI_OPARL__REQUEST_DELAY", "0")
    ic.clear_cache()
    monkeypatch.setattr(ou, "resolve_body_ids", lambda root_url: ["0001"])
    # default: legacy folder semantics — gate tests opt in explicitly so
    # unit tests never consult the live database
    monkeypatch.setenv("RISKI_INGEST_GATE", "legacy")
    requested = []
    yield requested, tmp_path
    ic.clear_cache()


class TestCrawlIncremental:
    def test_first_run_crawls_and_records_state(self, crawl_env, monkeypatch, tmp_path):
        requested, _ = crawl_env
        recorder = _FakeRecorder()
        body = {"id": "https://x/body/1", "type": "https://schema.oparl.org/1.1/Body",
                "modified": "2026-10-23T10:00:00Z"}

        def fake_get(url, timeout=None):
            requested.append(url)
            if "bodies/0001" in url and "consultations" in url:
                return _json_response({"data": [], "links": {}})
            if url.endswith("bodies/0001") or "createdSince" in url:
                return _json_response({"data": [body], "links": {}})
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        # run recorded: baseline, end state, success
        assert recorder.started == "2026-10-01T00:00:00Z"
        assert recorder.end_state is not None and recorder.end_state != "2026-10-01T00:00:00"
        # end state advanced past the baseline (list-only pages fall back to
        # utcnow(), so compare relatively instead of a hardcoded date)
        assert recorder.end_state[:10] > "2026-10-01"
        assert recorder.finished is True
        # the createdSince parameter contained the initial baseline
        assert any("created_since=2026-10-01T00%3A00%3A00Z" in u for u in requested)
        # collection response was saved (body arrives inside the wrapper)
        saved = list((tmp_path / "json").iterdir())
        assert saved
        assert all(f.suffix == ".json" for f in saved)

    def test_second_run_uses_end_state_as_baseline(self, crawl_env, monkeypatch):
        requested, _ = crawl_env
        recorder = _FakeRecorder()
        recorder.end_state = "2026-10-20T00:00:00"

        def fake_get(url, timeout=None):
            requested.append(url)
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", recorder.end_state, recorder=recorder)
        # the incremental query uses the tracked end state, not the epoch
        assert any("created_since=2026-10-20T00%3A00%3A00" in u for u in requested)
        assert not any("1970" in u for u in requested)

    def test_epoch_baseline_fetches_everything(self, crawl_env, monkeypatch):
        """With no tracked state the baseline is the epoch (fetch everything)."""
        from src.update.oparlRunLog import resolve_baseline

        requested, _ = crawl_env

        class NoRows:
            """Engine whose baseline query finds no rows."""

            def connect(self):
                raise RuntimeError("no rows")

        baseline, source = resolve_baseline(engine=NoRows())
        assert source == "epoch"
        assert baseline.startswith("1970-01-01")
        # the crawl receives the epoch baseline -> createdSince contains it
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", baseline, recorder=recorder)
        assert any("created_since=1970-01-01T00%3A00%3A00Z" in u for u in requested)
        assert recorder.started == baseline

    def test_network_error_does_not_crash_crawl(self, crawl_env, monkeypatch):
        requested, _ = crawl_env

        def fake_get(url, timeout=None):
            requested.append(url)
            if "bodies/0001" in url and "papers" in url:
                raise requests.ConnectionError("down")
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z")  # must not raise
        assert requested  # it still tried

    def test_failed_fetch_recorded_as_error(self, crawl_env, monkeypatch):
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            raise requests.ConnectionError("down")

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        # state stays at the baseline (no newer timestamps were seen) and the
        # fetch failures are visible in the run record
        assert recorder.end_state == "2026-10-01T00:00:00"
        assert recorder.errors > 0
        assert recorder.finished is True

    def test_process_resource_records_new_vs_modified(self, crawl_env, monkeypatch, tmp_path):
        _, tmp_path = crawl_env
        recorder = _FakeRecorder()
        base = {"id": "https://x/meetings/7", "type": "https://schema.oparl.org/1.1/Meeting",
                "name": "Rat", "date": "2024-07-23T18:00:00",
                "modified": "2025-01-01T00:00:00Z"}

        # first save: file does not exist -> 'new'
        ou.process_resource(base, "https://x/meetings/7", recorder=recorder)
        assert recorder.items == [{
            "element_type": "Meeting",
            "oparl_id": "https://x/meetings/7",
            "oparl_key": "7",
            "status": "new",
        }]

        # unchanged resource: skipped, not recorded
        ou.process_resource(base, "https://x/meetings/7", recorder=recorder)
        assert len(recorder.items) == 1

        # newer version replaces the stored copy -> 'modified'
        newer = dict(base, modified="2026-01-01T00:00:00Z")
        ou.process_resource(newer, "https://x/meetings/7", recorder=recorder)
        assert len(recorder.items) == 2
        assert recorder.items[1]["status"] == "modified"

    def test_mixed_offset_timestamps_do_not_raise(self, crawl_env, monkeypatch):
        """Resources with '+02:00' offsets must not break baseline comparison
        against the naive epoch baseline (pre-existing bug, now fixed)."""
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            return _json_response({
                "data": [],
                "links": {},
                "modified": "2026-10-23T10:00:00+02:00",
            })

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "1970-01-01T00:00:00Z", recorder=recorder)
        # end state advanced past the epoch despite the mixed offsets
        assert recorder.end_state.startswith("2026-10-23")

    def test_offset_aware_baseline_mixed_offsets_do_not_raise(self, crawl_env, monkeypatch):
        """A baseline with a numeric offset (as stored in the tracking table,
        e.g. '2026-02-19T00:00:00+01:00') must not crash timestamp extraction
        when resources carry 'Z' timestamps (found in the first real sync run)."""
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            return _json_response({
                "data": [],
                "links": {},
                "modified": "2026-10-24T08:00:00Z",
            })

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-02-19T00:00:00+01:00", recorder=recorder)
        assert recorder.end_state.startswith("2026-10-24")


class TestCollectionFiltering:
    """Tasks 1.1/1.2: timestamp filter on every collection, with fallback.

    Capability detection is per-page: an honouring filter cannot return
    items older than the baseline; a violating page triggers the fallback
    chain modified_since -> created_since -> full fetch.
    """

    def test_every_collection_requested_with_modified_since(self, crawl_env, monkeypatch):
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        for collection in ou.COLLECTIONS:
            assert any(
                f"/bodies/0001/{collection}?modified_since=2026-10-01T00%3A00%3A00Z" in u
                and "limit=1000" in u
                for u in requested
            ), f"{collection} was not requested with modified_since"

    def test_page_filter_ok(self):
        baseline = ou.iso_to_dt("2026-10-01T00:00:00Z")
        ok = {"data": [{"id": "https://x/1", "modified": "2026-10-05T00:00:00Z"}]}
        bad = {"data": [{"id": "https://x/1", "modified": "2026-01-01T00:00:00Z"}]}
        assert ou._page_filter_ok(ok, baseline, "modified_since") is True
        assert ou._page_filter_ok(bad, baseline, "modified_since") is False
        # created_since compares the 'created' field
        ok_created = {"data": [{"id": "https://x/1", "created": "2026-10-05T00:00:00Z"}]}
        assert ou._page_filter_ok(ok_created, baseline, "created_since") is True
        # items without the timestamp field do not decide the check
        assert ou._page_filter_ok({"data": [{"id": "https://x/1"}]}, baseline, "modified_since") is True
        assert ou._page_filter_ok({"data": []}, baseline, "modified_since") is True

    def test_fallback_to_created_since_on_violating_page(self, crawl_env, monkeypatch):
        """Page 1 is honoured-looking (newest first); the violating page
        (older item) switches the collection to created_since."""
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            if "modified_since" in url and "papers" in url and "page=" not in url:
                return _json_response({
                    "data": [{"id": "https://x/papers/1",
                              "type": "https://schema.oparl.org/1.1/Paper",
                              "modified": "2026-10-20T10:00:00Z"}],
                    "links": {"next": "https://x/oparl/bodies/0001/papers?modified_since=X&page=2"},
                })
            if "modified_since" in url and "papers" in url:
                # violating pagination page (found against the live API with
                # the camelCase parameter)
                return _json_response({
                    "data": [{"id": "https://x/papers/2",
                              "type": "https://schema.oparl.org/1.1/Paper",
                              "modified": "2026-01-01T00:00:00Z"}],
                    "links": {}})
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        # re-fetched the collection with created_since
        assert any("/papers?created_since=" in u for u in requested)
        # no full fetch: created_since pages are all valid
        assert recorder.full_fetches == []

    def test_fallback_to_full_fetch_when_all_filters_violated(self, crawl_env, monkeypatch):
        """Both parameters violate -> full fetch, recorded for the run."""
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            if "papers" in url and ("modified_since" in url or "created_since" in url) \
                    and "page=" not in url:
                # first page already contains an older item -> filter ignored
                # (violates both the modified and the created field)
                return _json_response({
                    "data": [{"id": "https://x/papers/1",
                              "type": "https://schema.oparl.org/1.1/Paper",
                              "modified": "2020-01-01T00:00:00Z",
                              "created": "2020-01-01T00:00:00Z"}],
                    "links": {}})
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        # both parameters were tried; the violating page IS the full listing
        # (ignored filters return everything) and is processed as such
        assert any("/papers?modified_since=" in u for u in requested)
        assert any("/papers?created_since=" in u for u in requested)
        assert recorder.full_fetches == ["papers"]

    def test_full_mode_pages_not_revalidated(self, crawl_env, monkeypatch):
        """Once a collection is in full-fetch mode, its pages are processed
        without further validation (the unfiltered listing contains old
        items by design)."""
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            if "papers" in url and "page=" not in url \
                    and ("modified_since" in url or "created_since" in url):
                # violates both parameters -> full fetch; the unfiltered
                # page is processed and its pagination followed
                return _json_response({
                    "data": [{"id": "https://x/papers/1",
                              "type": "https://schema.oparl.org/1.1/Paper",
                              "modified": "2020-01-01T00:00:00Z",
                              "created": "2020-01-01T00:00:00Z"}],
                    "links": {"next": "https://x/oparl/bodies/0001/papers?page=2"},
                })
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        # the full-fetch pagination page was fetched and processed without
        # re-validation (unfiltered listings contain old items by design)
        assert any("papers?page=2" in u for u in requested)
        assert recorder.full_fetches == ["papers"]
        # each filter parameter was tried exactly once for the collection
        modified_fetches = [u for u in requested if "/papers?modified_since=" in u]
        created_fetches = [u for u in requested if "/papers?created_since=" in u]
        assert len(modified_fetches) == 1 and len(created_fetches) == 1

    def test_capability_decided_once_per_collection(self, crawl_env, monkeypatch):
        """Valid pages: each collection is fetched exactly once."""
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        for collection in ou.COLLECTIONS:
            n = sum(1 for u in requested if f"/bodies/0001/{collection}?" in u)
            assert n == 1, f"{collection} was fetched {n} times"

    def test_crawl_without_finalise_leaves_run_open(self, crawl_env, monkeypatch):
        """finalise=False (sync entry point): end_state is set, run NOT finished."""
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z",
                       recorder=recorder, finalise=False)
        assert recorder.end_state is not None
        assert recorder.finished is None


class TestSubLinkPolicy:
    """OParl 1.1 update mechanism: only pagination + PDFs are followed,
    plain resource references are not dereferenced."""

    def test_is_followable(self):
        assert ou._is_followable("https://x/papers?page=2") is True
        assert ou._is_followable("https://x/downloadfiles/a/1.pdf") is True
        assert ou._is_followable("https://x/consultations/38115") is False
        assert ou._is_followable("https://x/meetings/1/agendaitem") is False

    def test_with_limit(self):
        assert ou._with_limit("https://x/papers?modified_since=X") == "https://x/papers?modified_since=X&limit=1000"
        assert ou._with_limit("https://x/papers?page=2") == "https://x/papers?page=2&limit=1000"
        assert ou._with_limit("https://x/papers?limit=50&page=2") == "https://x/papers?limit=50&page=2"
        assert ou._with_limit("https://x/papers") == "https://x/papers?limit=1000"

    def test_references_not_dereferenced(self, crawl_env, monkeypatch):
        """A changed consultation referencing old entities must NOT trigger
        fetches of those references (spec: update = filtered collections)."""
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            if "modified_since" in url and "consultations" in url:
                return _json_response({"data": [{
                    "id": "https://x/consultations/38115",
                    "type": "https://schema.oparl.org/1.1/Consultation",
                    "modified": "2026-10-20T10:00:00Z",
                    "meeting": "https://x/meetings/999",
                    "paper": "https://x/papers/888",
                }], "links": {}})
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        # the referenced (unchanged) resources were NOT fetched
        assert not any("/meetings/999" in u for u in requested)
        assert not any("/papers/888" in u for u in requested)

    def test_pagination_is_followed(self, crawl_env, monkeypatch):
        requested, _ = crawl_env
        recorder = _FakeRecorder()

        def fake_get(url, timeout=None):
            requested.append(url)
            if "papers?modified_since=" in url:
                return _json_response({
                    "data": [{
                        "id": "https://x/papers/1",
                        "type": "https://schema.oparl.org/1.1/Paper",
                        "modified": "2026-10-20T10:00:00Z",
                    }],
                    "links": {"next": "https://x/oparl/bodies/0001/papers?modified_since=X&page=2"},
                })
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        assert any("page=2" in u for u in requested)

    def test_pdf_downloads_are_followed(self, crawl_env, monkeypatch, tmp_path):
        requested, tmp_path = crawl_env
        recorder = _FakeRecorder()
        pdf_calls = []

        class _PdfResponse:
            status_code = 200

            def raise_for_status(self):
                pass

            content = b"%PDF-fake"

        def fake_get(url, timeout=None):
            requested.append(url)
            if url.lower().endswith(".pdf"):
                pdf_calls.append(url)
                return _PdfResponse()
            if "meetings?modified_since=" in url:
                return _json_response({"data": [{
                    "id": "https://x/meetings/1",
                    "type": "https://schema.oparl.org/1.1/Meeting",
                    "modified": "2026-10-20T10:00:00Z",
                    "auxiliaryFile": [{
                        "id": "https://x/files/7",
                        "type": "https://schema.oparl.org/1.1/File",
                        "downloadUrl": "https://x/downloadfiles/a/7.pdf",
                        "modified": "2026-10-20T10:00:00Z",
                    }],
                }], "links": {}})
            return _json_response({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z", recorder=recorder)
        assert any(u.endswith(".pdf") for u in pdf_calls)
        assert (tmp_path / "pdf" / "7.pdf").exists()

    def test_all_entity_types_have_collections(self):
        """Karlsruhe exposes filtered collections for every crawled type."""
        assert set(ou.COLLECTIONS) == {
            "consultations", "papers", "agendaItems", "meetings", "people",
            "files", "memberships", "organizations", "locations",
        }


class _JsonResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _json_response(payload):
    return _JsonResponse(payload)

pytestmark = pytest.mark.unit


class TestIngestGate:
    """db-ingest-gate: download-decision matrix + terminal 404 (D4/D5/D8)."""

    GATE_ROW_FULL = {
        "download_url": "https://x/downloadfiles/a/7.pdf",
        "oparl_key": "https://x/files/7",
        "mdate_class": "past",
        "fully_ingested": True,
        "ingest_done": True,
        "checksum": "d" * 64,
        "blob_verdict": "none",
    }

    def _crawl_one_pdf(self, crawl_env, monkeypatch, index, status=200):
        from src.update import pgIngestGate as gg

        monkeypatch.setenv("RISKI_INGEST_GATE", "gate")
        # isolation: no live DB, no sqlite File table — record/mark stubs
        monkeypatch.setattr(gg, "get_engine",
                            lambda *a, **k: (_ for _ in ()).throw(
                                AssertionError("live engine in unit test")))
        ingest_stamps, missing_marks, blob_verdicts = [], [], []
        monkeypatch.setattr(gg, "record_ingest",
                            lambda key, checksum, engine=None:
                            ingest_stamps.append((key, checksum)))
        monkeypatch.setattr(gg, "mark_missing",
                            lambda key, engine=None: missing_marks.append(key))
        monkeypatch.setattr(gg, "record_blob_verdict",
                            lambda key, checksum, verdict, reason="",
                            engine=None: blob_verdicts.append(
                                (key, checksum, verdict)))

        requested, tmp_path = crawl_env
        monkeypatch.setattr(gg, "load_gate_index", lambda engine=None: dict(index))
        counted = {"fetch": 0}

        class _PdfResponse:
            status_code = status
            headers = {}

            content = b"%PDF-fake-content"

            def raise_for_status(self):
                if status != 200:
                    import requests

                    raise requests.HTTPError(f"{status}")

        def fake_get(url, timeout=None):
            requested.append(url)
            if url.lower().endswith(".pdf"):
                counted["fetch"] += 1
                return _PdfResponse()
            if "meetings?modified_since=" in url:
                return _JsonResponse({"data": [{
                    "id": "https://x/meetings/1",
                    "type": "https://schema.oparl.org/1.1/Meeting",
                    "modified": "2026-10-20T10:00:00Z",
                    "auxiliaryFile": [{
                        "id": "https://x/files/7",
                        "downloadUrl": "https://x/downloadfiles/a/7.pdf",
                    }],
                }], "links": {}})
            return _JsonResponse({"data": [], "links": {}})

        monkeypatch.setattr(ou.requests, "get", fake_get)
        ou.crawl_oparl("https://x/oparl", "2026-10-01T00:00:00Z",
                       recorder=_FakeRecorder())
        counted["stamps"] = ingest_stamps
        counted["missing"] = missing_marks
        counted["blob"] = blob_verdicts
        return counted, tmp_path

    def test_past_fully_ingested_skipped(self, crawl_env, monkeypatch):
        counted, tmp_path = self._crawl_one_pdf(
            crawl_env, monkeypatch,
            {"https://x/downloadfiles/a/7.pdf": dict(self.GATE_ROW_FULL)},
        )
        assert counted["fetch"] == 0  # not even requested
        assert not (tmp_path / "pdf" / "7.pdf").exists()

    def test_timestamp_accelerator_downloads_on_modification(self, crawl_env, monkeypatch):
        from datetime import datetime as _dt

        row = dict(self.GATE_ROW_FULL)
        row["api_modified"] = "2099-01-01T00:00:00+00:00"
        row["ingested_at"] = "2026-01-01T00:00:00+00:00"
        counted, _ = self._crawl_one_pdf(
            crawl_env, monkeypatch,
            {"https://x/downloadfiles/a/7.pdf": row},
        )
        assert counted["fetch"] == 1

    def test_future_checksum_equal_discards(self, crawl_env, monkeypatch):
        import hashlib as _h

        payload = b"%PDF-fake-content"
        row = dict(self.GATE_ROW_FULL)
        row["mdate_class"] = "future"
        row["checksum"] = _h.sha256(payload).hexdigest()
        counted, tmp_path = self._crawl_one_pdf(
            crawl_env, monkeypatch,
            {"https://x/downloadfiles/a/7.pdf": row},
        )
        assert counted["fetch"] == 1
        assert not (tmp_path / "pdf" / "7.pdf").exists()  # discarded

    def test_hash_change_downloads_and_stamps(self, crawl_env, monkeypatch):
        stamped = []
        from src.update import pgIngestGate as gg

        payload = b"%PDF-fake-content"
        row = dict(self.GATE_ROW_FULL)
        row["mdate_class"] = "future"
        row["checksum"] = "e" * 64  # different from payload hash
        counted, tmp_path = self._crawl_one_pdf(
            crawl_env, monkeypatch,
            {"https://x/downloadfiles/a/7.pdf": row},
        )
        assert counted["fetch"] == 1
        assert (tmp_path / "pdf" / "7.pdf").exists()

    def test_404_terminal_on_download_row(self, crawl_env, monkeypatch):
        row = dict(self.GATE_ROW_FULL)
        row["fully_ingested"] = False
        row["ingest_done"] = False
        row["checksum"] = None
        counted, _ = self._crawl_one_pdf(
            crawl_env, monkeypatch,
            {"https://x/downloadfiles/a/7.pdf": row},
            status=404,
        )
        # no checksum → decision 'download' → fetch → 404 → terminal marker
        assert counted["missing"] == ["https://x/files/7"]


class TestResolveFetchWindow:
    """web2 baseline horizon (todo 23, 2026-12-30): timestamp-filtered
    entity collections reject baselines younger than ~7 days with 401;
    the window is validated UPFRONT (probe at the START of the sync) and
    either widened to a clamped superset baseline or terminated with a
    named error — never silently 401-skipped mid-walk."""

    @staticmethod
    def _resp(status_code):
        from types import SimpleNamespace
        return SimpleNamespace(status_code=status_code)

    def test_widens_recent_baseline_after_401_probe(self, monkeypatch):
        probes = []

        def fake_get(url, timeout=None):
            probes.append(url)
            return self._resp(401 if "modified_since=2026-12-28T17" in url
                              else 200)

        monkeypatch.setattr(ou, "_http_get", fake_get)
        eff_start, eff_dt = ou._resolve_fetch_window(
            "https://x/oparl", ["0001"], "2026-12-28T17:10:46",
            horizon_days=8)
        # probe #1 = the tracked baseline, probe #2 = the widened clamp
        assert any("modified_since=2026-12-28T17" in u for u in probes)
        assert any("modified_since=2026-12-2" in u and
                   "modified_since=2026-12-28" not in u for u in probes)
        assert eff_start[:7] == "2026-12" and \
            eff_start != "2026-12-28T17:10:46"

    def test_old_baseline_skips_probing_entirely(self, monkeypatch):
        probes = []

        def fake_get(url, timeout=None):
            probes.append(url)
            return self._resp(200)

        monkeypatch.setattr(ou, "_http_get", fake_get)
        eff_start, _ = ou._resolve_fetch_window(
            "https://x/oparl", ["0001"], "2026-12-01T00:00:00",
            horizon_days=8)
        assert probes == []  # age > horizon: no probe at all
        assert eff_start == "2026-12-01T00:00:00"

    def test_server_accepts_baseline_no_widening(self, monkeypatch):
        probes = []

        def fake_get(url, timeout=None):
            probes.append(url)
            return self._resp(200)

        monkeypatch.setattr(ou, "_http_get", fake_get)
        eff_start, _ = ou._resolve_fetch_window(
            "https://x/oparl", ["0001"], "2026-12-28T17:10:46",
            horizon_days=8)
        # exactly ONE cheap probe, no second probe, no widening
        assert len(probes) == 1 and probes[0].endswith("limit=1")
        assert eff_start == "2026-12-28T17:10:46"

    def test_even_widened_baseline_rejected_terminates_early(self, monkeypatch):
        """Early termination: with BOTH baselines 401-unusable the sync
        must abort BEFORE the crawl with a named error (baseline stays
        put instead of a silently skipped window)."""

        def fake_get(url, timeout=None):
            return self._resp(401)

        monkeypatch.setattr(ou, "_http_get", fake_get)
        with pytest.raises(RuntimeError) as exc:
            ou._resolve_fetch_window(
                "https://x/oparl", ["0001"], "2026-12-28T17:10:46",
                horizon_days=8)
        msg = str(exc.value)
        assert "HTTP 401" in msg and "Aborting BEFORE the crawl" in msg

    def test_horizon_zero_keeps_legacy_behavior(self, monkeypatch):
        probes = []

        def fake_get(url, timeout=None):
            probes.append(url)
            return self._resp(401)

        monkeypatch.setattr(ou, "_http_get", fake_get)
        eff_start, _ = ou._resolve_fetch_window(
            "https://x/oparl", ["0001"], "2026-12-28T17:10:46", horizon_days=0)
        assert probes == [] and eff_start == "2026-12-28T17:10:46"

    def test_knob_read_from_instance_config(self, monkeypatch):
        monkeypatch.setenv("RISKI_INSTANCE_CONFIG", "/nonexistent")
        monkeypatch.setenv("RISKI_OPARL__FILTER_HORIZON_MIN_DAYS", "0")
        from src import instanceConfig as ic
        ic.clear_cache()
        try:
            probes = []

            def fake_get(url, timeout=None):
                probes.append(url)
                return self._resp(401)

            monkeypatch.setattr(ou, "_http_get", fake_get)
            eff_start, _ = ou._resolve_fetch_window(
                "https://x/oparl", ["0001"], "2026-12-28T17:10:46")
            assert probes == [] and eff_start == "2026-12-28T17:10:46"
        finally:
            ic.clear_cache()

    def test_default_horizon_in_defaults_and_template(self):
        """Config-anchored default (owner rule): the knob lives in
        DEFAULTS + the shipped template, not in call-site literals."""
        from src.instanceConfig import DEFAULTS
        import yaml
        assert DEFAULTS["oparl"]["filter_horizon_min_days"] == 10
        shipped = yaml.safe_load(open("config/instance.yaml.template",
                                      encoding="utf-8"))
        assert shipped["oparl"]["filter_horizon_min_days"] == 10

    def test_crawl_wiring_uses_effective_window(self):
        """Wiring guard (source-level): crawl_oparl builds the body and
        collection URLs plus the page-filter validation from the
        EFFECTIVE window, while the tracking baseline (ledger, latest_ts)
        stays at the REAL baseline."""
        import inspect
        src = inspect.getsource(ou.crawl_oparl)
        assert "quote(effective_start, safe='')" in src
        assert "_page_filter_ok(data, effective_dt, attempted)" in src
        assert "recorder.start(start_from)" in src          # real baseline
        assert "latest_ts = _normalise_ts(baseline_dt)" in src
        assert "_resolve_fetch_window(" in src
