"""SystemOne tag assignment: all ris-ki tags in ONE call per document.

The decision model (d3:2b locally, clef:27b-cloud via ``--endpoint
ollama``/``olc``) answers one noul question per tag against the
document head text — a single POST carries all 23 tags and returns a
noul score 0..1 per tag that maps directly to the assignment
confidence (spec: confidence per tag; strictness threshold).

Qualifier sub-questions (Neubau/Sanierung/Erweiterung/Rückbau for the
construction tags) are appended to the same call and only assigned
when their parent tag fired.

Usage::

    python -m src.kg.kgTagSystemOne --limit 20 --endpoint olc
    python -m src.kg.kgTagSystemOne --endpoint ollama   # local d3 (slower)
    python -m src.kg.kgTagSystemOne --min-confidence 0.6
"""

from __future__ import annotations

try:  # script-mode import bootstrap
    import _bootstrap  # noqa: F401
except ImportError:
    pass

import argparse
import re
from typing import Any

from sqlalchemy import text

from src.db import get_engine, get_logger
from src.kg.kgRemote import KgRemote
from src.kg.kgStore import KgStore
from src.kg.kgStatus import StatusTicker
from src.kg.kgVocab import load_vocab
from src.remote import get_prompt

log = get_logger("riski.kg.tags.sysone")

MIN_CONFIDENCE = 0.5
HEAD_MAX_CHARS = 6000

_CONSTRUCTION_TAGS = {"Building Construction", "Road construction"}
# change: centralize-llm-instruction-prompts — the instruction texts of the
# tag questions and construction qualifiers moved to
# config/instruction_prompts.json (ids: kg-tag-question, kg-tag-qualifier-*).
# The qualifier dict keeps {id: label} — the instruction text for each id
# resolves from the prompt registry.
_QUALIFIER_QUESTIONS = {
    "qual_neubau": ("kg-tag-qualifier-neubau", "Neubau"),
    "qual_sanierung": ("kg-tag-qualifier-sanierung", "Sanierung"),
    "qual_erweiterung": ("kg-tag-qualifier-erweiterung", "Erweiterung"),
    "qual_rueckbau": ("kg-tag-qualifier-rueckbau", "Rückbau"),
    "qual_ausbau": ("kg-tag-qualifier-ausbau", "Ausbau"),
}


def text_head(conn: Any, doc_key: str) -> str | None:
    """Combined chunk text of a document (oparlKey), head-capped."""
    rows = conn.execute(
        text(
            """
            SELECT fc.text FROM "File_chunks" fc
            JOIN "File" f ON f.sid = fc."file_sid"
            WHERE f."oparlKey" = :docKey ORDER BY fc.chunk_index LIMIT 5
            """
        ),
        {"docKey": doc_key},
    ).fetchall()
    if not rows:
        teaser = conn.execute(
            text('SELECT COALESCE(teaser, \'\') FROM "File" WHERE "oparlKey" = :k'),
            {"k": doc_key},
        ).scalar()
        return (teaser or "")[:2000] or None
    joined = "".join((r[0] or "") for r in rows)
    return joined[:HEAD_MAX_CHARS] or None


class SysOneTagger:
    """One SystemOne round-trip per document against the tag table."""

    def __init__(self, remote: KgRemote, vocab: dict, min_confidence: float = MIN_CONFIDENCE):
        self.remote = remote
        self.vocab = vocab
        self.min_confidence = min_confidence
        self._questions_cache: dict[str, dict] | None = None

    def _tag_questions(self) -> dict[str, dict]:
        if self._questions_cache is None:
            questions = {}
            for tag, spec in self.vocab["file_tags"].items():
                questions[f"tag_{tag}"] = {
                    "type": "noul",
                    # instruction part from the shared prompt registry
                    # (change: centralize-llm-instruction-prompts); the tag
                    # description is truncated here like the original f-string
                    "instructions": get_prompt("kg-tag-question").format(
                        tag=tag,
                        tag_description=str(spec.get("description", ""))[:160],
                    ),
                    "criteria": {"true": "Ja, zutreffend", "false": "Nein, nicht zutreffend"},
                }
            questions.update(
                {
                    q: {"type": "noul", "instructions": get_prompt(prompt_id),
                        "criteria": {"true": "Ja", "false": "Nein"}}
                    for q, (prompt_id, _) in _QUALIFIER_QUESTIONS.items()
                }
            )
            self._questions_cache = questions
        return self._questions_cache

    def assign(self, head: str) -> dict[str, dict]:
        """Return {tag: {confidence, qualifier}} for fireing tags."""
        answers = self.remote.systemone(
            head, self._tag_questions(),
            prompt_id="kg-tag-question", call_id="kgTagSystemOne.assign.1",
        )
        out: dict[str, dict] = {}
        for key, answer in answers.items():
            if not isinstance(answer, dict):
                continue
            noul = answer.get("noul")
            if noul is None:
                continue
            try:
                noul = float(noul)
            except (TypeError, ValueError):
                continue
            if key.startswith("tag_"):
                tag = key[len("tag_"):]
                if noul >= self.min_confidence and tag in self.vocab["file_tags"]:
                    out[tag] = {"confidence": round(noul, 3), "qualifier": None}
            elif noul >= self.min_confidence and key in _QUALIFIER_QUESTIONS:
                out.setdefault("_qualifiers", {})[
                    _QUALIFIER_QUESTIONS[key][1]
                ] = round(noul, 3)
        qualifiers = out.pop("_qualifiers", {})
        for tag, hit in out.items():
            if tag in _CONSTRUCTION_TAGS:
                for qual, qnoul in qualifiers.items():
                    if qual in ("Neubau", "Sanierung", "Erweiterung", "Rückbau") or (
                        tag == "Road construction" and qual == "Ausbau"
                    ):
                        hit["qualifier"] = qual
                        hit["qual_conf"] = qnoul
                        break
        return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", default=None,
                        help="deprecated: store is the PostgreSQL kg layer "
                             "(path argument ignored)")
    parser.add_argument("--endpoint", default="olc")
    parser.add_argument("--limit", type=int, default=0, help="at most N documents")
    parser.add_argument("--min-confidence", type=float, default=MIN_CONFIDENCE)
    args = parser.parse_args()

    engine = get_engine(readonly=True)
    conn = engine.connect()
    store = KgStore()  # PostgreSQL kg layer (path argument inert)
    vocab = load_vocab()
    remote = KgRemote(args.endpoint)

    # documents seen by identification (kg_file_meta) still lacking a
    # file-tags assignment in the unified store (the tag authority since
    # adopt-rismdl-tag-schema; from_uid = "<table>_<sid>"
    from src.update import tagAssignments as _TA
    from src.schema import BASE_URI as _BASE_URI

    docs = store.query(
        """
        SELECT f."oparlKey" AS doc_key, f.filename, f.name
        FROM kg_file_meta fm
        JOIN "File" f ON f.sid = fm.file_sid
        WHERE NOT EXISTS (
            SELECT 1 FROM """ + _TA.STORE_TABLE + """ a
            WHERE a.reltype = 'Tag' AND a.scheme_uri = :du
              AND a.from_uid = :uip || fm.file_sid
        )
        ORDER BY f."oparlKey"
        """, {"du": f"{_BASE_URI}/file-tags", "uip": "File_"})
    ticker = StatusTicker()
    ticker.section("tags.sysone")
    ticker.tick(f"docs to tag: {len(docs)}", force=True)

    # vocabulary: the registry + unified store are authoritative —
    # concepts are created on demand by the assignment writes; the
    # qualifier gate derives from the yaml vocabulary (extraction-time
    # sanity, unchanged)
    allowed = {tag: set(quals) for tag, quals in (vocab.get("qualifiers") or {}).items()}

    tagger = SysOneTagger(remote, vocab, min_confidence=args.min_confidence)
    stats = {
        "docs": 0, "tagged": 0, "untexted": 0, "assignments": 0,
        "errors": 0, "rejected_qualifiers": 0,
    }
    for row in docs:
        if args.limit and stats["docs"] >= args.limit:
            break
        head = text_head(conn, row["doc_key"])
        if not head:
            stats["untexted"] += 1
            continue
        try:
            hits = tagger.assign(head)
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            log.warning("sysone tagging failed for %s: %s", row["doc_key"], exc)
            continue
        for tag, hit in hits.items():
            # ONE unified-store publish per (doc, tag): the grounded
            # qualifier (when validated against the vocabulary gate)
            # rides on the assignment with its qualifier confidence;
            # first-wins semantics on the stable key. Unresolved docs and
            # rejected writes are recorded by the store publisher.
            qual = hit.get("qualifier")
            grounded = None
            conf = hit["confidence"]
            if qual and allowed:
                if qual in allowed.get(tag, set()):
                    grounded = qual
                    conf = hit.get("qual_conf", hit["confidence"])
                else:
                    stats["rejected_qualifiers"] += 1
            if store.publish_file_tag(row["doc_key"], tag, conf,
                                      grounded, "sysone"):
                stats["assignments"] += 1
        if hits:
            stats["tagged"] += 1
        stats["docs"] += 1
        ticker.tick(
            f"docs={stats['docs']} tagged={stats['tagged']} assn={stats['assignments']}"
        )
        if stats["docs"] % 10 == 0:
            store.commit()  # checkpoint

    store.commit()
    ticker.tick(f"done: {stats}", force=True)
    conn.close()
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
