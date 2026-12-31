#!/usr/bin/env python
"""Protocol file classification + result extraction (File table).

Gated-table audit (change: person-privacy-port): this module reads the
masked chunk text (``File_chunks.text_pii``) and writes only the
``File.isProtocoll``/``protocolResult``/``protocolResultScope`` columns —
it never touches the RLS-gated ``"Person_meta"`` table (capability
person-privacy), so no ``app.access_level`` credential is needed for its
``ppm._open_conn()`` connection.

Change: protocol-detection-handling — implements the
`protocol-classification` capability: tri-state `File.isProtocoll`
(true / false known-not-protocol / NULL unknown), `File.protocolResult`,
`File.protocolResultScope` (SingleResult | MultiResult | Unklar).

Detection precedence (design.md decision 2; revised 2026-12-01 when the
full-corpus dry run REJECTED standalone path rules: 26,715 files are
consultation-linked Vorlagen, not protocols — paths therefore feed the
RESULT extraction, not the boolean):
  1. meeting-protocol link tables -> true
  2. strong name markers (Protokoll / Niederschrift / Wortprotokoll)
     -> true
  3. name family rules (Antrag/Anfrage/Stellungnahme/Einladung/
     Tagesordnung/Beschlussvorlage/ohne Beschluss) -> false, but the
     rule is suppressed when the name carries any protocol marker
     (weak set: Protokoll/Niederschrift/Sitzung/Ausschu/Gremium/
     Wortprotokoll) — per-TOP excerpts like "Protokoll TOP 38: Anfrage
     ..." are excerpts of protocols, not motions (naive family rule
     misfired 2,008x on the 9,821 orphan set; the guarded rule 138x)
  4. content keywords (Niederschrift/Protokoll, case-insensitive) in the
     START or END two-chunk windows -> true
  5. else NULL (unknown; summarizer keeps fail-open behaviour)

Stability: an existing true is never cleared; false refreshes only when
the live value is not true.

Writes ONLY "isProtocoll" / "protocolResult" / "protocolResultScope" —
no raw text column is ever touched.

Result extraction (--extract), design decision 3: the paper chain
(union of File__paper__Paper + Paper__auxiliaryFile__File; measured:
6,347 of the 9,821 orphan files, 5,532 with a structured result —
4,353 single-topic / 1,179 multi-topic):
  - one reachable AgendaItem.result -> verbatim value + SingleResult
  - >=2 reachable results -> MultiResult (value NULL)
  - no chain: decision-block head-count on (masked) chunk text —
    >=2 -> MultiResult, 0 -> Unklar
  - exactly one block + no structured result -> LLM extraction with
    catalog prompt id `protocol-result-extract` (masked text only;
    answer must appear verbatim in the document text, else Unklar);
    budgeted via --extract-limit (task 4.3).

Usage:
  pgProtocolClassify.py                    dry report (rule stats)
  pgProtocolClassify.py --apply            write isProtocoll backfill
  pgProtocolClassify.py --apply --extract  + result columns
  pgProtocolClassify.py --apply --sid 12815   row-scoped
  pgProtocolClassify.py --apply --limit 500   cheap head subset
Best-effort per row (garbled/HTML chunk text tolerated, no exceptions
escape); idempotent on reruns.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "scripts")

import pii_person_mask as ppm  # project DB opener
import requests
from src import private
from src.remote import get_prompt

# ------------------------------------------------------------------
# rules
# ------------------------------------------------------------------
NAME_STRONG_RE = re.compile(r"(?i)(protokoll|niederschrift|wortprotokoll)")
NAME_WEAK_RE = re.compile(
    r"(?i)(protokoll|niederschrift|sitzung|ausschu|gremium|wortprotokoll)")
NAME_FAMILY_RE = re.compile(
    r"(?i)(antrag\b|anfrage\b|stellungnahme\b|einladung\b|tagesordnung\b|"
    r"beschlussvorlage|ohne beschluss)")

SQL_LINK_MEETING = """
    SELECT "tgtSid" AS sid FROM (
        SELECT "tgtSid" FROM "Meeting__resultsProtocol__File"
        UNION
        SELECT "tgtSid" FROM "Meeting__verbatimProtocol__File"
    ) m
"""

SQL_CONTENTCRIT = """
    SELECT b.file_sid AS sid
    FROM "File_chunks" c
    JOIN (SELECT "file_sid", min("chunk_index") AS lo,
                 max("chunk_index") AS hi
          FROM "File_chunks" GROUP BY "file_sid") b
      ON b.file_sid = c."file_sid"
    WHERE (c."text" ILIKE '%niederschrift%' OR c."text" ILIKE '%protokoll%')
      AND (c."chunk_index" <= b.lo + 1 OR c."chunk_index" >= b.hi - 1)
    GROUP BY b.file_sid
"""

SQL_CHAIN_RESULTS = """
    SELECT DISTINCT ON (ai."sid") ai."sid", ai."result"
    FROM (
        SELECT "srcSid" AS paper FROM "File__paper__Paper"
        WHERE "tgtSid" = %s
        UNION
        SELECT "srcSid" AS paper FROM "Paper__auxiliaryFile__File"
        WHERE "tgtSid" = %s
    ) pl
    JOIN "Paper__consultation__Consultation" cl
         ON cl."srcSid" = pl.paper
    JOIN "Consultation" co ON co."sid" = cl."tgtSid"
    JOIN "AgendaItem" ai ON ai."sid" = co."agendaItemSid"
    WHERE ai."result" IS NOT NULL
    ORDER BY ai."sid"
"""

SQL_ENSURE_CHAIN_INDEXES = """
    CREATE INDEX IF NOT EXISTS idx_file_paper_tgt_sid
        ON "File__paper__Paper" ("tgtSid");
    CREATE INDEX IF NOT EXISTS idx_paper_aux_file_tgt_sid
        ON "Paper__auxiliaryFile__File" ("tgtSid");
"""

DECISION_BLOCK_RE = re.compile(
    r"(?im)^(?:[\s>\-|#*\d.).:]*)?"
    r"((?:abstimmung|beschluss)(?:sergebnis|fassung|e?n?)\b)")

_NORM_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _NORM_WS.sub(" ", (text or "").strip()).lower()


class Classifier:
    """Rule engine over the File universe; writes the three columns."""

    def __init__(self, conn):
        self.conn = conn
        self.stats = {k: 0 for k in (
            "scanned", "true_link_meeting", "true_name_marker",
            "true_content", "false_name_family", "unknown",
            "kept_existing_true", "written_false", "written_true",
            "extracted", "extract_llm_calls", "extract_capped", "errors")}

    def _load_sid_sets(self):
        cur = self.conn.cursor()
        cur.execute(SQL_LINK_MEETING)
        self.meeting = {r[0] for r in cur.fetchall()}
        self.conn.commit()

    def classify(self, sid, name, content_sids):
        """One file through rule 1-5. Returns (value, rule)."""
        if sid in self.meeting:
            return True, "link_meeting"
        if name:
            if NAME_STRONG_RE.search(name):
                return True, "name_marker"
            # family-false only without any protocol marker in the name
            if NAME_FAMILY_RE.search(name) and not NAME_WEAK_RE.search(name):
                return False, "name_family"
        if sid in content_sids:
            return True, "content"
        return None, "unknown"

    def run(self, apply: bool, do_extract: bool, sid: int | None,
            limit: int | None, extract_limit: int,
            sid_file: set[int] | None = None):
        conn = self.conn
        cur = conn.cursor()
        self._load_sid_sets()
        cur.execute(SQL_CONTENTCRIT)
        content_sids = {r[0] for r in cur.fetchall()}
        conn.commit()

        where, args = "", []
        if sid_file is not None:
            # window mode: only the sids of THIS import window (they can
            # shrink to zero with a no-writer window — loud but legal)
            where = ' WHERE f."sid" = ANY(%s)'
            args = [sorted(sid_file)]
            if not sid_file:
                print("protocol classify: sid-file empty — nothing to "
                      "classify (window had no files)")
        elif sid is not None:
            where = ' WHERE f."sid" = %s'
            args = [sid]
        elif limit:
            cur.execute('SELECT "sid" FROM "File" ORDER BY "sid" LIMIT %s',
                        (limit,))
            where = ' WHERE f."sid" = ANY(%s)'
            args = [[r[0] for r in cur.fetchall()]]
        q = (f'SELECT f."sid", f."name" FROM "File" f{where} '
             f'ORDER BY f."sid"')
        cur.execute(q, args)
        files = cur.fetchall()
        self.stats["scanned"] = len(files)

        updates: dict[int, tuple[bool, str]] = {}
        for fsid, name in files:
            try:
                value, rule = self.classify(fsid, name, content_sids)
            except Exception:  # noqa: BLE001 - per-row best effort
                self.stats["errors"] += 1
                continue
            if value is not None:
                updates[fsid] = (value, rule)
                if value:
                    self.stats["true_" + rule] += 1
                else:
                    self.stats["false_name_family"] += 1
            else:
                self.stats["unknown"] += 1

        live = {}
        if updates:
            cur.execute('SELECT "sid", "isProtocoll" FROM "File" '
                        'WHERE "sid" = ANY(%s)', (sorted(updates),))
            live = {r[0]: r[1] for r in cur.fetchall()}
        final: dict[int, tuple[bool, str]] = {}
        for fsid, (value, rule) in updates.items():
            if value is True:
                final[fsid] = (True, rule)
                self.stats["written_true"] += 1
            elif live.get(fsid) is not True:
                final[fsid] = (False, rule)
                self.stats["written_false"] += 1
            else:
                self.stats["kept_existing_true"] += 1

        if apply:
            cur.executemany(
                'UPDATE "File" SET "isProtocoll" = %s WHERE "sid" = %s',
                [(v, s) for s, (v, _) in final.items()])
            conn.commit()
            if do_extract:
                self._run_extraction(cur, final, sid, extract_limit)

        cur.execute("""
            SELECT count(*) FILTER (WHERE "isProtocoll" IS TRUE),
                   count(*) FILTER (WHERE "isProtocoll" IS FALSE),
                   count(*) FILTER (WHERE "isProtocoll" IS NULL)
            FROM "File" """)
        t, f, n = cur.fetchone()
        print(f"[protocol] File: {self.stats['scanned']} scanned, wrote "
              f"{self.stats['written_true']} true + "
              f"{self.stats['written_false']} false "
              f"(kept {self.stats['kept_existing_true']} existing; "
              f"live table: true={t} false={f} null={n})")
        print(f"[protocol] rules: {json.dumps(self.stats, ensure_ascii=False)}")
        if sid is not None:
            cur.execute('SELECT "sid", "name", "isProtocoll", '
                        '"protocolResult", "protocolResultScope" '
                        'FROM "File" WHERE "sid" = %s', (sid,))
            print("sid row:", cur.fetchone())
        conn.commit()

    # ------------------------------------------------------------------
    # result extraction (design decision 3)
    # ------------------------------------------------------------------
    def _run_extraction(self, cur, final, sid, extract_limit):
        if sid is not None:
            true_sids = [sid] if final.get(sid, (False,))[0] else []
        else:
            true_sids = [s for s, (v, _) in sorted(final.items()) if v]
        # resume semantics: a file whose scope is already determined
        # (deterministic chain/blocks result or a previous LLM extraction)
        # stays as it is — only NULL-scope files consume LLM budget until
        # nothing is left (unlimited by default since task 4.3 resolution).
        scoped = {}
        if true_sids:
            cur.execute('SELECT "sid" FROM "File" '
                        'WHERE "sid" = ANY(%s) '
                        'AND "protocolResultScope" IS NOT NULL',
                        (true_sids,))
            scoped = {r[0] for r in cur.fetchall()}
        budget = extract_limit
        for fsid in true_sids:
            if fsid in scoped:
                continue
            value, scope, used_llm = self._extract_one(cur, fsid, budget)
            if used_llm:
                budget = None if budget is None else budget - 1
                self.stats["extract_llm_calls"] += 1
            elif value is None and scope is None:
                # LLM budget exhausted before this candidate: leave the
                # result columns NULL so the next run resumes here
                self.stats["extract_capped"] += 1
                continue
            self._write_result(cur, fsid, value, scope)
            self.stats["extracted"] += 1
        self.conn.commit()

    def _extract_one(self, cur, fsid, llm_budget):
        """Returns (result_value | None, scope, used_llm). scope=None
        signals "budget exhausted" → caller leaves the columns NULL.
        Never raises on data issues; the caller catches DB errors."""
        cur.execute(SQL_CHAIN_RESULTS, (fsid, fsid))
        results = cur.fetchall()
        if len(results) == 1:
            return results[0][1].strip(), "SingleResult", False
        if len(results) >= 2:
            return None, "MultiResult", False
        cur.execute('SELECT "text_pii", "text" FROM "File_chunks" '
                    'WHERE "file_sid" = %s ORDER BY "chunk_index"', (fsid,))
        chunks = cur.fetchall()
        blocks = set()
        for tp, raw in chunks:
            for m in DECISION_BLOCK_RE.finditer((tp or raw) or ""):
                blocks.add(m.group(1).strip().lower())
        if len(blocks) >= 2:
            return None, "MultiResult", False
        if not blocks:
            return None, "Unklar", False
        if llm_budget is not None and llm_budget <= 0:
            return None, None, False
        text = _norm("\n".join((tp or raw) or "" for tp, raw in chunks))
        content = self._llm(get_prompt("protocol-result-extract"), text)
        if content and _norm(content) in text:
            return content.strip(), "SingleResult", True
        return None, "Unklar", True

    @staticmethod
    def _llm(prompt, text):
        try:
            r = requests.post(
                private.SUMMARY_URL,
                headers={"Authorization": f"Bearer {private.SUMMARY_KEY}"},
                json={"model": private.SUMMARY_MDL, "temperature": 0.0,
                      "messages": [{"role": "system", "content": prompt},
                                   {"role": "user",
                                    "content": text[:12000]}]},
                timeout=120)
            return r.json()["choices"][0]["message"]["content"].strip()
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _write_result(cur, fsid, value, scope):
        cur.execute('UPDATE "File" SET "protocolResult" = %s, '
                    '"protocolResultScope" = %s WHERE "sid" = %s',
                    (value, scope, fsid))


def classify_sid(dbapi_conn, sid: int) -> dict:
    """Write-time row-scoped classification for one newly ingested or
    updated file (parity with the per-sid pii-masks hook: pgChunks calls
    this inside its own chunk-store transaction, passing the underlying
    DBAPI connection).

    Deterministic rules only: meeting-table / name-marker /
    content-window booleans and chain/decision-block result extraction.
    The LLM result extraction stays in the scheduled
    `--apply --extract --extract-limit N` pass, so a single decision
    block without a structured chain result leaves the result columns
    NULL here for that pass to resume.

    Never clears an existing true; failures roll back to a SAVEPOINT so
    the caller's transaction (chunk writes) stays healthy — the hook is
    transparent best-effort. No raw text column is touched."""
    conn = dbapi_conn
    cur = conn.cursor()
    savepoint = None
    try:
        cur.execute("SAVEPOINT proto_sid")
        savepoint = True
    except Exception:  # noqa: BLE001 - savepoint unsupported (e.g. autocommit)
        savepoint = False
    try:
        cl = Classifier(conn)  # reused ONLY for the pure classify() fn
        cur.execute("""
            SELECT EXISTS(SELECT 1 FROM "Meeting__resultsProtocol__File"
                          WHERE "tgtSid" = %s)
                OR EXISTS(SELECT 1 FROM "Meeting__verbatimProtocol__File"
                          WHERE "tgtSid" = %s)""", (sid, sid))
        cl.meeting = {sid} if cur.fetchone()[0] else set()
        cur.execute('SELECT "name" FROM "File" WHERE "sid" = %s', (sid,))
        row = cur.fetchone()
        if not row:
            return {}
        name = row[0]
        cur.execute("""
            SELECT count(*) FROM "File_chunks" c
            WHERE c."file_sid" = %s
              AND (c."text" ILIKE '%%niederschrift%%'
                   OR c."text" ILIKE '%%protokoll%%')
              AND (c."chunk_index" <= (SELECT min("chunk_index") + 1
                                       FROM "File_chunks"
                                       WHERE "file_sid" = %s)
                   OR c."chunk_index" >= (SELECT max("chunk_index") - 1
                                          FROM "File_chunks"
                                          WHERE "file_sid" = %s))""",
                    (sid, sid, sid))
        content = cur.fetchone()[0] > 0
        value, rule = cl.classify(sid, name, {sid} if content else set())
        if value is None:
            return {}
        cur.execute('SELECT "isProtocoll" FROM "File" WHERE "sid" = %s',
                    (sid,))
        live = cur.fetchone()
        if value is False and live and live[0] is True:
            return {}
        cur.execute('UPDATE "File" SET "isProtocoll" = %s WHERE "sid" = %s',
                    (value, sid))
        out = {"isProtocoll": value, "rule": rule}
        if value:
            results = _chain_results(cur, sid)
            if len(results) == 1:
                cur.execute('UPDATE "File" SET "protocolResult" = %s, '
                            '"protocolResultScope" = %s WHERE "sid" = %s',
                            (results[0][1].strip(), "SingleResult", sid))
                out["protocolResultScope"] = "SingleResult"
            elif len(results) >= 2:
                cur.execute('UPDATE "File" SET "protocolResult" = NULL, '
                            '"protocolResultScope" = %s WHERE "sid" = %s',
                            ("MultiResult", sid))
                out["protocolResultScope"] = "MultiResult"
            else:
                cur.execute('SELECT "text_pii", "text" FROM "File_chunks" '
                            'WHERE "file_sid" = %s ORDER BY "chunk_index"',
                            (sid,))
                chunks = cur.fetchall()
                blocks = set()
                for tp, raw in chunks:
                    for m in DECISION_BLOCK_RE.finditer((tp or raw) or ""):
                        blocks.add(m.group(1).strip().lower())
                scope = None
                if len(blocks) >= 2:
                    scope = "MultiResult"
                elif not blocks:
                    scope = "Unklar"
                if scope:
                    cur.execute(
                        'UPDATE "File" SET "protocolResult" = NULL, '
                        '"protocolResultScope" = %s WHERE "sid" = %s',
                        (scope, sid))
                    out["protocolResultScope"] = scope
        cur.execute("RELEASE SAVEPOINT proto_sid")
        return out
    except Exception:  # noqa: BLE001 - classification must never break ingest
        try:
            if savepoint:
                cur.execute("ROLLBACK TO SAVEPOINT proto_sid")
            else:
                conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        return {}


def _chain_results(cur, sid):
    cur.execute(SQL_CHAIN_RESULTS, (sid, sid))
    return cur.fetchall()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="write classifications (default: dry report)")
    ap.add_argument("--extract", action="store_true",
                    help="also fill protocolResult/protocolResultScope")
    ap.add_argument("--sid", type=int, default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--sid-file", default=None,
                    help="path to a file with one File.sid per line — "
                         "window mode: classify ONLY these Files "
                         "(change: windowed-oparl-import follow-up; the "
                         "full reclassification of all File rows every "
                         "run was the slow-pass on slow shares — CLI "
                         "omitted = full corpus like before)")
    ap.add_argument("--extract-limit", type=int, default=None,
                    help="cap LLM extraction calls this run "
                         "(omitted = unlimited: extract every "
                         "NULL-scope protocol file until done)")
    args = ap.parse_args(argv)
    sid_file: set[int] | None = None
    if args.sid_file:
        import pathlib as _p

        sid_file = {int(ln.strip()) for ln in
                    _p.Path(args.sid_file).read_text(encoding="utf-8").splitlines()
                    if ln.strip()}
    conn = ppm._open_conn()
    Classifier(conn).run(apply=args.apply, do_extract=args.extract,
                         sid=args.sid, limit=args.limit,
                         extract_limit=args.extract_limit,
                         sid_file=sid_file)
    conn.close()


if __name__ == "__main__":
    main()
