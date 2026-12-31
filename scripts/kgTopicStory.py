#!/usr/bin/env python3
"""Grounded topical stories from kg groundings + communal newsletter.

Manual, low-frequency operator pipeline. Per search term it

1. collects matching ``kg_groundings`` rows (text-cast ILIKE over every
   orthographic variant of the term — ``kaiserstrasse`` also finds
   ``kaiserstraße`` — same semantics as ``kgJsonbSearch``) and joins the
   matched pairs with their ``kg_statements`` rows,
2. scans the non-authoritative communal newsletter corpus
   (``YYYY-MM-DD/*.md``, location/format treated as changeable) for related
   articles,
3. has the summary LLM (temperature 0, registry-identified calls) filter
   candidates by topical relation and group them into topical areas,
4. lets the LLM pick 2-3 analytical views per area (seed palette),
5. writes a factual German story (~2 A4 pages) plus a JSON summary of the
   meetings and documents actually used into the output directory.

Read-only database access; local writes confined to the output directory.

Usage::

    .venv/bin/python scripts/kgTopicStory.py                     # seed terms
    .venv/bin/python scripts/kgTopicStory.py kaiserstrasse       # umlaut-safe
    .venv/bin/python scripts/kgTopicStory.py --from 2020-01-01 wildparkstadion
    .venv/bin/python scripts/kgTopicStory.py --out /tmp/stories kultur haushalt
    .venv/bin/python scripts/kgTopicStory.py "sanierung kaiserstrasse"

Each argument is one topic and the topics run separately. A quoted argument
with several words is a single AND-combined topic: a grounding counts as
matched only when every word matches (each word across its own orthographic
variants), so ``"sanierung kaiserstrasse"`` keeps only groundings mentioning
both Sanierung and Kaiserstraße. The run report lists a marginal match count
per word (``tokens:``), while ``matched`` is the AND-combined count.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text  # noqa: E402

from src.db import get_engine  # noqa: E402
from src.remote import chat as remote_chat  # noqa: E402


def _load_search_helpers():
    spec = importlib.util.spec_from_file_location(
        "kgJsonbSearch", Path(__file__).resolve().parent / "kgJsonbSearch.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_KS = _load_search_helpers()

DEFAULT_TERMS = ["turmbergbahn", "wildparkstadion", "kultur",
                 "kaiserstrasse", "staatstheater", "haushalt"]
DEFAULT_OUT_DIR = "stories"
DEFAULT_LIMIT = 80
DEFAULT_AREAS = 3
STORY_MAX_WORDS = 1000
NEWSLETTER_EXCERPT_CHARS = 600
DIGEST_CHARS = 220
DAY_DIR_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
from src.instanceConfig import flag as _story_flag
from src.instanceConfig import setting as _story_setting
# config-anchored (owner rule, todo §25): no hardcoded host paths at the
# call site — the newsletter directory resolves env > config file >
# DEFAULTS (`paths.newsletter_dir`)
NEWSLETTER_DIR = _story_setting("paths", "newsletter_dir",
                                env="NEWSLETTER_DIR")
LLM_SLEEP = float(_story_setting("stories", "llm_sleep",
                                 env="RISKI_STORY_LLM_SLEEP", cast=float))
LLM_RETRY_SLEEP = float(_story_setting(
    "stories", "llm_retry_sleep", env="RISKI_STORY_LLM_RETRY_SLEEP",
    cast=float))
OLC_FALLBACK = _story_flag("stories", "olc_fallback",
                           env="RISKI_STORY_OLC_FALLBACK")
DI_FALLBACK = _story_flag("stories", "di_fallback",
                          env="RISKI_STORY_DI_FALLBACK")
DI_MODEL = _story_setting("stories", "di_model", env="RISKI_STORY_DI_MODEL")

UMLAUT_TO_ASCII = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
                   "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"}
ASCII_TO_UMLAUT = {"ae": "ä", "oe": "ö", "ue": "ü", "ss": "ß"}

PROMPT_FILTER_ID = "story-relevance-filter"
PROMPT_VIEWS_ID = "story-views"
PROMPT_STORY_ID = "story-write"

PROMPT_FILTER = """Du bewertest Beweismittel-Kandidaten zu einem Suchbegriff \
aus der Karlsruher Kommunalpolitik (Ratsinformationssystem + nicht-\
autoritative Stadtnachrichten/Newsletter).
Suchbegriff: {term}
Kandidaten (JSON je Kandidat, "key" ist der Schlüssel):
{candidates}
Antworte NUR mit einem JSON-Array, ein Objekt je Kandidat: \
{{"key": "<Kennung>", "related": true|false, "area": "<thematischer Bereich, \
max. 4 deutsche Wörter>"}}. related=true nur bei echter inhaltlicher \
Zusammengehörigkeit (Thema/Projekt/Ort/Ereignis); bloße Namenskollisionen \
verneinst du. Fasse zusammengehörige Kandidaten unter exakt derselben \
area-Kennzeichnung zusammen und nutze höchstens {max_areas} verschiedene \
Bereiche."""

PROMPT_VIEWS = """Du wählst Analyse-Perspektiven für einen Themenbereich der \
Karlsruher Kommunalpolitik.
Suchbegriff: {term}
Themenbereich: {area}
Kernfakten:
{facts}
Vorschlagspalette: Kosten, Ökologische Auswirkungen, Soziale Auswirkungen, \
Verkehr, Haushalt, Sicherheit, Bauen und Bestand. Wähle 2-3 für das Thema \
aussagekräftigste Perspektiven (sachliche_best_guess-Auswahl; aus der \
Palette plus eigenen, sofern nötig).
Antworte NUR mit JSON: {{"views": ["<Perspektive>", ...]}}"""

PROMPT_STORY = """Du schreibst einen faktischen, quellengebundenen Bericht \
(Karlsruher Kommunalpolitik). Beweismittel-Ebene kg (Gemeinderat) ist \
authoritativ; Newsletter-Meldungen sind nicht-authoritative öffentliche \
Kommunikation.
Suchbegriff: {term}
Themenbereich: {area}
Analyse-Perspektiven: {views}
Beweismittel:
{evidence}
Regeln:
- Unterscheide im Bericht klar drei Beweismittel-Ebenen: (1) \
Vorschläge/Anträge (was beantragt wurde, stage „Antrag/Vorschlag"), \
(2) öffentliche Argumente und Debatte (Newsletter-Auszüge, \
nicht-authoritativ), (3) tatsächlich getroffene Entscheidungen/Beschlüsse \
(Sitzung, Dokumente; stage „Verwaltungsantwort"/„verifizierte Sachdaten"). \
Kennzeichne die Herkunft jeder wesentlichen Information inline, z. B. \
(Antrag 2021-07-27, Dok. 147024.pdf) oder (Stadtnachrichten 2022-07-11, \
nicht-authoritativ); stelle einen Antrag nie als Beschluss dar und sage \
ausdrücklich, wenn ein Vorschlag keinen dokumentierten Beschluss hat.
- Schreibe ausschließlich auf dieser Beweismittel-Grundlage, erfunde keine \
Zahlen, Daten oder Belege; Aufbau: kurzer Einstieg, ein Abschnitt je \
Perspektive, Ausblick/Fazit; Gesamtlänge maximal ca. {max_words} Wörter \
(rund 2 DIN-A4-Seiten).
{extra}
Antworte NUR mit JSON: {{"story": "<markdown-Bericht>", "topics": [...], \
"tags": [...], "qualifiers": [...], "aspects": [...]}}"""

TRIM_EXTRA = ("Die letzte Fassung war mit {words} Wörtern zu lang: kürze "
              "auf maximal {max_words} Wörter bei gleichen Beweismitteln.")


def build_term_variants(term: str, expand: bool = True) -> list[str]:
    variants: list[str] = []

    def add(value: str) -> None:
        if value and value not in variants:
            variants.append(value)

    add(term)
    if not expand:
        return variants
    seen = {term}

    def to_ascii(value: str) -> str:
        return "".join(UMLAUT_TO_ASCII.get(ch, ch) for ch in value)

    def to_umlaut(value: str) -> str:
        out = value
        for ascii_form, umlaut_form in sorted(ASCII_TO_UMLAUT.items(),
                                              key=lambda kv: -len(kv[0])):
            out = out.replace(ascii_form, umlaut_form)
        return out

    todo = [term]
    for _ in range(2):
        nxt: list[str] = []
        for value in todo:
            for cand in (to_ascii(value), to_umlaut(value)):
                if cand not in seen:
                    seen.add(cand)
                    nxt.append(cand)
        for cand in nxt:
            add(cand)
        todo = nxt
    for form in ("NFC", "NFD", "NFKC", "NFKD"):
        add(unicodedata.normalize(form, term))
    return variants


def _in_span(value: Any, from_date: str | None, to_date: str | None) -> bool:
    if from_date is None and to_date is None:
        return True
    if not value:
        return True
    match = re.match(r"(\d{4}-\d{2}-\d{2})", str(value))
    if not match:
        return True
    day = datetime.date.fromisoformat(match.group(1))
    if from_date and day < datetime.date.fromisoformat(from_date):
        return False
    if to_date and day > datetime.date.fromisoformat(to_date):
        return False
    return True


def _token_predicates(token_variants: list[list[str]]) -> list[str]:
    """One OR-over-variants predicate per token; tokens AND outside."""
    payload = _KS._TABLES["groundings"]["payload"]
    out = []
    for i, variants in enumerate(token_variants):
        preds = [f"{payload}::text ILIKE :t{i}v{j} ESCAPE '\\'"
                 for j in range(len(variants))]
        out.append("(" + " OR ".join(preds) + ")")
    return out


def collect_groundings(
    conn: Any, token_variants: list[list[str]], limit: int,
) -> tuple[Mapping[str, Any], list[Mapping[str, Any]]]:
    payload = _KS._TABLES["groundings"]["payload"]
    token_preds = _token_predicates(token_variants)
    pred = " AND ".join(token_preds)
    params = {f"t{i}v{j}": _KS.build_pattern(v)
              for i, variants in enumerate(token_variants)
              for j, v in enumerate(variants)}
    per_token = ", ".join(
        f"COUNT(*) FILTER (WHERE {tp}) AS tok{i}"
        for i, tp in enumerate(token_preds)
    )
    sql_count = (
        f"SELECT COUNT(*) AS scanned, COUNT(*) FILTER (WHERE {pred}) "
        f"AS matched, {per_token} FROM kg_groundings"
    )
    counts = conn.execute(text(sql_count), params).mappings().first()
    sql_rows = (
        f"SELECT pair_id, file_sid, updated_at, {payload} "
        f"FROM kg_groundings WHERE {pred} ORDER BY pair_id "
        f"LIMIT {limit + 1}"
    )
    rows = conn.execute(text(sql_rows), params).mappings().all()
    return counts, rows


def collect_statements(conn: Any, pair_ids: list[int]) -> dict[int, list[dict]]:
    if not pair_ids:
        return {}
    sql = ("SELECT pair_id, stage, doc_sid, fields_json FROM kg_statements "
           "WHERE pair_id = ANY(:ids) ORDER BY pair_id, stage")
    out: dict[int, list[dict]] = {}
    for row in conn.execute(text(sql), {"ids": list(pair_ids)}).mappings():
        out.setdefault(row["pair_id"], []).append(
            {"stage": row["stage"], "doc_sid": row["doc_sid"],
             "fields": row["fields_json"]}
        )
    return out


def collect_newsletter(
    directory: str, token_variants: list[list[str]],
    from_date: str | None = None, to_date: str | None = None,
) -> list[dict[str, Any]]:
    root = Path(directory)
    if not root.is_dir():
        print(f"warning: newsletter directory missing: {directory}",
              file=sys.stderr)
        return []
    arts: list[dict[str, Any]] = []
    for day_dir in sorted(p for p in root.iterdir()
                          if p.is_dir() and DAY_DIR_RE.fullmatch(p.name)):
        if from_date and day_dir.name < from_date:
            continue
        if to_date and day_dir.name > to_date:
            continue
        for path in sorted(day_dir.glob("*.md")):
            try:
                raw = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            low = raw.lower()
            positions = []
            for variants in token_variants:
                pos = min(
                    (low.find(v.lower()) for v in variants
                     if v.lower() in low),
                    default=-1,
                )
                if pos < 0:
                    break
                positions.append(pos)
            else:
                idx = min(positions)
                start = max(0, idx - 200)
                excerpt = raw[start:start + NEWSLETTER_EXCERPT_CHARS].strip()
                arts.append({"path": str(path), "date": day_dir.name,
                             "title": path.stem.replace("_", " "),
                             "excerpt": excerpt})
    return arts


def _trim(value: Any, chars: int = DIGEST_CHARS) -> str:
    s = str(value).replace("\n", " ")
    return s if len(s) <= chars else s[:chars] + "…"


def _digest_facts(facts: Mapping[str, Any]) -> dict[str, str]:
    return {key: _trim(value) for key, value in facts.items()
            if key != "provenance"}


def meeting_date_of(facts: Mapping[str, Any],
                    statements: list[dict]) -> str | None:
    for source in [facts] + [s["fields"] for s in statements]:
        value = source.get("meeting_date")
        if value:
            return str(value)
    return None


def parse_llm_json(content: str) -> Any | None:
    body = re.sub(r"```(?:json)?", "", content or "").strip().strip("`")
    try:
        return json.loads(body)
    except (json.JSONDecodeError, ValueError):
        pass
    for pattern, cast in ((r"\{.*\}", dict), (r"\[.*\]", list)):
        match = re.search(pattern, body, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except (json.JSONDecodeError, ValueError):
                continue
    return None


_DUMMY_MARKER = "[dummy response]"


def _olc_client():
    global _OLC
    if _OLC is None:
        from src.kg.kgRemote import KgRemote
        _OLC = KgRemote("olc")
    return _OLC


_OLC: Any = None


def _di_client():
    global _DI
    if _DI is None:
        from src.kg.kgRemote import KgRemote
        _DI = KgRemote("deepinfra", chat_model=f"openai/{DI_MODEL}")
    return _DI


_DI: Any = None


def call_llm(stage: str, prompt_id: str, prompt: str, **fmt) -> Any | None:
    body = prompt.format(**fmt)
    json_hint = ("\n\nWICHTIG: Antworte ausschließlich mit gültigem JSON, "
                 "ohne Zusatztext.")
    time.sleep(LLM_SLEEP)
    out = remote_chat(
        messages=[{"role": "user", "content": body}],
        temperature=0.0,
        prompt_id=prompt_id,
        call_id=f"kgTopicStory.{stage}.1",
    )
    parsed = None if out.get("content") == _DUMMY_MARKER \
        else parse_llm_json(out.get("content"))
    if parsed is None:
        time.sleep(LLM_RETRY_SLEEP)
        out = remote_chat(
            messages=[{"role": "user", "content": body + json_hint}],
            temperature=0.0,
            prompt_id=prompt_id,
            call_id=f"kgTopicStory.{stage}.2",
        )
        parsed = None if out.get("content") == _DUMMY_MARKER \
            else parse_llm_json(out.get("content"))
    model = out.get("model")
    if parsed is None and OLC_FALLBACK:
        try:
            client = _olc_client()
            text = client.chat(
                [{"role": "user", "content": body + json_hint}],
                temperature=0.0,
                prompt_id=prompt_id,
                call_id=f"kgTopicStory.{stage}.olc",
            )
            parsed = parse_llm_json(text)
            if parsed is not None:
                model = f"olc:{client._chat_model}"
        except Exception as exc:  # noqa: BLE001 (fallback best effort)
            print(f"warning: OLC fallback failed: {exc}", file=sys.stderr)
    if parsed is None and DI_FALLBACK:
        try:
            client = _di_client()
            text = client.chat(
                [{"role": "user", "content": body + json_hint}],
                prompt_id=prompt_id,
                call_id=f"kgTopicStory.{stage}.di",
            )
            parsed = parse_llm_json(text)
            if parsed is not None:
                model = f"deepinfra:{client._chat_model}"
        except Exception as exc:  # noqa: BLE001 (fallback best effort)
            print(f"warning: DeepInfra fallback failed: {exc}",
                  file=sys.stderr)
    return parsed, model


def gather_candidates(rows: list[Mapping[str, Any]],
                      statements: dict[int, list[dict]]) -> list[dict]:
    cands = []
    for row in rows:
        pair_id = row["pair_id"]
        stmts = statements.get(pair_id, [])
        cands.append({
            "key": f"pair-{pair_id}",
            "kind": "pair",
            "pair_id": pair_id,
            "file_sid": row["file_sid"],
            "facts": _digest_facts(row["facts_json"] or {}),
            "statements": [{"stage": s["stage"], "doc_sid": s["doc_sid"],
                            "fields": _digest_facts(s["fields"] or {})}
                           for s in stmts],
            "meeting_date": meeting_date_of(row["facts_json"] or {}, stmts),
        })
    return cands


STAGE_LABELS = {
    "request": "Antrag/Vorschlag",
    "response": "Verwaltungsantwort",
    "grounding": "verifizierte Sachdaten",
}


def evidence_digest(cands: list[dict], arts: list[dict]) -> str:
    parts = []
    for c in cands:
        lines = [f"- Genehmigungspaar {c['pair_id']} "
                 f"(sid={c['file_sid']}, Sitzung={c['meeting_date']})"]
        for key, val in c["facts"].items():
            if key == "meeting_date":
                lines.append(f"  [verifizierte Sachdaten] {key}: {val}")
            else:
                lines.append(f"  {key}: {val}")
        for s in c["statements"]:
            label = STAGE_LABELS.get(s["stage"], s["stage"])
            fields = " | ".join(f"{k}: {v}" for k, v in s["fields"].items())
            lines.append(f"  [{label}, doc_sid={s['doc_sid']}] {fields}")
        parts.append("\n".join(lines))
    for a in arts:
        parts.append(f"- [Öffentliches Argument, nicht-authoritativ] "
                     f"Newsletter {a['date']} „{a['title']}“ ({a['path']}): "
                     f"{a['excerpt']}")
    return "\n".join(parts)


def apply_filter(cands: list[dict], arts: list[dict], raw: Any,
                 max_areas: int) -> tuple[dict[str, list[dict]],
                                          dict[str, list[dict]], int]:
    verdicts: dict[str, dict] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("key"):
                verdicts[str(item["key"])] = item
    kept_pairs: dict[str, list[dict]] = {}
    kept_docs: dict[str, list[dict]] = {}
    filtered = 0
    for cand in cands:
        verdict = verdicts.get(cand["key"])
        if not verdict or not verdict.get("related"):
            filtered += 1
            continue
        area = str(verdict.get("area") or "Sonstiges").strip() or "Sonstiges"
        kept_pairs.setdefault(area, []).append(cand)
    for art in arts:
        verdict = verdicts.get(art["key"])
        if not verdict or not verdict.get("related"):
            filtered += 1
            continue
        area = str(verdict.get("area") or "Sonstiges").strip() or "Sonstiges"
        kept_docs.setdefault(area, []).append(art)
    if len(kept_pairs) > max_areas:
        ranked = sorted(kept_pairs.items(),
                        key=lambda kv: -len(kv[1]))
        keep = dict(ranked[:max_areas])
        overflow = [cand for _, cands_ in ranked[max_areas:] for cand in cands_]
        keep.setdefault("Sonstiges", []).extend(overflow)
        kept_pairs = keep
    return kept_pairs, kept_docs, filtered


def _story_budget_check(text: str) -> int:
    return len(text.split())


def write_story(
    term: str, area: str, pairs: list[dict], arts: list[dict],
) -> tuple[dict, dict[str, Any] | None]:
    views_out, model = call_llm(
        "views", PROMPT_VIEWS_ID, PROMPT_VIEWS,
        term=term, area=area, facts=evidence_digest(pairs, arts),
    )
    views = views_out.get("views") if isinstance(views_out, dict) else None
    if not isinstance(views, list) or not views:
        return {}, None
    views = [str(v) for v in views][:3]
    evidence = evidence_digest(pairs, arts)
    extra = ""
    models = [model] if model else []
    story_out = None
    for attempt in range(2):
        story_out, model = call_llm(
            "write", PROMPT_STORY_ID, PROMPT_STORY,
            term=term, area=area, views=", ".join(views),
            evidence=evidence, extra=extra, max_words=STORY_MAX_WORDS,
        )
        if model and model not in models:
            models.append(model)
        if not isinstance(story_out, dict) or not story_out.get("story"):
            return {}, None
        words = _story_budget_check(str(story_out["story"]))
        if words <= STORY_MAX_WORDS:
            break
        extra = TRIM_EXTRA.format(words=words, max_words=STORY_MAX_WORDS)
    trimmed = _story_budget_check(str(story_out["story"])) > STORY_MAX_WORDS
    return story_out, {"views": views, "model": models,
                       "length_trimmed": trimmed}


def render_story_md(term: str, area: str, pairs: list[dict],
                    arts: list[dict], story: str) -> str:
    meetings = "; ".join(
        f"Paar {c['pair_id']} @ {c['meeting_date'] or 'ohne Datum'}"
        for c in pairs
    )
    newsletters = "; ".join(f"{a['date']} {a['title']}" for a in arts) or "-"
    header = (
        f"> **Hinweis:** KI-generierter Bericht (Modell, temperature 0). "
        f"Gemeinderats-Ebene (kg-Auszug: {meetings or '-'}) ist "
        f"authoritativ; Newsletter-Auszüge ({newsletters}) sind "
        f"nicht-authoritative Stadtkommunikation.\n\n"
    )
    return header + story.rstrip() + "\n"


def _used_sources(pairs: list[dict], arts: list[dict]) -> dict:
    meetings = []
    for c in pairs:
        doc_sids = sorted({s["doc_sid"] for s in c["statements"]
                           if s.get("doc_sid")})
        source_refs = []
        for s in c["statements"]:
            refs = (s["fields"] or {}).get("source_refs") or []
            if isinstance(refs, list):
                source_refs.extend(str(r) for r in refs)
        meetings.append({"pair_id": c["pair_id"], "file_sid": c["file_sid"],
                         "doc_sids": doc_sids, "meeting_date": c["meeting_date"],
                         "source_refs": sorted(set(source_refs))})
    newsletters = [{"path": a["path"], "date": a["date"], "title": a["title"]}
                   for a in arts]
    return {"meetings": meetings, "newsletters": newsletters}


def _unique_path(out_dir: Path, stem: str) -> Path:
    path = out_dir / f"{stem}.md"
    counter = 2
    while path.exists():
        path = out_dir / f"{stem}-{counter}.md"
        counter += 1
    return path


def slugify(*parts: str) -> str:
    joined = "-".join(parts)
    for umlaut, ascii_form in UMLAUT_TO_ASCII.items():
        joined = joined.replace(umlaut, ascii_form)
    nfkd = unicodedata.normalize("NFKD", joined)
    ascii_part = nfkd.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_part).strip("-")
    return slug or "thema"


def run_term(
    conn: Any, term: str, args: argparse.Namespace, out_dir: Path,
) -> dict[str, Any]:
    tokens = term.split()
    token_variants = [build_term_variants(tok, expand=not args.no_variants)
                      for tok in tokens]
    counts, rows = collect_groundings(conn, token_variants, args.limit)
    rows = rows[:args.limit]
    statements = collect_statements(conn, [r["pair_id"] for r in rows])
    cands = [c for c in gather_candidates(rows, statements)
             if _in_span(c["meeting_date"], args.from_date, args.to_date)]
    arts_all = collect_newsletter(args.newsletter_dir, token_variants,
                                  args.from_date, args.to_date)
    arts = arts_all[:args.limit]
    for i, art in enumerate(arts):
        art["key"] = f"doc-{i}"
    per_token = {tok: counts[f"tok{i}"] for i, tok in enumerate(tokens)}
    result: dict[str, Any] = {
        "term": term, "tokens": tokens,
        "token_matches": per_token,
        "scanned": counts["scanned"], "matched": counts["matched"],
        "newsletter_articles": len(arts_all),
        "status": "ok",
    }
    if not cands and not arts:
        result.update(status="empty", stories=0, filtered=0)
        return result

    candidate_json = json.dumps(
        [{"key": c["key"], "kind": c["kind"],
          "facts": c["facts"],
          "statements": c["statements"],
          "meeting_date": c["meeting_date"]}
         for c in cands]
        + [{"key": a["key"], "kind": "newsletter", "title": a["title"],
            "date": a["date"], "excerpt": a["excerpt"]} for a in arts],
        ensure_ascii=False,
    )
    filter_out, _ = call_llm(
        "filter", PROMPT_FILTER_ID, PROMPT_FILTER,
        term=term, candidates=candidate_json, max_areas=args.areas,
    )
    if filter_out is None:
        result.update(status="failed", reason="filter-unparseable",
                      stories=0, filtered=0)
        return result
    kept_pairs, kept_docs, filtered = apply_filter(
        cands, arts, filter_out, args.areas
    )
    stories = 0
    areas_out = []
    for area, pairs in kept_pairs.items():
        doc_area = kept_docs.get(area, [])
        story_out, meta = write_story(term, area, pairs, doc_area)
        if not story_out:
            continue
        slug = slugify(term, area)
        md_path = _unique_path(out_dir, slug)
        md_path.write_text(render_story_md(term, area, pairs, doc_area,
                                           str(story_out["story"])),
                           encoding="utf-8")
        data = dict(meta or {})
        data.update({
            "term": term, "areas_label": area,
            "guesses": {k: story_out.get(k) for k in
                        ("topics", "tags", "qualifiers", "aspects")},
            "sources": _used_sources(pairs, doc_area),
            "provenance": {
                "run_at": datetime.datetime.now().isoformat(timespec="seconds"),
                "prompt_ids": {"filter": PROMPT_FILTER_ID,
                               "views": PROMPT_VIEWS_ID,
                               "story": PROMPT_STORY_ID},
                "model": data.get("model"),
                "length_trimmed": data.get("length_trimmed", False),
                "counts": {"scanned": counts["scanned"],
                           "matched": counts["matched"],
                           "candidates": len(cands),
                           "filtered": filtered,
                           "kept_pairs": len(pairs),
                           "kept_newsletters": len(doc_area)},
                "token_matches": per_token,
                "timespan": [args.from_date, args.to_date],
            },
        })
        (out_dir / f"{md_path.stem}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8")
        stories += 1
        areas_out.append(area)
    result.update(stories=stories, filtered=filtered, areas=areas_out)
    return result


def summarize_run(results: list[dict]) -> str:
    lines = ["=== run summary ==="]
    for res in results:
        token_txt = ", ".join(
            f"{t}={n}" for t, n in res.get("token_matches", {}).items())
        lines.append(
            f"{res['term']}: status={res['status']} matched={res.get('matched', 0)}"
            f"/scanned={res.get('scanned', 0)} "
            f"newsletter={res.get('newsletter_articles', 0)} "
            f"filtered={res.get('filtered', 0)} stories={res.get('stories', 0)} "
            f"[tokens: {token_txt}]"
        )
    ok = sum(1 for r in results if r["status"] in ("ok", "empty"))
    lines.append(f"terms ok/empty: {ok}/{len(results)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="grounded topical stories from kg groundings + "
                    "communal newsletter (read-only DB, local stories/)",
    )
    parser.add_argument("terms", nargs="*", metavar="TERM",
                        default=DEFAULT_TERMS,
                        help="search term(s); defaults to the seed list")
    parser.add_argument("--from", dest="from_date", default=None,
                        metavar="YYYY-MM-DD", help="timespan start")
    parser.add_argument("--to", dest="to_date", default=None,
                        metavar="YYYY-MM-DD", help="timespan end")
    parser.add_argument("--out", default=DEFAULT_OUT_DIR,
                        help="output directory (default: %(default)s)")
    parser.add_argument("--newsletter-dir", default=NEWSLETTER_DIR,
                        help="newsletter corpus root (default: %(default)s)")
    parser.add_argument("--no-variants", action="store_true",
                        help="search the term as-is only (no orthographic "
                             "variant expansion)")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help="candidates entering the LLM stage per term "
                             "(default: %(default)s)")
    parser.add_argument("--areas", type=int, default=DEFAULT_AREAS,
                        help="max topical areas per term (default: "
                             "%(default)s)")
    args = parser.parse_args(argv)
    terms = list(dict.fromkeys(args.terms or DEFAULT_TERMS))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    with get_engine(readonly=True).connect() as conn:
        for index, term in enumerate(terms, start=1):
            print(f"[{index}/{len(terms)}] term: {term}", file=sys.stderr)
            try:
                results.append(run_term(conn, term, args, out_dir))
            except Exception as exc:  # noqa: BLE001 (manual tool containment)
                results.append({"term": term, "status": "failed",
                                "reason": str(exc)})
                continue
    print(summarize_run(results))
    ok = any(r.get("status") in ("ok", "empty") for r in results)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
