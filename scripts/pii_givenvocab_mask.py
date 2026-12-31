#!/usr/bin/env python
"""Final deterministic pass: mask remaining Person-table given names.

Why: spaCy NER + LLM recall miss BARE GIVEN-NAME mentions ('Antrag der
Stadträtin Bettina Lisbach' with surname unmasked/erased, or given name
alone in table cells). The structured OParL columns Person.givenname /
familyname provide an authoritative vocabulary; given names are
unambiguous person evidence (unlike surnames, which collide with
street/common words), so a vocabulary regex outside street compounds is
low-risk. Surnames stay with the NER/LLM pipeline (documented residual).

Person-privacy mode (change: person-privacy-port): after the DB migration
dropped the legacy name columns, the vocabulary is built from the
DECRYPTED "Person_meta" display names on a CREDENTIALED connection
(app.access_level = 999 + PERSON_NAME_PRIVATE_KEY); given-name mode uses
the first display token, family-name mode the last one. Decrypted names
exist only in memory.

Write policy (unchanged): only *_pii mirrors are updated, 1:1 length.
Usage:
  .venv/bin/python scripts/pii_givenvocab_mask.py --chunk --apply --csv out.csv
  .venv/bin/python scripts/pii_givenvocab_mask.py --file  --csv out.csv   # dry run
"""
import argparse
import csv
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pii_person_mask as ppm


def _person_has_name_columns(conn) -> bool:
    """True while the legacy plaintext name columns exist (pre-cutover).
    Accepts raw psycopg2 connections (production) and SQLAlchemy test
    connections."""
    cur_factory = getattr(conn, "cursor", None)
    if cur_factory is not None:
        cur = cur_factory()
        cur.execute("SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'Person'")
        return "name" in {r[0] for r in cur.fetchall()}
    from sqlalchemy import inspect
    insp = inspect(conn)
    if not insp.has_table("Person"):
        return False
    return "name" in {c["name"] for c in insp.get_columns("Person")}


def load_display_names(conn) -> list[str]:
    """Person-privacy mode (change: person-privacy-port): the only person
    name source is the DECRYPTED ``"Person_meta"`` display names. The
    connection is stamped with the personal-data credential (FORCE RLS
    binds the owner too); decrypted values exist ONLY in memory — no log
    or file ever receives them."""
    from src import privacy
    from sqlalchemy import text as sa_text

    def _fetch(cur_exec):
        cur_exec("SELECT set_config('app.access_level', '999', false)")
        return cur_exec('SELECT m.name_encrypted, p.deleted FROM '
                        '"Person_meta" m JOIN "Person" p ON p.sid = '
                        'm."person_sid"').fetchall()

    cur_factory = getattr(conn, "cursor", None)
    if cur_factory is not None:  # raw psycopg2 (production)
        cur = cur_factory()
        rows = _fetch(cur.execute)
    else:  # SQLAlchemy test connection
        if conn.dialect.name == "postgresql":
            rows = _fetch(conn.execute)
        else:

            def _skip(_sql):
                return conn  # sqlite: no credential machinery

            rows = conn.execute(sa_text(
                'SELECT m.name_encrypted, p.deleted FROM "Person_meta" m '
                'JOIN "Person" p ON p.sid = m."person_sid"')).all()
    env = dict(os.environ)
    names: list[str] = []
    for ct, _deleted in rows:
        name = privacy.decrypt_name(ct, env)
        if name:
            names.append(name)
    return names


def _strip_titles(display: str) -> str:
    """Repeated leading address/title tokens (same conventions as the
    masking vocabulary)."""
    from src.update.pgPiiMask import _TITLE_STRIP_RE
    full = display.strip()
    prev = None
    while prev != full:
        prev, full = full, (_TITLE_STRIP_RE.sub("", full) or full)
    return full


def _privacy_vocab_parts(conn, family_mode: bool, label: str) -> list[str]:
    """Vocabulary parts from decrypted display names: the FIRST
    title-cased token is the given-name candidate (>= 2 tokens only —
    single-token displays are family-only, mirroring the structured
    columns' semantics), the LAST token the family-name candidate
    (particles like 'van der Berg' reduce to their capitalized piece,
    exactly like the structured familyname split did)."""
    parts: set[str] = set()
    piece_re = re.compile(r"[A-ZÄÖÜ][a-zäöüß-]{2,}\Z")
    for display in load_display_names(conn):
        tokens = [t for t in re.split(r"[\s/,]+", _strip_titles(display)) if t]
        if family_mode:
            candidates = tokens[-1:] if tokens else []
        else:
            candidates = tokens[:1] if len(tokens) >= 2 else []
        for piece in candidates:
            if piece_re.fullmatch(piece):
                parts.add(piece)
    print(f"[givenvocab] privacy-mode {label} vocabulary parts: {len(parts)}")
    return sorted(parts, key=len, reverse=True)


def build_vocab(conn):
    if not _person_has_name_columns(conn):
        return _privacy_vocab_parts(conn, family_mode=False, label="given")
    cur = conn.cursor()
    cur.execute('SELECT givenname FROM "Person" '
                "WHERE givenname IS NOT NULL AND length(givenname) >= 3")
    parts = set()
    for (gn,) in cur.fetchall():
        for piece in re.split(r"[\s,]+", gn):
            if re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß-]{2,}", piece):
                parts.add(piece)
    print(f"[givenvocab] vocabulary parts: {len(parts)}")
    return sorted(parts, key=len, reverse=True)


def build_vocab_family(conn):
    """Vocabulary from structured family names (incl. tolerated junk:
    stray institution nouns amount to a handful of occurrences and the
    erasure policy prefers masking)."""
    if not _person_has_name_columns(conn):
        return _privacy_vocab_parts(conn, family_mode=True, label="family")
    cur = conn.cursor()
    cur.execute('SELECT familyname FROM "Person" WHERE familyname IS NOT NULL '
                "AND familyname <> '' AND (deleted IS NOT TRUE)")
    parts = set()
    for (fam,) in cur.fetchall():
        for piece in re.split(r"[\s/,]+", fam):
            if re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß-]{2,}", piece):
                parts.add(piece)
    print(f"[givenvocab] family vocabulary parts: {len(parts)}")
    return sorted(parts, key=len, reverse=True)


def _exact_vocab_token(text, s, e, vocab_set):
    """True when the match is a single vocabulary token without hyphen
    continuation into neighbouring words: structured person names from
    the vocabulary outrank the street-suffix collision (-bach/-berg
    endings, e.g. 'Kalmbach', 'Lisbach')."""
    if text[s:e] not in vocab_set:
        return False
    before = text[s - 1] if s > 0 else " "
    after = text[e] if e < len(text) else " "
    return before not in "-\u2011" and after not in "-\u2011"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", action="store_true")
    ap.add_argument("--chunk", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--sid", type=int, default=None,
                    help="row-scoped run: only this File sid (File: that "
                         "teaser row; File_chunks: all chunks of that file)")
    ap.add_argument("--csv", default=None)
    ap.add_argument("--surnames", action="store_true",
                    help="build the vocabulary from Person.familyname "
                         "(boundary + genitive-s + capital-compound match) "
                         "instead of Person.givenname")
    ap.add_argument("--all-chars", action="store_true",
                    help="also mask inside long X-free runs regardless")
    args = ap.parse_args(argv)
    table = "File" if args.file else "File_chunks"
    col = "teaser_pii" if args.file else "text_pii"
    keys = ('"sid"',) if args.file else ('"file_sid"', '"chunk_index"')
    if not args.file and not args.chunk:
        ap.error("choose --file or --chunk")

    conn = ppm._open_conn()
    parts = build_vocab_family(conn) if args.surnames else build_vocab(conn)
    vocab_set = set(parts)
    # given names: plain word-boundary; family names additionally match the
    # attached genitive form ("Mentrups")
    if args.surnames:
        rx = re.compile(
            r"\b(?:" + "|".join(re.escape(p) for p in parts) + r")"
            r"(?:s|'s)?\b")
    else:
        rx = re.compile(
            r"\b(" + "|".join(re.escape(p) for p in parts) + r")\b")
    guards = ppm.GuardStems(ppm.load_location_stems(conn))
    cur = conn.cursor()

    where = f"{col} IS NOT NULL AND {col} <> ''"
    if args.sid is not None:
        sid_key = '"sid"' if args.file else '"file_sid"'
        where += f" AND {sid_key} = {int(args.sid)}"
    order = ", ".join(keys)
    fetch_keys = order
    lim = f" LIMIT {int(args.limit)}" if args.limit else ""
    cur.execute(f"SELECT {fetch_keys}, {col} FROM \"{table}\" WHERE {where} "
                f"ORDER BY {order}{lim}")
    csv_fp = open(args.csv, "w", newline="", encoding="utf-8") if args.csv \
        else None
    wr = csv.writer(csv_fp) if csv_fp else None
    if wr:
        wr.writerow(["table", "key1", "key2"] if not args.file
                    else ["table", "sid"])
    updates, changed = [], 0
    scanned = masked = 0
    stats = {"ok": 0, "street": 0, "shape-reject": 0,
             "masked-over": 0, "err": 0}
    # dedicated cursor for updates: executemany on the iterating cursor
    # invalidates its result set once the flush threshold is hit
    # mid-scan (crash: "no results to fetch")
    upd_cur = conn.cursor()

    def flush():
        if not args.apply or not updates:
            return
        upd_cur.executemany(f"UPDATE \"{table}\" SET {col} = %s WHERE "
                            + (" AND ".join(f"{k} = %s" for k in keys)),
                            [u for u in updates])
        conn.commit()
        updates.clear()

    cur.execute(f"SELECT {fetch_keys}, {col} FROM \"{table}\" WHERE {where} "
                f"ORDER BY {order}{lim}")
    for row in cur:
        pii = row[-1]
        rowkey = (row[0],) if args.file else (row[0], row[1])
        scanned += 1
        hits = []
        for m in rx.finditer(pii):
            s, e = m.start(), m.end()
            # exact family/given-name tokens outrank the street-suffix
            # collision: single-token vocab matches ('Kalmbach'/'Lisbach'
            # end in -bach/-berg-like suffixes) are structured person
            # names, not streams/streets. The guard only protects chains
            # that EXTEND beyond the token (hyphenated compounds) and
            # multi-word matches.
            if not _exact_vocab_token(pii, s, e, vocab_set) and \
                    ppm.is_street_compound(pii, s, e):
                stats["street"] += 1
                continue
            if not ppm._X_RUN.fullmatch(pii[s:e]) and \
                    ppm._X_RUN.search(pii[s:e]):
                stats["masked-over"] += 1
                continue
            reason = ppm.shape_pieces(pii, s, e, guards)
            if reason:
                stats["shape-reject"] += 1
                continue
            hits.append((s, e))
        if not hits:
            continue
        masked += len(hits)
        new_text = list(pii)
        for s, e in hits:
            new_text[s:e] = "X" * (e - s)
        new_text = "".join(new_text)
        if len(new_text) != len(pii):
            print(f"[givenvocab] LENGTH MISMATCH {rowkey} - skipped")
            stats["err"] += 1
            continue
        changed += 1
        if wr:
            if args.file:
                wr.writerow([table, rowkey[0]])
            else:
                wr.writerow([table] + list(rowkey))
        if args.apply:
            updates.append((new_text, *rowkey))
            if len(updates) >= 5000:
                flush()
    flush()
    if csv_fp:
        csv_fp.close()
    print(f"[givenvocab] {table}: {scanned} rows scanned, {changed} rows "
          f"changed, {masked} masks; "
          f"skipped: {stats['street']} street, {stats['shape-reject']} "
          f"shape-reject, {stats['masked-over']} already-masked, "
          f"{stats['err']} errors"
          + ("" if args.apply else " (dry run)"))


if __name__ == "__main__":
    main()
