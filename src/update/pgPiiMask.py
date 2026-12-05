#!/usr/bin/env python3
"""
pgPiiMask.py - build the PII-masked text mirrors (change: mask-pii-text)

Usage:
    python -m src.update.pgPiiMask              # incremental backfill
    python -m src.update.pgPiiMask --force      # rebuild ALL mirrors
    python -m src.update.pgPiiMask --limit 50   # cap rows per table

Maintains ``File_chunks.text_pii`` and ``File.teaser_pii``: verbatim mirrors
of ``text`` / ``teaser`` in which every literal occurrence of a ``Person``
name is replaced by a same-length run of "X" characters, so chunk offsets
(``char_start``/``char_end``) stay valid (``LENGTH(text_pii) = LENGTH(text)``).

Vocabulary (design D2): built from the Person name fields ``name``,
``givenname``, ``familyname`` — full display names always, plus title-cased
parts of >= 4 characters; generic address forms (``formofaddress``: "Herr",
"Frau") and role-title affixes (``affix``: "Oberbürgermeister",
"Erste Bürgermeisterin" — the OParl affix field carries role strings in this
dataset, not name particles) are excluded as non-identifying.

Person-privacy mode (change: person-privacy-port): after the DB migration
drops the legacy name columns, the vocabulary is built from the DECRYPTED
``"Person_meta"`` display names instead (credentialed connection +
``PERSON_NAME_PRIVATE_KEY``, decrypted strictly in memory). Neither the
table nor the reveal key available → verbatim-copy mirrors (fail open)
with a LOUD degradation warning.

Pipeline purity (unified-update-pipeline D11): the update path keeps
consuming and writing RAW text — the mirrors are derived copies consumed
only by the result summarizer when ``pii.use_pii_text`` is enabled.
"""

import argparse
import re
import time

# Dual-mode import support: runnable as ``python -m src.update.pgPiiMask``
# and directly as a script (``python src/update/pgPiiMask.py``).
try:
    import _bootstrap  # noqa: F401  (script mode: puts repo root on sys.path)
except ImportError:
    pass

from sqlalchemy import inspect, text

from src.db import get_engine, get_logger

log = get_logger("pgPiiMask")

BATCH_SIZE = 500
PROGRESS_EVERY_S = 15

# title/address prefix stripper — same conventions as the request-path
# person vocabulary (person_names() in src/search/pgResultSummarizer.py);
# copied rather than imported so the update layer stays independent of the
# search layer (pipeline purity).
_TITLE_STRIP_RE = re.compile(
    r"^(?:\s*(?:[Dd][Rr]\.|[Pp]rof\.|[Dd]r\.|[Dd]ipl\.|"
    r"[Dd]ipl\.?[Dd]-?Ing\.?|[Dd]r\.-Ing\.|[Ii]ng\.|"
    r"[Oo]berbürgermeister|Bürgermeister|Stadtrat|Stadträtin|"
    r"[Pp]räsident(?:in)?|[Mm]ayor|[Pp]rofessor))"
    r"[. ]*\s*(?:[Dd][Rr]\.?[. ]*|-[\s.]*)*")

# word-boundary lookarounds over German letters (incl. umlauts/ß) — a name
# match must not sit inside a longer word ("Müller" in "Müllerstraße")
_LOOKBEHIND = r"(?<![A-Za-zÄÖÜäöüß])"
_LOOKAHEAD = r"(?![A-Za-zÄÖÜäöüß])"

# token scan for the fast single-token pass (same letter class as the
# lookarounds → identical word boundaries)
_TOKEN_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+")
_LETTERS_ONLY_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+\Z")
_PURE_MULTI_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+(?: [A-Za-zÄÖÜäöüß]+)*\Z")

# classified vocabulary cache: the vocabulary list is built ONCE per run
# (load_vocabulary) and never mutated — identity comparison (`is`) avoids
# re-classifying 1700+ entries per row AND is immune to id() reuse after
# garbage collection (an id()-keyed cache once served a stale empty
# classification for a fresh list — differential tests caught it).
_VOCAB_CACHE = {"vocab": None, "singles": None, "multis": None,
                "exotic": None, "alt": None}


def _classify(vocabulary: list[str]) -> None:
    """Split the vocabulary for the hybrid matcher: single-token names
    (set lookup on the token scan), pure multi-token names (n-gram token
    join with literal-span verification), and exotic multi-token names
    (hyphens/accents/other punctuation — small alternation regex)."""
    singles: set[str] = set()
    multis: set[str] = set()
    exotic: list[str] = []
    for name in vocabulary:
        if _LETTERS_ONLY_RE.fullmatch(name):
            singles.add(name)
        elif _PURE_MULTI_RE.fullmatch(name):
            multis.add(name)
        else:
            exotic.append(name)
    _VOCAB_CACHE["vocab"] = vocabulary
    _VOCAB_CACHE["singles"] = singles
    _VOCAB_CACHE["multis"] = multis
    _VOCAB_CACHE["exotic"] = exotic
    _VOCAB_CACHE["alt"] = ("|".join(re.escape(n) for n in
                                    sorted(exotic, key=len, reverse=True))
                           if exotic else None)


def _mask_text_fast(source: str, singles: set, multis: set,
                    exotic_alt: str | None) -> str:
    """Length-preserving masking, semantically identical to the combined
    longest-first alternation but O(text) instead of O(text × names):
    (1) n-gram token join for pure multi-token names (literal-span
    verified), (2) small alternation for exotic multi-token names,
    (3) single-token set lookup over the letter-token scan. Multi-token
    passes run FIRST so whole names win over their parts (longest-first
    semantics); spans are union-merged (sorted — they come from two
    independent passes); replacement X-runs are never names themselves."""
    spans: list[tuple[int, int]] = []
    if multis:
        tokens = list(_TOKEN_RE.finditer(source))
        texts = [t.group(0) for t in tokens]
        max_k = max(len(n.split(" ")) for n in multis)
        i = 0
        while i < len(tokens):
            for k in range(min(max_k, len(tokens) - i), 1, -1):
                key = " ".join(texts[i:i + k])
                if key in multis:
                    s, e = tokens[i].start(), tokens[i + k - 1].end()
                    if source[s:e] == key:  # exact literal form (spacing!)
                        spans.append((s, e))
                        i += k
                        break
            else:
                i += 1
    if exotic_alt:
        for m in re.finditer(_LOOKBEHIND + "(?:" + exotic_alt + ")"
                             + _LOOKAHEAD, source):
            spans.append((m.start(), m.end()))
    spans.sort()
    merged: list[list[int]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    out = []
    pos = 0
    for s, e in merged:
        out.append(source[pos:s])
        out.append("X" * (e - s))
        pos = e
    out.append(source[pos:])
    inter = "".join(out)

    def _sub_token(m):
        tok = m.group(0)
        return "X" * len(tok) if tok in singles else tok

    return _TOKEN_RE.sub(_sub_token, inter)


def mask_text(source: str | None, vocabulary: list[str]) -> str | None:
    """Replace every word-boundary occurrence of a vocabulary name with a
    same-length run of "X" (length- and offset-preserving). Case-sensitive
    (design D3); empty vocabulary → verbatim copy (fail open)."""
    if not source or not vocabulary:
        return source
    if _VOCAB_CACHE["vocab"] is not vocabulary:
        _classify(vocabulary)
    return _mask_text_fast(source, _VOCAB_CACHE["singles"],
                           _VOCAB_CACHE["multis"], _VOCAB_CACHE["alt"])


def build_vocabulary(rows) -> list[str]:
    """Masking vocabulary from Person name-field tuples
    ``(name, givenname, familyname)`` — full display names always,
    ``givenname familyname`` concatenations, and title-cased parts of
    >= 4 characters; sorted longest-first so compound names win."""
    names: set[str] = set()
    for name, givenname, familyname in rows:
        full = (name or "").strip()
        if full:
            # strip repeated leading title tokens ("Prof. Dr. X")
            prev = None
            while prev != full:
                prev, full = full, (_TITLE_STRIP_RE.sub("", full) or full)
            names.add(full)
            for tok in re.split(r"\s+", full):
                tok = tok.strip(".,")
                if len(tok) >= 4 and tok.istitle():
                    names.add(tok)
        given = (givenname or "").strip()
        fam = (familyname or "").strip()
        if given and fam:
            names.add(f"{given} {fam}")
        # role-title fields (formofaddress: "Herr", affix: "Oberbürgermeister")
        # are never read — they identify no one and would over-mask
        for part in (given, fam):
            if len(part) >= 4 and part.istitle():
                names.add(part)
    return sorted(names, key=len, reverse=True)


def mask_text(source: str | None, vocabulary: list[str]) -> str | None:
    """Replace every word-boundary occurrence of a vocabulary name with a
    same-length run of "X" (length- and offset-preserving). Case-sensitive
    (design D3); empty vocabulary → verbatim copy (fail open)."""
    if not source or not vocabulary:
        return source
    alternation = "|".join(re.escape(n) for n in sorted(set(vocabulary),
                                                        key=len, reverse=True))
    pattern = re.compile(_LOOKBEHIND + "(?:" + alternation + ")" + _LOOKAHEAD)
    return pattern.sub(lambda m: "X" * (m.end() - m.start()), source)


def _person_has_name_columns(conn) -> bool:
    """True when the legacy plaintext name columns still exist (pre- or
    post-privacy-cutover vocabulary source switch)."""
    inspector = inspect(conn)
    if not inspector.has_table("Person"):
        return False
    cols = {c["name"] for c in inspector.get_columns("Person")}
    return "name" in cols


def load_vocabulary(conn) -> list[str]:
    """Person name-field rows → masking vocabulary (empty on an empty
    table → mirrors become verbatim copies, fail open).

    Dual mode (change: person-privacy-port): with the legacy plaintext
    columns the SQL read stays as before; after the migration cutover the
    vocabulary comes from the DECRYPTED ``"Person_meta"`` display names
    (credentialed read + private key, strictly in-memory)."""
    if not _person_has_name_columns(conn):
        from src.db.rls import person_display_names

        names = person_display_names(conn)
        vocab = build_vocabulary([(n, None, None) for n in names])
        if not vocab:
            log.warning("pgPiiMask: empty Person_meta vocabulary — mirrors "
                        "are verbatim copies (fail open)")
        return vocab
    rows = conn.execute(text(
        'SELECT "name", givenname, familyname FROM "Person"')).all()
    vocab = build_vocabulary([tuple(r) for r in rows])
    if not vocab:
        log.warning("pgPiiMask: empty Person vocabulary — mirrors are "
                    "verbatim copies (fail open)")
    return vocab


def safe_vocabulary(conn) -> list[str]:
    """Fail-open vocabulary for WRITE-TIME masking (change: mask-pii-text):
    empty list when the Person table is missing/unreadable (fresh databases
    before the first sync) — mirrors are verbatim copies then."""
    try:
        return load_vocabulary(conn)
    except Exception as exc:  # noqa: BLE001 - fail open, never block writes
        log.warning("pgPiiMask: vocabulary unavailable (%s) — mirrors are "
                    "verbatim copies", exc)
        return []


def ensure_columns(conn) -> None:
    """Idempotently add ``File_chunks.text_pii`` / ``File.teaser_pii``.
    Inspect-guarded plain ALTER (SQLite test engines lack
    ``ADD COLUMN IF NOT EXISTS``, same approach as pgChunks.ensure_tables)."""
    inspector = inspect(conn)
    if "text_pii" not in {c["name"] for c in inspector.get_columns("File_chunks")}:
        conn.execute(text('ALTER TABLE "File_chunks" ADD COLUMN text_pii TEXT'))
    if "teaser_pii" not in {c["name"] for c in inspector.get_columns("File")}:
        conn.execute(text('ALTER TABLE "File" ADD COLUMN teaser_pii TEXT'))
    conn.commit()


def _progress(label: str, done: int, total: int, t0: float,
              last_print: list) -> None:
    """Time-based progress line (every ~15 s) with rate and ETA."""
    now = time.monotonic()
    if now - last_print[0] < PROGRESS_EVERY_S and done < total:
        return
    rate = done / (now - t0) if now > t0 else 0.0
    eta = (total - done) / rate if rate > 0 else 0
    print(f"[pii-masks] {label} {done}/{total} ({100 * done // total if total else 100}%) "
          f"{rate:.0f} rows/s eta {int(eta // 60):02d}:{int(eta % 60):02d}",
          flush=True)
    last_print[0] = now


def _batch_update(conn, sql: str, params: dict) -> None:
    """One multi-row UPDATE ... FROM (VALUES ...) statement per batch
    (single round trip; supported by PostgreSQL and SQLite >= 3.33)."""
    if params:
        conn.execute(text(sql), params)


def backfill_chunks(conn, vocabulary: list[str], force: bool = False,
                    limit: int | None = None,
                    batch_size: int = BATCH_SIZE) -> int:
    """(Re)build chunk mirrors: rows with a NULL mirror or a length mismatch
    (regenerated chunks are NULL because the chunk INSERT column lists never
    set text_pii); ``force`` rebuilds every row."""
    where = "" if force else \
        "WHERE text_pii IS NULL OR LENGTH(text_pii) <> LENGTH(text)"
    sql = (f'SELECT file_sid, chunk_index, text FROM "File_chunks" {where} '
           'ORDER BY file_sid, chunk_index')
    if limit:
        sql += f" LIMIT {int(limit)}"
    rows = conn.execute(text(sql)).fetchall()
    total = len(rows)
    t0 = time.monotonic()
    last_print = [t0]
    for i in range(0, total, batch_size):
        batch = rows[i:i + batch_size]
        upd_sql = ('WITH v(s, i, tp) AS (VALUES ' + ", ".join(
                       f"(:s{j}, :i{j}, :t{j})" for j in range(len(batch))) +
                   ') UPDATE "File_chunks" AS fc SET text_pii = v.tp '
                   'FROM v WHERE fc.file_sid = v.s AND fc.chunk_index = v.i')
        batch_params: dict = {}
        for j, r in enumerate(batch):
            batch_params[f"s{j}"] = r[0]
            batch_params[f"i{j}"] = r[1]
            batch_params[f"t{j}"] = mask_text(r[2], vocabulary)
        _batch_update(conn, upd_sql, batch_params)
        conn.commit()  # batched: an interrupted run resumes with the rest
        _progress("chunks", min(i + batch_size, total), total, t0, last_print)
    return total


def backfill_teasers(conn, vocabulary: list[str], force: bool = False,
                     limit: int | None = None,
                     batch_size: int = BATCH_SIZE) -> int:
    """(Re)build teaser mirrors; NULL/empty teasers keep a NULL mirror."""
    where = ("WHERE teaser IS NOT NULL AND teaser <> ''"
             if force else
             "WHERE teaser IS NOT NULL AND teaser <> '' "
             "AND (teaser_pii IS NULL OR LENGTH(teaser_pii) <> LENGTH(teaser))")
    sql = f'SELECT sid, teaser FROM "File" {where} ORDER BY sid'
    if limit:
        sql += f" LIMIT {int(limit)}"
    rows = conn.execute(text(sql)).fetchall()
    total = len(rows)
    t0 = time.monotonic()
    last_print = [t0]
    for i in range(0, total, batch_size):
        batch = rows[i:i + batch_size]
        upd_sql = ('WITH v(s, tp) AS (VALUES ' + ", ".join(
                       f"(:s{j}, :t{j})" for j in range(len(batch))) +
                   ') UPDATE "File" AS f SET teaser_pii = v.tp '
                   'FROM v WHERE f.sid = v.s')
        batch_params: dict = {}
        for j, r in enumerate(batch):
            batch_params[f"s{j}"] = r[0]
            batch_params[f"t{j}"] = mask_text(r[1], vocabulary)
        _batch_update(conn, upd_sql, batch_params)
        conn.commit()
        _progress("teasers", min(i + batch_size, total), total, t0, last_print)
    return total


def run_backfill(conn, force: bool = False, limit: int | None = None,
                 batch_size: int = BATCH_SIZE,
                 vocabulary: list[str] | None = None) -> tuple[int, int]:
    """Ensure columns, then backfill both mirrors; returns
    ``(chunks_updated, teasers_updated)``."""
    ensure_columns(conn)
    if vocabulary is None:
        vocabulary = load_vocabulary(conn)
    n_chunks = backfill_chunks(conn, vocabulary, force=force,
                               limit=limit, batch_size=batch_size)
    n_teasers = backfill_teasers(conn, vocabulary, force=force,
                                 limit=limit, batch_size=batch_size)
    return n_chunks, n_teasers


def parse_args():
    p = argparse.ArgumentParser(
        description="Build PII-masked text mirrors (File_chunks.text_pii, "
                    "File.teaser_pii) from the Person name vocabulary")
    p.add_argument("--force", action="store_true",
                   help="rebuild ALL mirrors (needed after Person imports "
                        "changed names — length checks cannot detect those)")
    p.add_argument("--limit", type=int, default=None,
                   help="process at most N rows per table")
    p.add_argument("--batch-size", type=int, default=BATCH_SIZE,
                   help=f"rows per commit batch (default {BATCH_SIZE})")
    return p.parse_args()


def main():
    args = parse_args()
    engine = get_engine()
    with engine.connect() as conn:
        n_chunks, n_teasers = run_backfill(
            conn, force=args.force, limit=args.limit,
            batch_size=args.batch_size)
    mode = "force" if args.force else "incremental"
    print(f"Done ({mode}): {n_chunks} chunk mirrors, {n_teasers} teaser "
          f"mirrors written")


if __name__ == "__main__":
    main()
