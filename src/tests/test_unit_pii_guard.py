"""Tests for the PII guard (change: summary-pii-guard)."""

from unittest.mock import MagicMock, patch

import logging

import pytest

pytestmark = pytest.mark.unit

from src.search.pgResultSummarizer import (  # noqa: E402
    _PII_VIOLATION_MARKER,
    _redact_text,
    find_pii_violations,
    pii_guard,
    person_names,
)


class TestDetection:
    def test_full_name_bare_surname_detected(self, monkeypatch):
        monkeypatch.setattr(
            "src.search.pgResultSummarizer.person_names",
            lambda: ["Martina Heynen", "Heynen", "Fahringer", "Bauer"])  # the real loader ALSO carries surnames (title-stripped)
        text = ("Die Mitglieder sind: Dr. Heynen\n"
                "  - Fahringer\n"
                "Die Fraktion (Datei 5) stimmt zu.")
        viol = find_pii_violations(text)
        assert any("Heynen" in v for v in viol)
        assert any("Fahringer" in v for v in viol)

    def test_clean_text_no_matches(self, monkeypatch):
        monkeypatch.setattr(
            "src.search.pgResultSummarizer.person_names",
            lambda: ["Martina Heynen", "Heynen", "Fahringer"])
        # no name substrings (word-boundary guard: 'Heinrich' ≠ Heynen)
        assert find_pii_violations(
            "Die Fraktion (Datei 5) und das Amt regeln den Antrag (Datei 7).") == []

    def test_common_word_still_flagged_over_redaction_side(self, monkeypatch):
        monkeypatch.setattr("src.search.pgResultSummarizer.person_names",
                            lambda: ["Bauer"])
        # PII-first: a surname that doubles as a noun IS a violation (design decision 2)
        assert find_pii_violations("Der Bauer stellt den Antrag (Datei 3).")

    def test_empty(self, monkeypatch):
        monkeypatch.setattr("src.search.pgResultSummarizer.person_names", lambda: [])
        assert find_pii_violations("x") == []


class TestFallbackRedaction:
    def test_inline_occurrences_replaced(self, monkeypatch):
        monkeypatch.setattr("src.search.pgResultSummarizer.person_names",
                            lambda: ["Fahringer"])
        out = _redact_text("Fahringer und die Fraktion (Datei 3).", ["Fahringer"])
        assert "Fahringer" not in out
        assert "(Datei 3)" in out

    def test_bare_name_list_collapses(self, monkeypatch):
        monkeypatch.setattr(
            "src.search.pgResultSummarizer.person_names",
            lambda: ["Fahringer", "Dujmovic", "Heynen"])
        text = "Die Mitglieder:\n    Fahringer\n    Dujmovic\n    Dr. Heynen"
        out = _redact_text(text, ["Fahringer", "Dujmovic", "Heynen"])
        assert "Fahringer" not in out and "Heynen" not in out
        assert "(Name entfernt)" in out


class TestGuardFlow:
    def _dup(self):
        import src.search.pgResultSummarizer as mod
        return mod

    @pytest.fixture()
    def _live_reveal_key(self, monkeypatch):
        """Post person-privacy cutover the live vocabulary is ciphertext —
        the guard needs the SHARED reveal key (env may already carry it);
        skip when neither is present (unit envs usually have no keys)."""
        import os
        from src import privacy
        from src.db import rls
        if privacy.private_key_available():
            rls._NAME_CACHE["sig"] = None
            yield
            rls._NAME_CACHE["sig"] = None
            return
        priv = os.path.expanduser("~/.ris-keys/person_names_private.pem")
        pub = os.path.expanduser("~/.ris-keys/person_names_public.pem")
        if not os.path.exists(priv):
            pytest.skip("live person vocabulary is encrypted and no reveal "
                        "key (env or ~/.ris-keys) is available")
        monkeypatch.setenv("PERSON_NAME_PRIVATE_KEY", priv)
        monkeypatch.setenv("PERSON_NAME_PUBLIC_KEY", pub)
        rls._NAME_CACHE["sig"] = None
        yield
        rls._NAME_CACHE["sig"] = None

    def test_clean_summary_no_repair_call(self, monkeypatch):
        mod = self._dup()
        monkeypatch.setattr(mod, "find_pii_violations", lambda s: [])
        called = {"n": 0}
        monkeypatch.setattr(mod.remote, "chat",
                            lambda *a, **k: called.__setitem__("n", called["n"] + 1) or {})
        assert pii_guard("Eine PII-freie Zusammenfassung (Datei 2).") == \
            "Eine PII-freie Zusammenfassung (Datei 2)."
        assert called["n"] == 0

    def test_leak_redacted_deterministically_no_llm(self, monkeypatch):
        # change: summary-pii-guard (architectural decision) — the repair
        # LLM call is DROPPED: output violations are redacted
        # deterministically, the guarantee does not depend on an LLM
        mod = self._dup()
        monkeypatch.setattr(mod, "person_names", lambda: ["Fahringer"])
        called = {"n": 0}
        monkeypatch.setattr(mod.remote, "chat",
                            lambda *a, **k: called.__setitem__("n", called["n"] + 1) or {})
        out = pii_guard("Fahringer (Datei 5).")
        assert called["n"] == 0, "no LLM call for the guard"
        assert "Fahringer" not in out
        assert "(Datei 5)" in out

    def test_leaky_fallback(self, monkeypatch):
        mod = self._dup()
        monkeypatch.setattr(mod, "person_names", lambda: ["Fahringer"])
        out = pii_guard("Fahringer trotzdem da.")
        assert "Fahringer" not in out
        assert "(Name entfernt)" in out

    def test_scrubber_consistent_pseudonyms(self, monkeypatch):
        mod = self._dup()
        monkeypatch.setattr(mod, "person_names",
                            lambda: ["Fahringer", "Dujmovic"])
        seats = []

        class Seat:
            def __init__(self):
                self._pii_pseudonyms = {}
                self._pii_counter = 0
        seat = Seat()
        ctx = ("Deutsch: Fahringer erläutert; Zuwachs durch Dujmovic; "
               "Fahringer erneut.")
        out = mod.scrub_names(ctx, seat)
        assert "Fahringer" not in out and "Dujmovic" not in out
        assert out.count("[PERSON_1]") == 2        # same person ⇒ same map
        assert "[PERSON_2]" in out
        # the second request scrubs the same names → same pseudonyms
        out2 = mod.scrub_names("Fahringer meint Dujmovic.", seat)
        assert out2 == "[PERSON_1] meint [PERSON_2]."

    def test_prompt_never_carries_names_live(self, monkeypatch, _live_reveal_key):
        # with the live vocabulary: a context containing member names is
        # scrubbed before the prompt build; "wer ist alles bei den Grünen"
        # would copy nothing (person-privacy: needs the reveal key now)
        mod = self._dup()
        self._reset_guard_cache()
        seat = type("Seat", (), {"_pii_pseudonyms": {}, "_pii_counter": 0})()
        names = mod.person_names()
        assert names, "live decrypted vocabulary loads with the reveal key"
        probe = " ".join(names[:2])
        out = mod.scrub_names(probe, seat)
        assert "PERSON_1" in out
        assert all(n not in out for n in names[:2])

    def test_prompt_ids_registered(self):
        from src.remote import has_prompt
        assert has_prompt("pii-repair-summary")
        assert has_prompt("pii-repair-summary-user")

    def test_person_vocabulary_cached_and_titles_excluded(self, _live_reveal_key):
        self._reset_guard_cache()
        names = person_names()
        assert names, "live Person vocabulary loads (decrypted, needs the reveal key)"
                # change: fix-stale-test-fixtures — assert titled FORMS absent
        assert not any(n.startswith(("Dr.", "Prof.", "Dipl.-Ing.", "Oberbürgermeister",
                                     "Bürgermeister", "Stadtrat")) for n in names)

    @staticmethod
    def _reset_guard_cache() -> None:
        from src.search.pgResultSummarizer import _PII_NAME_CACHE
        _PII_NAME_CACHE["names"] = None

    @pytest.fixture()
    def _keyless_privacy_engine(self, monkeypatch, caplog):
        """Simulate a PUBLIC serving process: no reveal key in env, guard
        cache cold. Live DB is post-cutover (privacy mode)."""
        import logging
        import os
        from src.db import rls
        for var in ("PERSON_NAME_PRIVATE_KEY", "PERSON_NAME_PRIVATE_KEY_FILE",
                    "PERSON_NAME_PUBLIC_KEY", "PERSON_NAME_PUBLIC_KEY_FILE"):
            monkeypatch.delenv(var, raising=False)
        rls._NAME_CACHE["sig"] = None
        self._reset_guard_cache()
        caplog.set_level(logging.INFO, logger="pgResultSummarizer")
        yield caplog
        rls._NAME_CACHE["sig"] = None
        self._reset_guard_cache()

    @pytest.mark.integration
    def test_public_mirrors_only_mode_is_informational(self, _keyless_privacy_engine,
                                                       monkeypatch):
        """Public website serving: no keys, no scary WARNING — an INFO-level
        mirrors-only mode; use_pii_text ON keeps the mirrors as the active
        control (change: person-privacy-port, spec scenario)."""
        from src.search import pgResultSummarizer as mod

        monkeypatch.setattr(mod, "_use_pii_text", lambda: True)
        names = mod.person_names()
        assert names == []
        records = [r for r in _keyless_privacy_engine.records
                   if "mirrors-only" in r.message]
        assert records and records[-1].levelno == logging.INFO

    @pytest.mark.integration
    def test_keyless_plus_raw_columns_is_loud(self, _keyless_privacy_engine,
                                              monkeypatch):
        """use_pii_text=false AND no key: the raw-columns path would carry
        person names with no control — must stay a LOUD WARNING."""
        from src.search import pgResultSummarizer as mod

        monkeypatch.setattr(mod, "_use_pii_text", lambda: False)
        assert mod.person_names() == []
        records = [r for r in _keyless_privacy_engine.records
                   if "use_pii_text" in r.message]
        assert records and records[-1].levelno == logging.WARNING


class TestGeoExemption:
    """Street/district compound exemption (change: unified-update-pipeline,
    PII/geo interplay D12): person-name occurrences inside an actual
    street/district compound stay visible — only the compound, never the
    bare person mention."""

    @pytest.fixture(autouse=True)
    def vocab(self, monkeypatch):
        from src.search.pgResultSummarizer import _norm_geo
        monkeypatch.setattr(
            "src.search.pgResultSummarizer.person_names",
            lambda: ["Alexandra", "Karoline", "Bauer"])
        monkeypatch.setattr(
            "src.search.pgResultSummarizer.geo_names",
            lambda: [_norm_geo("Marie-Alexandra-Straße"),
                     _norm_geo("Karolinenstraße"),
                     _norm_geo("Bauerstraße"),
                     _norm_geo("Mühlburg")])

    def test_hyphenated_compound_kept(self, monkeypatch):
        from src.search.pgResultSummarizer import pii_guard
        out = pii_guard("Bauprojekte in der Marie-Alexandra-Straße "
                        "wurden vorgestellt (Datei 3).")
        assert "Marie-Alexandra-Straße" in out
        assert "(Name entfernt)" not in out

    def test_simple_compound_kept(self):
        from src.search.pgResultSummarizer import pii_guard
        out = pii_guard("Die Sitzung tagte in der Karolinenstraße 12.")
        assert "Karolinenstraße" in out

    def test_bare_person_redacted_alongside_compound(self):
        from src.search.pgResultSummarizer import pii_guard
        out = pii_guard(
            "Alexandra sprach gegen das Projekt; die Anlieger der "
            "Marie-Alexandra-Straße wurden gehört (Datei 5).")
        assert "Marie-Alexandra-Straße" in out       # compound exempt
        assert "Alexandra sprach" not in out          # bare mention redacted
        assert "(Name entfernt)" in out

    def test_common_word_compound_vs_bare(self):
        from src.search.pgResultSummarizer import pii_guard
        out = pii_guard("Der Bauer wohnt in der Bauerstraße.")
        assert "Bauerstraße" in out                   # compound survives
        assert "Der Bauer wohnt" not in out           # bare surname redacted

    def test_redaction_of_failure_marker_format(self):
        from src.search.pgResultSummarizer import find_pii_violations
        assert find_pii_violations(
            "Anliegen an Frau Bauer (Datei 2).") == ["Bauer"]

    def test_scrub_names_keeps_compound_pseudonymizes_bare(self):
        from src.search.pgResultSummarizer import scrub_names
        seat = type("Seat", (), {"_pii_pseudonyms": {},
                                 "_pii_counter": 0})()
        out = scrub_names(
            "Antrag der Frau Alexandra; Bericht: Marie-Alexandra-Straße "
            "Parkplätze.", seat)
        assert "PERSON_0" not in out
        assert "PERSON_1" in out                      # bare → pseudonym
        assert "Marie-Alexandra-Straße" in out        # compound untouched

    def test_geo_vocabulary_unavailable_fails_closed(self, monkeypatch):
        from src.search.pgResultSummarizer import pii_guard
        monkeypatch.setattr(
            "src.search.pgResultSummarizer.geo_names", lambda: [])
        out = pii_guard("Anlieger der Marie-Alexandra-Straße.")
        assert "Marie-Alexandra-Straße" not in out    # redacted (fail-closed)

    def test_suffix_attach_honoured(self):
        from src.search.pgResultSummarizer import pii_guard
        out = pii_guard("Das Projekt an der Mühlburg-Weg Kreuzung.")
        assert "Mühlburg-Weg" in out

    def test_line_collapse_preserves_compound(self):
        from src.search.pgResultSummarizer import pii_guard
        out = pii_guard("Alexandra, Alexandra und Alexandra")
        assert out.strip().endswith("(Name entfernt)")
        mixed = pii_guard("Marie-Alexandra-Straße 7: Antrag (Datei 9)")
        assert mixed == "Marie-Alexandra-Straße 7: Antrag (Datei 9)"


class TestPipelinePurity:
    """Raw-text ordering guarantee (unified-update-pipeline D11): PII
    masking is request-path only — the update pipeline never applies it,
    and geo phases consume raw File_chunks text."""

    def test_update_path_never_applies_pii_guard(self):
        import pathlib
        import src

        root = pathlib.Path(src.__file__).resolve().parent / "update"
        for f in sorted(root.glob("*.py")):
            src_text = f.read_text(encoding="utf-8")
            assert "pii_guard" not in src_text, f
            assert "scrub_names" not in src_text, f
            assert "find_pii_violations" not in src_text, f

    def test_geo_phase_input_is_raw_chunks(self):
        import pathlib
        import src

        root = pathlib.Path(src.__file__).resolve().parent / "update"
        geo_src = (root / "pgAddFileGeoRefs.py").read_text(encoding="utf-8")
        # geo matching assembles per-file text from File_chunks (raw)
        assert "File_chunks" in geo_src
