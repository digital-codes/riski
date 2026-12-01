#!/usr/bin/env python
"""Final deterministic pass: mask remaining Person-table given names.

Why: spaCy NER + LLM recall miss BARE GIVEN-NAME mentions ('Antrag der
Stadträtin Bettina Lisbach' with surname unmasked/erased, or given name
alone in table cells). The structured OParL columns Person.givenname /
familyname provide an authoritative vocabulary; given names are
unambiguous person evidence (unlike surnames, which collide with
street/common words), so a vocabulary regex outside street compounds is
low-risk. Surnames stay with the NER/LLM pipeline (documented residual).

Write policy (unchanged): only *_pii mirrors are updated, 1:1 length.
Usage:
  /home/agent/bin/python scripts/pii_givenvocab_mask.py --chunk --apply --csv out.csv
  /home/agent/bin/python scripts/pii_givenvocab_mask.py --file  --csv out.csv   # dry run
"""
import argparse
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, "/mnt_ai/agent/riski/scripts")
sys.path.insert(0, "/mnt_ai/agent/riski")
import pii_person_mask as ppm


def build_vocab(conn):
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
