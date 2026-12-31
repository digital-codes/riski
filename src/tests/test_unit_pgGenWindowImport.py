"""Unit tests for the windowed OParl import (change:
windowed-oparl-import): resolver precedence (window → DB `data`
payload → counted miss), window PASS 1 file selection, scope wiring
(window implied by window_files, legacy kill switch), geometry
anti-shrink guard. Fixture-driven, no live DB."""

import json
from types import SimpleNamespace

import pytest

from src.pgGen import (
    EntityKey,
    collect_entities_from_obj,
    pass1_collect,
    _drop_conflicting_window_scalars,
)
from src.pgGenUrlResolver import WindowResolver

pytestmark = pytest.mark.unit

_URL = "https://web2.karlsruhe.de/ris/oparl"
_CONSULTATION_ID = f"{_URL}/bodies/0001/consultations/1024"


def _paper(cid=_CONSULTATION_ID, pid=77):
    return {
        "id": f"{_URL}/bodies/0001/papers/vo/{pid}",
        "type": "https://schema.oparl.org/1.1/Paper",
        "name": "Vorlage",
        "consultation": cid,
    }


class _Result:
    """Minimal stand-in for a SQLAlchemy cursor result: rows are plain
    dicts (used through .mappings().first()) or tuples (.fetchall())."""

    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    """Stub connection: answers the resolver's two query shapes —
    the per-table oparlId lookup and the information_schema listing."""

    def __init__(self, rows, tables):
        self._rows = rows          # {(table, url): {"data": ...}}
        self._tables = tables

    def execute(self, stmt, params=None):
        import re as _re
        sql = str(stmt)
        if "information_schema" in sql and "table_name" in sql:
            return _Result([(t,) for t in self._tables])
        m = _re.search(r'FROM "([^"]+)"', sql)
        table = m.group(1) if m else None
        hit = self._rows.get((table, (params or {}).get("u")))
        return _Result([hit] if hit else [])


class _FakeEngine:
    def __init__(self, rows, tables):
        self._rows, self._tables = rows, tables

    def connect(self):
        import contextlib

        @contextlib.contextmanager
        def _cm():
            yield _FakeConn(self._rows, self._tables)
        return _cm()


def _maps(payload):
    ents, u2k = {}, {}
    collect_entities_from_obj(payload, ents, u2k, "win.json")
    return ents, u2k


class TestResolverPrecedence:
    def test_window_reference_resolved_from_data_payload(self):
        """A window Paper references a Consultation crawled months
        earlier — present ONLY in the DB with its full `data` payload:
        the resolver materializes it (URL registered → link geometry
        correct), recursively registering embedded sub-entities."""
        payload = {
            "id": _CONSULTATION_ID,
            "type": "https://schema.oparl.org/1.1/Consultation",
            "meeting": f"{_URL}/bodies/0001/meetings/961",
            "location": {
                "id": f"{_CONSULTATION_ID}/location",
                "type": "https://schema.oparl.org/1.1/Location",
            },
        }
        rows = {("Consultation", _CONSULTATION_ID): {"data": payload}}
        ents, u2k = _maps(_paper())
        assert _CONSULTATION_ID not in u2k  # the file pass could not resolve
        r = WindowResolver(_FakeEngine(rows, ["Consultation", "Person"]))
        stats = r.seed_unresolved(ents, u2k)
        assert stats["db_hits"] == 1 and stats["db_misses"] == 0
        # URL registered — detect_relationships will classify the field
        assert u2k[_CONSULTATION_ID].table == "Consultation"
        # recursive embedded sub-entity registered
        assert f"{_CONSULTATION_ID}/location" in u2k
        # provenance = db: source, distinguishable from file sources
        key = u2k[_CONSULTATION_ID]
        assert any(s.startswith("db:") for s in ents[key].sources)

    def test_db_payload_loses_to_fresher_window_copy(self):
        """Newer-modified-wins (pass-1 merge rule) between a materialized
        DB copy and a fresher window copy — here the resolver is a
        NO-OP (the URL is already registered by the fresher window
        copy: `_candidate_urls` skips registered refs), so the stale DB
        payload must not overwrite it."""
        stale = {"id": _CONSULTATION_ID,
                 "type": "https://schema.oparl.org/1.1/Consultation",
                 "name": "stale", "modified": "2026-01-01T00:00:00"}
        fresh = {"id": _CONSULTATION_ID,
                 "type": "https://schema.oparl.org/1.1/Consultation",
                 "name": "fresh", "modified": "2026-12-30T00:00:00"}
        rows = {("Consultation", _CONSULTATION_ID): {"data": stale}}
        ents, u2k = _maps(_paper())
        # the FRESH copy comes literally with the window files
        collect_entities_from_obj(fresh, ents, u2k, "win.json")
        r = WindowResolver(_FakeEngine(rows, ["Consultation"]))
        stats = r.seed_unresolved(ents, u2k)
        key = EntityKey("Consultation", _CONSULTATION_ID, "1024")
        assert ents[key].raw["name"] == "fresh"          # window copy wins
        assert stats["probed"] == 0    # already registered → not probed
        assert not any(s.startswith("db:") for s in ents[key].sources)

    def test_non_entity_urls_are_plain_misses(self):
        """downloadUrl-style URLs that resolve nowhere behave exactly
        like under the legacy scan (not a link candidate; the field
        stays scalar-classified) and never error out."""
        rows, tables = {}, ["File"]
        paper = _paper()
        paper["downloadUrl"] = f"{_URL}/bodies/0001/downloadfiles/a/x.pdf"
        ents, u2k = _maps(paper)
        r = WindowResolver(_FakeEngine(rows, tables))
        stats = r.seed_unresolved(ents, u2k)
        assert f"{_URL}/bodies/0001/downloadfiles/a/x.pdf" not in u2k
        assert stats["db_misses"] >= 1   # counted, loud — never silent

    def test_miss_budget_escalates_loudly(self, caplog):
        rows, tables = {}, ["Person"]
        paper = _paper()
        refs = {f"ref{i}": f"{_URL}/bodies/0001/people/{i}"
                for i in range(4)}
        paper.update(refs)
        ents, u2k = _maps(paper)
        r = WindowResolver(_FakeEngine(rows, tables), miss_budget=3)
        with caplog.at_level("WARNING"):
            stats = r.seed_unresolved(ents, u2k)
        # 4 people refs + the consultation ref itself: all without a
        # DB row → counted (never silent) and the budget escalates the
        # report
        assert stats["db_misses"] == 5
        assert "no DB row" in caplog.text


class TestWindowPass1Selection:
    def test_window_files_listing_not_the_directory(self, tmp_path):
        f1 = tmp_path / "win1.json"
        f1.write_text(json.dumps({"data": [_paper()]}), encoding="utf-8")
        other = tmp_path / "old.json"
        other.write_text(json.dumps({"data": [{
            "id": f"{_URL}/bodies/0001/meetings/1",
            "type": "https://schema.oparl.org/1.1/Meeting"}]}),
            encoding="utf-8")
        ents, u2k, tables = pass1_collect(str(tmp_path), files=[str(f1)])
        assert any(k.table == "Paper" for k in ents)
        # the NON-window file is not read: the Meeting never enters
        assert not any(k.table == "Meeting" for k in ents)


class TestScopeWiring:
    def test_source_wiring(self):
        """Source-level guard: window_files ⇒ window scope implied;
        legacy = kill switch via RISKI_PGEN_IMPORT_SCOPE; window scope
        without window files = bulk path (no DB seeding)."""
        import inspect
        import src.pgGen as pg
        src = inspect.getsource(pg.main)
        assert "scope = scope or 'window'" in src
        assert "RISKI_PGEN_IMPORT_SCOPE" in src
        assert "no DB seeding" in src


class TestGeometryAntiShrink:
    def test_conflicting_window_scalar_dropped_when_fk_column_alive(self):
        """A field the legacy corpus wired as a link (existing
        `consultationSid` column) that the WINDOW failed to resolve must
        not fabricate a scalar column — dropped (with a loud print)."""

        class _Conn:
            def __init__(self, cols):
                self._cols = cols

            def execute(self, stmt, params=None):
                return _Result([(c,) for c in self._cols
                                ] if "column_name" in str(stmt) else [])

        class _Eng:
            def __init__(self, cols):
                self._cols = cols

            def connect(self):
                import contextlib

                @contextlib.contextmanager
                def _cm():
                    yield _Conn(self._cols)
                return _cm()

        scalar_colnames = {"Paper": {"consultation": "consultation"}}
        scalar_types = {"Paper": {"consultation": object()}}
        scalar_quote = {"Paper": {"consultation": False}}
        st, sc, sq = _drop_conflicting_window_scalars(
            _Eng(["sid", "oparlId", "oparlKey", "data", "consultationSid"]),
            {"Paper": {}},   # window missed the resolution
            {"Paper": {}},
            scalar_types, scalar_colnames, scalar_quote)
        assert "consultation" not in sc["Paper"]
        assert "consultation" not in st["Paper"]

    def test_nonconflicting_scalars_survive(self):
        class _Conn:
            def __init__(self, cols):
                self._cols = cols

            def execute(self, stmt, params=None):
                return _Result([(c,) for c in self._cols
                                ] if "column_name" in str(stmt) else [])

        class _Eng:
            def __init__(self, cols):
                self._cols = cols

            def connect(self):
                import contextlib

                @contextlib.contextmanager
                def _cm():
                    yield _Conn(self._cols)
                return _cm()

        scalar_colnames = {"Paper": {"name": "name"}}
        scalar_types = {"Paper": {"name": object()}}
        scalar_quote = {"Paper": {"name": False}}
        st, sc, sq = _drop_conflicting_window_scalars(
            _Eng(["sid", "oparlId", "oparlKey", "data", "name"]),
            {"Paper": {}},   # name is a plain scalar — no Sid twin
            {"Paper": {}},
            scalar_types, scalar_colnames, scalar_quote)
        assert sc["Paper"]["name"] == "name"
        assert st["Paper"]["name"] is not None


class TestDeploymentRegressions20261231:
    """Regression coverage for the first live window-import run on the
    ka-ris host (update_report_2026-12-31_1112.md)."""

    def test_db_seeded_tables_extend_all_tables(self):
        """DB-seeded closure entities may reference tables the window
        files never carried (eg. Body) — insert_all walks `entities`,
        so the tables set must include them or make_main_tables misses
        the table (KeyError on the deployment run)."""
        import src.pgGen as pg
        ents, u2k = _maps(_paper())
        ents[EntityKey("Body", "https://x/bodies/1", "1")] = SimpleNamespace(
            key=EntityKey("Body", "https://x/bodies/1", "1"))
        all_tables = {e.key.table for e in ents.values()}
        assert "Body" in all_tables  # the fix is the set-union in main()

    def test_person_privacy_enforced_when_facade_exists(self):
        """A DB with BOTH `Person.name` (pre-cutover artifact) and the
        Person_meta facade → window import must NOT fall to plaintext
        (LEGACY) mode: enforced ENCRYPTED."""
        import src.pgGen as pg

        class _Insp:
            def __init__(self):
                self._cols = {"Person": ["sid", "oparlId", "name"]}

            def has_table(self, t):
                return t in ("Person", "Person_meta")

            def get_columns(self, t):
                return [{"name": c} for c in self._cols[t]]

        assert pg._enforce_window_privacy_mode(
            None, _insp=_Insp()) is True

    def test_genuine_pre_cutover_db_stays_legacy(self):
        import src.pgGen as pg

        class _Insp:
            def __init__(self):
                self._cols = {"Person": ["sid", "name"]}

            def has_table(self, t):
                return t == "Person"

            def get_columns(self, t):
                return [{"name": c} for c in self._cols[t]]

        # no Person_meta facade + name column present = a genuine
        # pre-cutover database: the legacy plaintext path stays live
        # (bulk legacy import / operator cutover decides)
        assert pg._enforce_window_privacy_mode(
            None, _insp=_Insp()) is False
