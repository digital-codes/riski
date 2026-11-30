"""Unit tests for the PII-masked text mirrors (change: mask-pii-text):
vocabulary builder, length-preserving masking, idempotent backfill."""

import pytest
from sqlalchemy import create_engine, inspect, text

from src.update.pgPiiMask import (
    backfill_chunks,
    backfill_teasers,
    build_vocabulary,
    ensure_columns,
    load_vocabulary,
    mask_text,
    run_backfill,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def conn():
    """In-memory SQLite with the raw (pre-change) schema."""
    engine = create_engine("sqlite://")
    c = engine.connect()
    c.execute(text('CREATE TABLE "File" ('
                   'sid INTEGER PRIMARY KEY, id TEXT, "oparlKey" TEXT, '
                   'teaser TEXT)'))
    c.execute(text('CREATE TABLE "File_chunks" ('
                   'file_sid INTEGER, chunk_index INTEGER, '
                   'char_start INTEGER, char_end INTEGER, text TEXT, '
                   'PRIMARY KEY (file_sid, chunk_index))'))
    c.execute(text('CREATE TABLE "Person" ('
                   '"name" TEXT, givenname TEXT, familyname TEXT)'))
    c.commit()
    yield c
    c.close()
    engine.dispose()


PERSON_ROWS = [
    ("Dr. Hans Müller", "Hans", "Müller"),
    ("Maria von der Leyen", "Maria", "von der Leyen"),
    ("Ute Schneider", "Ute", "Schneider"),
]


class TestBuildVocabulary:
    def test_full_names_with_titles_stripped(self):
        vocab = build_vocabulary(PERSON_ROWS)
        assert "Hans Müller" in vocab
        assert "Dr. Hans Müller" not in vocab
        assert "Maria von der Leyen" in vocab
        assert "Ute Schneider" in vocab

    def test_givenname_familyname_concatenation(self):
        # name deviates from the parts → concatenation still covered
        vocab = build_vocabulary([("Ratsmitglied X", "Anna", "Schmidt")])
        assert "Anna Schmidt" in vocab

    def test_qualifying_parts_included(self):
        vocab = build_vocabulary(PERSON_ROWS)
        assert "Müller" in vocab          # istitle, >= 4
        assert "Schneider" in vocab
        assert "Maria" in vocab
        assert "Leyen" in vocab           # last token of "von der Leyen"

    def test_short_and_lowercase_parts_excluded(self):
        vocab = build_vocabulary(PERSON_ROWS)
        assert "Ute" not in vocab         # < 4 chars
        assert "der" not in vocab

    def test_role_title_fields_not_read(self):
        # the vocabulary source tuple carries neither formofaddress nor
        # affix — generic address forms and role titles ("Oberbürgermeister",
        # "Erste Bürgermeisterin" in the affix field) can never enter the
        # vocabulary (design D2, corrected after live smoke test)
        vocab = build_vocabulary([("Hans Müller", "Hans", "Müller")])
        assert "Herr" not in vocab
        assert "Frau" not in vocab
        assert "Bürgermeister" not in vocab

    def test_sorted_longest_first(self):
        vocab = build_vocabulary(PERSON_ROWS)
        assert vocab == sorted(vocab, key=len, reverse=True)

    def test_empty_rows(self):
        assert build_vocabulary([]) == []


class TestMaskText:
    @pytest.fixture()
    def vocab(self):
        return build_vocabulary(PERSON_ROWS)

    def test_length_and_offsets_preserved(self, vocab):
        src = "Antrag von Hans Müller und Maria von der Leyen (Anlage 2)."
        out = mask_text(src, vocab)
        assert len(out) == len(src)
        # each name at the same position, same length, all "X"
        for name in ("Hans Müller", "Maria von der Leyen"):
            start = src.index(name)
            assert out[start:start + len(name)] == "X" * len(name)

    def test_longest_first_single_run(self, vocab):
        src = "Bericht von Hans Müller"
        out = mask_text(src, vocab)
        assert "XXXXX Müller" not in out       # no partial masking
        assert src.replace("Hans Müller", "X" * len("Hans Müller")) == out

    def test_word_boundary_keeps_compounds(self, vocab):
        src = "Die Müllerstraße bleibt und Herr Müller geht."
        out = mask_text(src, vocab)
        assert "Müllerstraße" in out           # substring inside a word
        assert "Herr XXXXXX geht" in out       # bare name masked (6 chars)

    def test_case_sensitive(self):
        out = mask_text("Der MANN im Mond und Herr Mann",
                        build_vocabulary([("Mann", None, "Mann")]))
        assert "MANN" in out                   # ALL-CAPS untouched
        assert "Herr XXX" in out

    def test_no_match_verbatim(self, vocab):
        src = "Kein Name hier."
        assert mask_text(src, vocab) == src

    def test_empty_vocabulary_fail_open(self):
        src = "Hans Müller"
        assert mask_text(src, []) == src

    def test_none_passes_through(self, vocab):
        assert mask_text(None, vocab) is None


class TestBackfill:
    def _seed(self, c):
        c.execute(text('INSERT INTO "Person" VALUES '
                       '(:n, :g, :f)'),
                  [{"n": "Dr. Hans Müller", "g": "Hans", "f": "Müller"},
                   {"n": "Ute Schneider", "g": "Ute", "f": "Schneider"}])
        c.execute(text('INSERT INTO "File" (sid, id, "oparlKey", teaser) '
                       'VALUES (1, \'f1\', \'oparl:1\', :t), '
                       '(2, \'f2\', \'oparl:2\', NULL), '
                       '(3, \'f3\', \'oparl:3\', :t3)'),
                  {"t": "Teaser über Hans Müller.", "t3": ""})
        c.execute(text('INSERT INTO "File_chunks" VALUES '
                       '(1, 1, 0, 23, :t1), (1, 2, 23, 40, :t2), '
                       '(2, 0, 0, 12, :t3)'),
                  {"t1": "Antrag von Hans Müller", "t2": " und Ute Schneider",
                   "t3": "Kurz notiert"})
        c.commit()

    def test_ensure_columns_idempotent(self, conn):
        self._seed(conn)
        ensure_columns(conn)
        cols_chunks = {c["name"] for c in inspect(conn).get_columns("File_chunks")}
        cols_file = {c["name"] for c in inspect(conn).get_columns("File")}
        assert "text_pii" in cols_chunks
        assert "teaser_pii" in cols_file
        ensure_columns(conn)  # second run: no error

    def test_backfill_builds_mirrors(self, conn):
        self._seed(conn)
        n_chunks, n_teasers = run_backfill(conn)
        assert (n_chunks, n_teasers) == (3, 1)
        row = conn.execute(text('SELECT text, text_pii FROM "File_chunks" '
                                'WHERE file_sid = 1 AND chunk_index = 1'
                                )).first()
        assert len(row.text_pii) == len(row.text)
        assert "Hans Müller" not in row.text_pii
        assert row.text_pii.startswith("Antrag von ")
        teaser = conn.execute(text('SELECT teaser, teaser_pii FROM "File" '
                                   'WHERE sid = 1')).first()
        assert len(teaser.teaser_pii) == len(teaser.teaser)
        assert "Hans" not in teaser.teaser_pii

    def test_null_teaser_keeps_null_mirror(self, conn):
        self._seed(conn)
        run_backfill(conn)
        row = conn.execute(text('SELECT teaser, teaser_pii FROM "File" '
                                'WHERE sid = 2')).first()
        assert row.teaser is None and row.teaser_pii is None
        empty = conn.execute(text('SELECT teaser, teaser_pii FROM "File" '
                                  'WHERE sid = 3')).first()
        assert empty.teaser == "" and empty.teaser_pii is None

    def test_rerun_is_noop(self, conn):
        self._seed(conn)
        run_backfill(conn)
        assert run_backfill(conn) == (0, 0)

    def test_length_mismatch_repicked(self, conn):
        self._seed(conn)
        run_backfill(conn)
        conn.execute(text('UPDATE "File_chunks" SET text_pii = \'zu kurz\' '
                          'WHERE file_sid = 2'))
        conn.commit()
        n_chunks, _ = run_backfill(conn)
        assert n_chunks == 1
        fixed = conn.execute(text('SELECT text, text_pii FROM "File_chunks" '
                                  'WHERE file_sid = 2')).first()
        assert len(fixed.text_pii) == len(fixed.text)

    def test_force_rebuilds_all(self, conn):
        self._seed(conn)
        run_backfill(conn)
        # a stale (wrong but same-length) mirror is invisible to the
        # incremental run — only --force rebuilds it
        conn.execute(text('UPDATE "File_chunks" SET text_pii = '
                          'replace(text, \'ü\', \'u\') '
                          'WHERE file_sid = 1 AND chunk_index = 1'))
        conn.commit()
        assert run_backfill(conn) == (0, 0)
        n_chunks, n_teasers = run_backfill(conn, force=True)
        assert (n_chunks, n_teasers) == (3, 1)
        row = conn.execute(text('SELECT text_pii FROM "File_chunks" '
                                'WHERE file_sid = 1 AND chunk_index = 1'
                                )).first()
        assert row.text_pii == "Antrag von XXXXXXXXXXX"

    def test_limit_per_table(self, conn):
        self._seed(conn)
        n_chunks, n_teasers = run_backfill(conn, limit=1)
        assert n_chunks == 1 and n_teasers <= 1

    def test_load_vocabulary_from_person(self, conn):
        self._seed(conn)
        vocab = load_vocabulary(conn)
        assert "Hans Müller" in vocab and "Schneider" in vocab
        assert "Ute" not in vocab
