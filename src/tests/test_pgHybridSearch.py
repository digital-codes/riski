"""Tests for hybrid multi-signal recall (src.pgHybridSearch)."""

from __future__ import annotations

import pytest

from src.search.pgHybridSearch import (
    FilterError,
    _strip_terms_py,
    load_stop_terms,
    parse_filters,
    rrf_fuse,
)


class TestStopTerms:
    def test_shipped_list_loads(self):
        # the committed config file has active Karlsruhe terms
        terms = load_stop_terms()
        assert "Karlsruhe" in terms and "Stadt" in terms

    def test_strip_removes_terms_word_wise(self):
        terms = ["Karlsruhe", "Karlsruher", "Stadt"]
        assert _strip_terms_py("Digitalstrategie der Stadt Karlsruhe", terms) == "Digitalstrategie der"
        assert _strip_terms_py("Karlsruher Pass", terms) == "Pass"

    def test_strip_collapses_whitespace(self):
        assert _strip_terms_py("Stadt   der  Karlsruhe", ["Karlsruhe", "Stadt"]) == "der"

    def test_strip_case_insensitive(self):
        assert _strip_terms_py("KARLSRUHE stuff", ["Karlsruhe"]) == "stuff"

    def test_empty_terms_noop(self):
        assert _strip_terms_py("Digitalstrategie", []) == "Digitalstrategie"


class TestRrfFuse:
    def test_single_list_scores_descend_by_rank(self):
        scores = rrf_fuse([["a", "b", "c"]])
        assert scores["a"] > scores["b"] > scores["c"]
        assert scores["a"] == pytest.approx(1 / 61)

    def test_item_in_both_lists_beats_single(self):
        scores = rrf_fuse([["a", "b"], ["b", "c"]])
        assert scores["b"] > scores["a"]
        assert scores["b"] == pytest.approx(1 / 61 + 1 / 62)

    def test_empty_lists(self):
        assert rrf_fuse([]) == {}
        assert rrf_fuse([[], []]) == {}

    def test_ordering_is_by_score(self):
        scores = rrf_fuse([["x", "y"], ["y", "z"]])
        keys = list(scores)
        assert keys[0] == "y"

    def test_custom_k(self):
        scores = rrf_fuse([["a"]], k=1)
        assert scores["a"] == pytest.approx(0.5)

    def test_weights_scale_contribution(self):
        # change: fix-hybrid-search-ranking — weighted RRF
        scores = rrf_fuse([["a"], ["b"]], weights=[1.5, 1.0])
        assert scores["a"] == pytest.approx(1.5 / 61)
        assert scores["b"] == pytest.approx(1.0 / 61)

    def test_lexical_weight_bears_vector_only_hits(self):
        # a top-1 lexical hit outranks a top-5 content-vector hit when
        # config defaults (1.5 / 1.0) apply
        v5 = 1.0 / (60 + 5)
        l1 = 1.5 / (60 + 1)
        assert l1 > v5

    def test_weighted_ordering_lexical_above_vector_only(self):
        # "b" is a vector-only content hit; "a" only lexically at rank 2.
        # Unweighted: b wins (better rank). Weighted (1.5 lexical): a wins.
        unweighted = rrf_fuse([["y", "a"], ["b", "y"]])
        assert unweighted["b"] > unweighted["a"]
        weighted = rrf_fuse([["y", "a"], ["b", "y"]], weights=[1.5, 1.0])
        assert weighted["a"] > weighted["b"]

    def test_weight_count_must_match_lists(self):
        # parallel-list contract: exact length required (no silent 1.0 fill)
        with pytest.raises(ValueError):
            rrf_fuse([["a"], ["a"]], weights=[2.0])

    def test_weight_count_mismatch_raises(self):
        with pytest.raises(ValueError, match="weights"):
            rrf_fuse([["a"], ["b"]], weights=[1.0])

    def test_worked_example_from_docstring(self):
        scores = rrf_fuse([["a", "b"], ["b"]], weights=[1.5, 1.0])
        assert scores["a"] == pytest.approx(1.5 / 61)
        assert scores["b"] == pytest.approx(1.5 / 62 + 1.0 / 61)
        assert scores["b"] > scores["a"]


class TestSearchWeightsConfig:
    """Config resolution for the `search` section (env > file > defaults)."""

    @pytest.fixture(autouse=True)
    def _reset_cache(self, monkeypatch):
        from src.instanceConfig import clear_cache
        yield
        clear_cache()

    def _clear(self):
        from src.instanceConfig import clear_cache
        clear_cache()

    def test_defaults_present(self, monkeypatch):
        monkeypatch.delenv("RISKI_SEARCH__WEIGHTED_FUSION", raising=False)
        monkeypatch.delenv("RISKI_SEARCH__FUSION_WEIGHTS__LEX", raising=False)
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        self._clear()
        from src.search.pgHybridSearch import _search_weights
        w = _search_weights()
        assert w == [1.5, 0.8, 1.2, 0.8]  # live-tuned defaults + bm25 slot

    def test_env_override_wins(self, monkeypatch):
        monkeypatch.setenv("RISKI_SEARCH__FUSION_WEIGHTS__LEX", "2.25")
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        self._clear()
        from src.search.pgHybridSearch import _search_weights
        assert _search_weights()[0] == 2.25

    def test_kill_switch_plain_rrf(self, monkeypatch):
        monkeypatch.setenv("RISKI_SEARCH__WEIGHTED_FUSION", "false")
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        self._clear()
        from src.search.pgHybridSearch import _search_weights
        assert _search_weights() is None
        # with the switch off, fusion degenerates to plain RRF
        scores = rrf_fuse([["a"]], weights=None)
        assert scores["a"] == pytest.approx(1 / 61)

    def test_per_signal_default_from_config(self, monkeypatch):
        monkeypatch.delenv("RISKI_SEARCH__PER_SIGNAL", raising=False)
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        self._clear()
        from src.instanceConfig import section
        assert int(section("search").get("per_signal", 50)) == 100
        assert int(section("search").get("rerank_max_candidates", 0)) == 60

    def test_per_signal_env_override(self, monkeypatch):
        monkeypatch.setenv("RISKI_SEARCH__PER_SIGNAL", "37")
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        self._clear()
        from src.instanceConfig import section
        assert int(section("search").get("per_signal")) == 37


class TestNormCalibration:
    """Score-blend normalization (change: fix-hybrid-search-ranking)."""

    CAL = {"lex_floor": 0.4, "vec_near": 0.30, "vec_far": 0.90}

    def test_norm_lex_bounds(self):
        from src.search.pgHybridSearch import _norm_lex
        assert _norm_lex(0.4, self.CAL) == 0.0
        assert _norm_lex(1.0, self.CAL) == pytest.approx(1.0)
        assert _norm_lex(0.7, self.CAL) == pytest.approx((0.7 - 0.4) / 0.6)

    def test_norm_lex_below_floor_clamped(self):
        from src.search.pgHybridSearch import _norm_lex
        assert _norm_lex(0.1, self.CAL) == 0.0

    def test_norm_vec_bounds(self):
        from src.search.pgHybridSearch import _norm_vec
        assert _norm_vec(0.30, self.CAL) == pytest.approx(1.0)
        assert _norm_vec(0.90, self.CAL) == pytest.approx(0.0)
        assert _norm_vec(0.60, self.CAL) == pytest.approx(0.5)

    def test_norm_vec_outlying_distances_clamped(self):
        from src.search.pgHybridSearch import _norm_vec
        assert _norm_vec(0.10, self.CAL) == pytest.approx(1.0)
        assert _norm_vec(1.20, self.CAL) == pytest.approx(0.0)


class TestScoreFusion:
    def test_mode_from_config(self, monkeypatch):
        monkeypatch.setenv("RISKI_SEARCH__FUSION_MODE", "rrf")
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        from src.instanceConfig import clear_cache
        clear_cache()
        try:
            from src.search.pgHybridSearch import _fusion_mode
            assert _fusion_mode() == "rrf"
        finally:
            clear_cache()

    def test_default_is_scores(self, monkeypatch):
        monkeypatch.delenv("RISKI_SEARCH__FUSION_MODE", raising=False)
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        from src.instanceConfig import clear_cache
        clear_cache()
        try:
            from src.search.pgHybridSearch import _fusion_mode
            assert _fusion_mode() == "scores"
        finally:
            clear_cache()

    def test_score_fusion_preserves_within_signal_strength(self):
        # score blending separates within-signal strength: a cosine-0.35
        # content hit beats a cosine-0.47 one (RRF gives both equal rank
        # points if adjacent)
        from src.search.pgHybridSearch import _norm_vec, _norm_lex
        strong, weak = _norm_vec(0.35, TestNormCalibration.CAL), \
            _norm_vec(0.47, TestNormCalibration.CAL)
        assert strong > weak
        # a strong direct name hit ("beteiligungsportal" simulated live
        # value 0.82) beats an excellent vector-only hit (0.35) under the
        # configured weights lex 1.5 / vc 1.0
        assert 1.5 * _norm_lex(0.82, TestNormCalibration.CAL) > 1.0 * strong


class TestParseFilters:
    def test_none_passthrough(self):
        assert parse_filters(None) == []

    def test_valid_filters(self):
        out = parse_filters([
            {"facet": "paperType", "op": "in", "values": ["Antrag", "Anfrage"]},
            {"facet": "year", "op": "range", "from": "2021", "to": "2022", "basis": "meeting"},
            {"facet": "authoritative", "op": "eq", "value": True},
            {"facet": "tag", "scheme": "district", "op": "in", "values": ["Innenstadt-Ost"]},
        ])
        assert len(out) == 4
        assert out[0]["values"] == ["Antrag", "Anfrage"]
        assert out[1]["basis"] == "meeting"

    def test_unknown_facet_raises(self):
        with pytest.raises(FilterError, match="Unknown facet"):
            parse_filters([{"facet": "mood", "op": "in", "values": ["x"]}])

    def test_unknown_op_raises(self):
        with pytest.raises(FilterError, match="Unknown filter op"):
            parse_filters([{"facet": "paperType", "op": "contains", "values": ["x"]}])

    def test_in_requires_nonempty_values(self):
        with pytest.raises(FilterError, match="non-empty"):
            parse_filters([{"facet": "paperType", "op": "in", "values": []}])

    def test_range_only_for_year(self):
        with pytest.raises(FilterError, match="only supported for facet 'year'"):
            parse_filters([{"facet": "paperType", "op": "range", "from": "1", "to": "2"}])

    def test_year_range_requires_bounds(self):
        with pytest.raises(FilterError, match="requires 'from'"):
            parse_filters([{"facet": "year", "op": "range"}])

    def test_year_basis_validated(self):
        with pytest.raises(FilterError, match="basis"):
            parse_filters([{"facet": "year", "op": "range", "from": "2020", "basis": "decade"}])

    def test_tag_requires_scheme(self):
        with pytest.raises(FilterError, match="scheme"):
            parse_filters([{"facet": "tag", "op": "in", "values": ["x"]}])

    def test_non_dict_rejected(self):
        with pytest.raises(FilterError, match="must be an object"):
            parse_filters(["paperType"])


class TestHybridCandidatesIntegration:
    """Live read-only smoke tests (no embedding API required)."""

    @pytest.fixture(scope="class")
    def conn(self):
        from src.db import get_engine

        engine = get_engine()
        with engine.connect() as c:
            yield c

    def test_lexical_recall_excludes_stop_term_only_matches(self, conn):
        from src.search.pgHybridSearch import hybrid_candidates

        # fake vector: name_vecs absent/empty → lexical does the work
        hyb = hybrid_candidates(
            conn, "Digitalstrategie der Stadt Karlsruhe", [0.01] * 1024, top_k=10,
            signals={"lexical": True, "name_vectors": False, "content_vectors": False},
        )
        names = [str(m["name"]).lower() for m in hyb["matched_entities"]]
        assert any("digitalstrategie" in n for n in names)
        # generic city-name matches must not survive the stop-term stripping
        assert not any("inklusionspreis" in n or "linke-kitas" in n for n in names)

    def test_lexical_recall_finds_exact_name(self, conn):
        from src.search.pgHybridSearch import hybrid_candidates

        fake = [0.01] * 1024  # name_vecs tables absent; lexical does the work
        hyb = hybrid_candidates(conn, "Digitalstrategie", fake, top_k=10)
        ids = {m["id"] for m in hyb["matched_entities"]}
        assert "Paper_46236" in ids  # the Digitalstrategie paper
        assert hyb["file_candidates"]

    def test_papertype_filter_constrains_papers(self, conn):
        from src.search.pgHybridSearch import hybrid_candidates
        from sqlalchemy import text

        hyb = hybrid_candidates(
            conn, "Digitalstrategie", [0.01] * 1024, top_k=50,
            filters=[{"facet": "paperType", "op": "in", "values": ["Beschlussvorlage"]}],
        )
        paper_keys = [m["oparlKey"] for m in hyb["matched_entities"] if m["type"] == "Paper"]
        assert paper_keys, "expected lexical paper hits under the filter"
        rows = conn.execute(
            text('SELECT "oparlKey" FROM "Paper" WHERE "oparlKey" IN :keys AND papertype <> \'Beschlussvorlage\''),
            {"keys": tuple(paper_keys)},
        ).fetchall()
        assert not rows

    def test_signals_can_be_disabled(self, conn):
        from src.search.pgHybridSearch import hybrid_candidates

        hyb = hybrid_candidates(
            conn, "Digitalstrategie", [0.01] * 1024, top_k=10,
            signals={"lexical": False, "name_vectors": False, "content_vectors": False},
        )
        assert hyb["matched_entities"] == []
        assert hyb["file_candidates"] == []

    def test_facets_listing(self, conn):
        from src.search.pgHybridSearch import facets

        f = facets(conn)
        assert "Beschlussvorlage" in f["paperType"]
        assert isinstance(f["years"], list) and f["years"]
        assert f["result"]
        assert f["tags"].get("paper-types", 0) > 0  # canonical registry scheme
        assert f["tags"].get("file-tags", 0) > 0    # kg topic scheme


class _FakeRow:
    """Row stand-in supporting attribute and positional access."""

    def __init__(self, oparlKey, name, sim, date=None, chunk_index=None):
        self.oparlKey = oparlKey
        self.sim = sim
        self.date = date
        self.chunk_index = chunk_index
        self._name = name

    def __getitem__(self, i):
        return (self.oparlKey, self._name, self.sim)[i]


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)


class FakeConn:
    """Execute-capturing connector: returns canned rows per statement."""

    def __init__(self, results=None):
        self.results = list(results or [])
        self.statements = []

    def execute(self, stmt):
        self.statements.append(stmt)
        return _FakeResult(self.results.pop(0) if self.results else [])


def _paper_table():
    import sqlalchemy as sa
    from sqlalchemy import Column, DateTime, MetaData, Table

    return Table("Paper", MetaData(),
                 Column("oparlKey", sa.String),
                 Column("name", sa.String),
                 Column("date", DateTime))


class TestPhraseCandidates:
    """Quoted-phrase recall (change: quoted-phrase-search) — the connector
    is mocked; statement shape, escaping, limits and the kill switch are
    asserted on the compiled SQL/params."""

    def test_kill_switch_disables_recall(self, monkeypatch):
        from src.search.pgHybridSearch import phrase_candidates

        monkeypatch.setenv("RISKI_PHRASE_RECALL", "0")
        conn = FakeConn(results=[[_FakeRow("1", "x", 1.0)]])
        assert phrase_candidates(conn, ["die Anstoß"], _paper_table()) == []
        assert conn.statements == []

    def test_containment_query_shape(self, monkeypatch):
        from src.search.pgHybridSearch import phrase_candidates

        monkeypatch.delenv("RISKI_PHRASE_RECALL", raising=False)
        conn = FakeConn(results=[[_FakeRow("10", "Antrag betreffend die Anstoß",
                                           1.0)]])
        rows = phrase_candidates(conn, ["die Anstoß"], _paper_table())
        assert rows == [("10", "Antrag betreffend die Anstoß", 1.0, "die Anstoß", None)]
        sql = str(conn.statements[0].compile())
        params = conn.statements[0].compile().params
        assert "word_similarity" in sql
        assert any("%die Anstoß%" in str(v) for v in params.values())

    def test_wildcards_in_phrase_are_escaped(self, monkeypatch):
        from src.search.pgHybridSearch import phrase_candidates

        monkeypatch.delenv("RISKI_PHRASE_RECALL", raising=False)
        conn = FakeConn()
        phrase_candidates(conn, ["volle_50% Rabatt", "A\\B"], _paper_table())
        params = [str(v) for stmt in conn.statements
                  for v in stmt.compile().params.values()]
        assert any("%volle\\_50\\% Rabatt%" in p for p in params)
        assert any("%A\\\\B%" in p for p in params)

    def test_limit_binds_per_phrase_statement(self, monkeypatch):
        from src.search.pgHybridSearch import phrase_candidates

        monkeypatch.delenv("RISKI_PHRASE_RECALL", raising=False)
        conn = FakeConn()
        phrase_candidates(conn, ["a", "b"], _paper_table(), limit=7)
        assert len(conn.statements) == 2
        for stmt in conn.statements:
            compiled = stmt.compile()
            assert "LIMIT" in str(compiled)
            assert 7 in [v for v in compiled.params.values()
                         if isinstance(v, int)]

    def test_extra_where_passthrough(self, monkeypatch):
        import sqlalchemy as sa
        from src.search.pgHybridSearch import phrase_candidates

        monkeypatch.delenv("RISKI_PHRASE_RECALL", raising=False)
        conn = FakeConn()
        phrase_candidates(conn, ["p"], _paper_table(),
                          extra_where=[sa.literal_column("papertype = 'Antrag'")])
        assert "papertype" in str(conn.statements[0].compile())

    def test_best_phrase_wins_for_shared_key(self, monkeypatch):
        from src.search.pgHybridSearch import phrase_candidates

        monkeypatch.delenv("RISKI_PHRASE_RECALL", raising=False)
        conn = FakeConn(results=[
            [_FakeRow("9", "Schweriner Schloss die Anstoß", 0.8)],
            [_FakeRow("9", "Schweriner Schloss die Anstoß und mehr", 0.9)],
        ])
        rows = phrase_candidates(conn, ["die Anstoß", "Anstoß und mehr"],
                                 _paper_table())
        assert rows == [("9", "Schweriner Schloss die Anstoß und mehr",
                         0.9, "Anstoß und mehr", None)]

    def test_orders_by_score_desc_then_key(self, monkeypatch):
        from src.search.pgHybridSearch import phrase_candidates

        monkeypatch.delenv("RISKI_PHRASE_RECALL", raising=False)
        conn = FakeConn(results=[[
            _FakeRow("2", "b", 0.5),
            _FakeRow("1", "a", 0.9),
            _FakeRow("3", "c", 0.9),
        ]])
        rows = phrase_candidates(conn, ["p"], _paper_table())
        assert [r[0] for r in rows] == ["1", "3", "2"]


class TestQuotedPhraseWiring:
    """quoted-phrase-search — hybrid_candidates parses quoted spans once and
    threads them into the per-table recall; provenance is merged per
    candidate (stubbed recall: the SQL path is covered by live tests)."""

    def _run_hybrid(self, query, phrase_map, monkeypatch, chunk_map=None):
        import src.search.pgHybridSearch as h

        captured = {}

        def fake_recall(conn, table, *a, **kw):
            captured["phrases"] = kw.get("phrases") or ()
            captured.setdefault("tables", []).append(table)
            if table == "File":
                return (table, {"K1": 1.5}, None,
                        {"K1": 0.9}, [], [], {}, {}, {}, [], {}, {}, {},
                        phrase_map, chunk_map or {})
            return (table, {}, None, {}, [], [], {}, {}, {}, [], {}, {},
                    {}, {}, {})

        class _FakeEngine:
            def connect(self):
                import contextlib

                return contextlib.nullcontext(None)

        class _FakeConn(FakeConn):
            @property
            def engine(self):
                return _FakeEngine()

        monkeypatch.setattr(h, "_table_recall", fake_recall)
        out = h.hybrid_candidates(_FakeConn(), query, [0.01] * 1024, top_k=5,
                                  signals={"lexical": True,
                                           "name_vectors": False,
                                           "content_vectors": False})
        return out, captured

    def test_quoted_query_passes_phrases(self, monkeypatch):
        out, captured = self._run_hybrid('suche "die Anstoß"', {}, monkeypatch)
        assert captured["phrases"] == ("die Anstoß",)
        out2, captured2 = self._run_hybrid("suche die Anstoß", {}, monkeypatch)
        assert captured2["phrases"] == ()

    def test_phrase_provenance_in_signals(self, monkeypatch):
        out, _ = self._run_hybrid('suche "die Anstoß"',
                                  {"K1": "die Anstoß"}, monkeypatch)
        ent = [m for m in out["matched_entities"] if m["id"] == "File_K1"]
        assert ent, "File candidate present"
        sig = ent[0]["signals"]
        assert sig["lexical"] is True
        assert "lexical_sim" in sig
        assert sig["phrase_match"] == "die Anstoß"

    def test_plain_query_has_no_phrase_mark(self, monkeypatch):
        out, _ = self._run_hybrid("suche die Anstoß", {}, monkeypatch)
        for m in out["matched_entities"]:
            assert "phrase_match" not in m["signals"]

    def test_file_candidates_carry_signals(self, monkeypatch):
        out, _ = self._run_hybrid('x "y"', {"K1": "y"}, monkeypatch)
        fc = [c for c in out["file_candidates"] if c["oparlKey"] == "K1"]
        assert fc and fc[0]["signals"].get("phrase_match") == "y"


class TestPhraseChunkArm:
    """phrase-recall-chunk-text — body-text arm for the File table: scoring,
    newest-first ordering and chunk-provenance preference (rooted in canned
    rows; SQL shape asserted on compiled text)."""

    @staticmethod
    def _file_table():
        import sqlalchemy as sa
        from sqlalchemy import Column, DateTime, Integer, MetaData, Table

        return Table("File", MetaData(),
                     Column("oparlKey", sa.String),
                     Column("name", sa.String),
                     Column("sid", Integer),
                     Column("date", DateTime))

    @staticmethod
    def _patch_chunks(monkeypatch):
        import sqlalchemy as sa
        from sqlalchemy import Column, Integer, MetaData, Table

        def fake_table(name, *a, **kw):
            kw.pop("autoload_with", None)
            return Table(name, MetaData(),
                         Column("file_sid", Integer),
                         Column("chunk_index", Integer),
                         Column("text", sa.Text))
        monkeypatch.setattr(
            __import__("src.search.pgHybridSearch", fromlist=["Table"]),
            "Table", fake_table)

    def _run(self, monkeypatch, name_rows, chunk_rows):
        from src.search.pgHybridSearch import phrase_candidates

        self._patch_chunks(monkeypatch)
        import datetime as dt
        conn = FakeConn(results=[name_rows, chunk_rows])
        rows = phrase_candidates(conn, ["die Anstoß"], self._file_table())
        return rows

    def test_sql_shape_distinct_on_char_length(self, monkeypatch):
        self._patch_chunks(monkeypatch)
        from src.search.pgHybridSearch import phrase_candidates

        conn = FakeConn(results=[[], []])
        phrase_candidates(conn, ["die Anstoß"], self._file_table())
        assert len(conn.statements) == 2  # arm 1 = names, arm 2 = chunk text
        sql = str(conn.statements[1].compile(
            dialect=__import__("sqlalchemy").dialects.postgresql.dialect()))
        assert "DISTINCT ON" in sql
        assert "char_length" in sql
        assert "ILIKE" in sql or "LIKE" in sql

    def test_containment_hits_order_newest_first(self, monkeypatch):
        import datetime as _dt
        rows = self._run(monkeypatch, [],
                         [_FakeRow("A", "alt", None,
                                   date=_dt.datetime(2026, 1, 10), chunk_index=3),
                          _FakeRow("B", "neu", None,
                                   date=_dt.datetime(2026, 2, 1), chunk_index=0)])
        assert [(r[0], r[3], r[4]) for r in rows[:2]] == \
               [("B", "die Anstoß", 0), ("A", "die Anstoß", 3)]
    def test_chunk_provenance_beats_equal_name_hit(self, monkeypatch):
        import datetime as _dt
        d = _dt.datetime(2026, 1, 10)
        rows = self._run(monkeypatch,
                         [_FakeRow("X", "Antrag die Anstoß", 1.0, date=d)],
                         [_FakeRow("X", "Antrag die Anstoß", None,
                                   date=d, chunk_index=2)])
        assert rows == [("X", "Antrag die Anstoß", 1.0, "die Anstoß", 2)]

    def test_containment_outranks_weak_name_hit(self, monkeypatch):
        import datetime as _dt
        rows = self._run(
            monkeypatch,
            [_FakeRow("N", "nur name-match", 0.6,
                      date=_dt.datetime(2027, 1, 1))],
            [_FakeRow("X", "Protokoll", None,
                      date=_dt.datetime(2026, 1, 1), chunk_index=48)])
        assert [r[0] for r in rows] == ["X", "N"]

    def test_best_chunk_lower_index_on_tie(self, monkeypatch):
        """Chunk selection happens in SQL (char_length ASC, chunk ASC); the
        canned outer row's chunk flows into provenance unchanged."""
        import datetime as _dt
        rows = self._run(monkeypatch, [],
                         [_FakeRow("X", "Protokoll", None,
                                   date=_dt.datetime(2026, 1, 1),
                                   chunk_index=0)])
        assert rows[0][4] == 0


# ---------------------------------------------------------------------------
# Term-rank signal (change: add-bm25-hybrid-search)
# ---------------------------------------------------------------------------
class TestBm25RecallConfig:
    """Adoption gate + hard kill switch + weight/calibration plumbing."""

    @pytest.fixture(autouse=True)
    def _env_isolation(self, monkeypatch):
        # fixture guard: enumerate every env knob the module + config read;
        # config resolution is lru-cached -> clear after every mutation
        from src.instanceConfig import clear_cache

        monkeypatch.delenv("RISKI_BM25_RECALL", raising=False)
        monkeypatch.delenv("RISKI_SEARCH__BM25_RECALL", raising=False)
        monkeypatch.delenv("RISKI_SEARCH__WEIGHTED_FUSION", raising=False)
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        clear_cache()
        yield
        clear_cache()

    def test_default_gate_is_off(self):
        from src.instanceConfig import section
        from src.search.pgHybridSearch import _bm25_recall_enabled

        assert section("search").get("bm25_recall", False) is False
        assert _bm25_recall_enabled() is False

    def test_env_overlay_enables(self, monkeypatch):
        from src.instanceConfig import section
        from src.search.pgHybridSearch import _bm25_recall_enabled

        monkeypatch.setenv("RISKI_SEARCH__BM25_RECALL", "true")
        assert section("search").get("bm25_recall") is True
        assert _bm25_recall_enabled() is True

    def test_hard_kill_switch_wins(self, monkeypatch):
        from src.search.pgHybridSearch import _bm25_recall_enabled

        monkeypatch.setenv("RISKI_SEARCH__BM25_RECALL", "true")
        monkeypatch.setenv("RISKI_BM25_RECALL", "0")
        assert _bm25_recall_enabled() is False

    def test_weights_carry_bm25_slot(self):
        from src.search.pgHybridSearch import _search_weights

        weights = _search_weights()
        assert isinstance(weights, list) and len(weights) == 4
        assert weights[3] == 0.8  # medium slot default

    def test_norm_b25_bounds_and_degenerate(self):
        from src.search.pgHybridSearch import _norm_b25

        cal = {"bm25_floor": 0.02, "bm25_ceiling": 0.25}
        assert _norm_b25(0.02, cal) == 0.0
        assert _norm_b25(0.25, cal) == 1.0
        assert _norm_b25(0.50, cal) == 1.0    # clamped above ceiling
        assert _norm_b25(0.00, cal) == 0.0    # clamped below floor
        assert 0.0 < _norm_b25(0.10, cal) < 1.0
        # degenerate ceiling (<= floor) must not divide by zero
        assert _norm_b25(0.99, {"bm25_floor": 0.9, "bm25_ceiling": 0.9}) == 1.0


class TestBm25QueryShape:
    """Compiled-SQL shape + guards on a captured connector; the modules
    ``Table`` factory is stubbed so no reflection is attempted."""

    def _run(self, monkeypatch, query, results=None, extra_where=None,
             stop_terms=None):
        import src.search.pgHybridSearch as h
        from sqlalchemy import Column, Integer, MetaData, Table, Text
        import sqlalchemy as sa

        chunks = Table("File_chunks", MetaData(),
                       Column("file_sid", Integer),
                       Column("chunk_index", Integer),
                       Column("text_tsv", Text))
        file_tbl = Table("File", MetaData(),
                         Column("oparlKey", sa.String),
                         Column("sid", Integer))

        real_table = h.Table

        def table_factory(name, *a, **kw):
            return chunks if name == "File_chunks" else real_table(name, *a, **kw) \
                if name != "File" else file_tbl

        monkeypatch.setattr(h, "Table", table_factory)
        conn = FakeConn(results=[results or []])
        rows = h.bm25_candidates(conn, query, file_tbl, 10,
                                 extra_where=extra_where,
                                 stop_terms=stop_terms or [])
        return rows, conn

    def test_stop_word_only_query_runs_no_statement(self, monkeypatch):
        rows, conn = self._run(monkeypatch, "Karlsruhe",
                               stop_terms=["Karlsruhe", "Stadt"])
        assert rows == []
        assert conn.statements == []

    def test_statement_shape(self, monkeypatch):
        rows, conn = self._run(monkeypatch, "Bebauungsplan Satzung",
                               results=[("9", 0.5, 2)])
        assert rows == [("9", 0.5, 2)]
        comp = conn.statements[0].compile()
        compiled = str(comp).lower()
        assert "websearch_to_tsquery" in compiled
        assert "ts_rank_cd" in compiled
        assert "@@" in compiled
        assert "text_tsv" in compiled
        assert "file_chunks" in compiled
        assert "file_sid" in compiled
        # regconfig + query text arrive as bound params
        params = str(dict(comp.params or {}))
        assert "german" in params
        assert "bebauungsplan satzung" in params

    def test_extra_where_threads_through(self, monkeypatch):
        import sqlalchemy as sa

        rows, conn = self._run(
            monkeypatch, "Bebauungsplan Satzung",
            results=[("7", 0.1, 0)],
            extra_where=[sa.literal_column("1=1")],
            stop_terms=[])
        assert rows == [("7", 0.1, 0)]
        compiled = str(conn.statements[0].compile()).lower()
        assert "1=1" in compiled

    def test_best_rank_wins_per_file_tie_lowest_chunk(self, monkeypatch):
        rows, _conn = self._run(
            monkeypatch, "Bebauungsplan Satzung",
            results=[
                # (oparlKey, rank, chunk_index) — order as sent by SQL
                ("8", 0.10, 3),
                ("8", 0.20, 1),   # better rank, same file -> wins
                ("8", 0.20, 0),   # tie on rank, LOWER chunk -> wins
                ("5", 0.30, 0),   # top overall stays first
                ("8", 0.15, 5),   # worse duplicates collapse away
            ],
            stop_terms=[])
        assert [r[0] for r in rows] == ["5", "8"]
        best8 = next(r for r in rows if r[0] == "8")
        assert best8[1] == 0.20 and best8[2] == 0  # tie -> lowest chunk


class TestBm25Wiring:
    """hybrid_candidates threads the gate into _table_recall and merges
    bm25 provenance per candidate (stubbed recall, mirrors phrase wiring)."""

    @pytest.fixture(autouse=True)
    def _env_isolation(self, monkeypatch):
        from src.instanceConfig import clear_cache

        monkeypatch.delenv("RISKI_BM25_RECALL", raising=False)
        monkeypatch.delenv("RISKI_SEARCH__BM25_RECALL", raising=False)
        monkeypatch.delenv("RISKI_INSTANCE_CONFIG", raising=False)
        clear_cache()
        yield
        clear_cache()

    def _run_hybrid(self, query, b25_rk, monkeypatch, b25_chunk=None,
                    signals=None):
        import src.search.pgHybridSearch as h

        captured = {}

        def fake_recall(conn, table, *a, **kw):
            captured["use_bm25"] = kw.get("use_bm25")
            captured.setdefault("tables", []).append(table)
            if table == "File":
                return (table, {"K1": 1.5}, None,
                        {"K1": 0.9}, [], [], {}, {}, {}, list(b25_rk),
                        b25_rk, b25_chunk or {}, {}, {}, {})
            return (table, {}, None, {}, [], [], {}, {}, {}, [], {}, {},
                    {}, {}, {})

        class _FakeEngine:
            def connect(self):
                import contextlib

                return contextlib.nullcontext(None)

        class _FakeConn(FakeConn):
            @property
            def engine(self):
                return _FakeEngine()

        monkeypatch.setattr(h, "_table_recall", fake_recall)
        out = h.hybrid_candidates(_FakeConn(), query, [0.01] * 1024, top_k=5,
                                  signals=signals or {"lexical": True,
                                                      "name_vectors": False,
                                                      "content_vectors": False})
        return out, captured

    def test_gate_off_by_default(self, monkeypatch):
        _out, captured = self._run_hybrid("Bebauungsplan Satzung", {},
                                          monkeypatch)
        assert captured["use_bm25"] is False

    def test_explicit_signal_true_wins_over_gate(self, monkeypatch):
        from src.instanceConfig import clear_cache

        clear_cache()
        _out, captured = self._run_hybrid(
            "Bebauungsplan Satzung", {}, monkeypatch,
            signals={"lexical": True, "name_vectors": False,
                     "content_vectors": False, "bm25": True})
        assert captured["use_bm25"] is True

    def test_explicit_signal_false_wins_over_gate(self, monkeypatch):
        from src.instanceConfig import clear_cache

        monkeypatch.setenv("RISKI_SEARCH__BM25_RECALL", "true")
        clear_cache()
        _out, captured = self._run_hybrid(
            "Bebauungsplan Satzung", {}, monkeypatch,
            signals={"lexical": True, "name_vectors": False,
                     "content_vectors": False, "bm25": False})
        assert captured["use_bm25"] is False

    def test_bm25_provenance_merges_into_signals(self, monkeypatch):
        from src.instanceConfig import clear_cache

        clear_cache()
        out, _captured = self._run_hybrid(
            "Bebauungsplan Satzung", {"K1": 0.3},
            monkeypatch, b25_chunk={"K1": 4},
            signals={"lexical": True, "name_vectors": False,
                     "content_vectors": False, "bm25": True})
        ent = [m for m in out["matched_entities"] if m["id"] == "File_K1"]
        assert ent, "File candidate present"
        sig = ent[0]["signals"]
        assert sig["bm25"] == 0.3
        assert sig["bm25_chunk"] == 4


class TestBm25LiveRecall:
    """Live read-only tests (real DB, no embedding API): AND-semantics,
    provenance, latency guard. Skipped when the tsvector column is absent
    (pre-migration DB)."""

    @pytest.fixture(scope="class")
    def conn(self):
        from sqlalchemy import text as _text

        from src.db import get_engine

        engine = get_engine()
        with engine.connect() as c:
            col = c.execute(_text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='File_chunks' AND column_name='text_tsv'"
            )).fetchone()
            if not col:
                pytest.skip("text_tsv column absent — run "
                            "scripts/bm25_tsv_migrate.py first")
            yield c

    def test_multi_term_query_returns_provenance(self, conn):
        from src.search.pgHybridSearch import hybrid_candidates

        hyb = hybrid_candidates(
            conn, "Ortschaftsrat Niederschrift Grötzingen 2024",
            [0.01] * 1024, top_k=20,
            signals={"lexical": True, "name_vectors": True,
                     "content_vectors": True, "bm25": True})
        hits = [c for c in hyb["file_candidates"]
                if c["signals"].get("bm25") is not None]
        assert hits, "expected bm25 provenance on at least one candidate"
        for c in hits:
            assert isinstance(c["signals"]["bm25"], float)
            assert "bm25_chunk" in c["signals"]

    def test_disabled_signal_leaves_no_provenance(self, conn):
        from src.search.pgHybridSearch import hybrid_candidates

        hyb = hybrid_candidates(
            conn, "Ortschaftsrat Niederschrift Grötzingen 2024",
            [0.01] * 1024, top_k=20,
            signals={"lexical": True, "name_vectors": True,
                     "content_vectors": True, "bm25": False})
        assert not [c for c in hyb["file_candidates"]
                    if "bm25" in c["signals"]]

    def test_all_terms_match_beats_absence(self, conn):
        # AND semantics: every returned candidate's file text contains
        # BOTH terms; partial matches are excluded entirely (spec scenario
        # satisfied via exclusion).
        from sqlalchemy import text as _text

        from src.search.pgHybridSearch import bm25_candidates

        from sqlalchemy import MetaData, Table

        tbl = Table("File", MetaData(), autoload_with=conn)
        rows = bm25_candidates(conn, "Bebauungsplan Satzung", tbl, 5)
        assert len(rows) >= 2
        for key, _r, _c in rows:
            hit = conn.execute(_text(
                'SELECT count(*) FROM "File_chunks" c '
                'JOIN "File" f ON c."file_sid" = f.sid '
                'WHERE f."oparlKey" = :k '
                "AND c.text_pii ILIKE '%bebauungsplan%' "
                "AND c.text_pii ILIKE '%satzung%' LIMIT 1"), {"k": key}
            ).scalar()
            assert hit, f"file {key} lacks a both-terms chunk"

    def test_candidate_latency_is_index_backed(self, conn):
        import time as _time

        from src.search.pgHybridSearch import bm25_candidates

        from sqlalchemy import MetaData, Table

        tbl = Table("File", MetaData(), autoload_with=conn)
        t0 = _time.time()
        bm25_candidates(conn, "Bebauungsplan öffentliche Auslegung Satzung",
                        tbl, 100)
        assert _time.time() - t0 < 2.0, "per_signal=100 must stay index-backed"
