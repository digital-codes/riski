"""Query person→institution rewrite (change: query-person-rewrite).

Rewrites person-addressing German query patterns to broader institutional
targets ("welches Gremium, Amt, Fraktion oder Partei") directly after input
sanitation, before intent decoding and retrieval. Deterministic: static
pattern registry, no model call, single pass (the replacement phrase never
matches a pattern), safe to apply again (idempotent, e.g. after the thread
layer has combined an effective query).

Logging contract: callers log pattern ids and span offsets only — this
module never logs or returns the matched query text beyond its return value,
and the returned ``matches`` entries carry offsets, not snippets.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTRY = REPO_ROOT / "config" / "queryRewrites.yaml"


class RewriteRule:
    __slots__ = ("id", "rx", "replacement")

    def __init__(self, rid: str, pattern: str, replacement: str):
        self.id = rid
        # word-boundary + tolerant whitespace; case-insensitive; no DOTALL
        # (\s+ already spans newlines inside multiword patterns)
        self.rx = re.compile(r"\b(?:" + pattern + r")\b", re.IGNORECASE)
        self.replacement = replacement

    def __repr__(self) -> str:  # debugging only, no content
        return f"<RewriteRule {self.id}>"


def load_rules(path: Optional[Path] = None) -> List[RewriteRule]:
    """Compile the registry; raises on malformed entries (fail loud at
    startup, then fail open per request via the caller)."""
    p = Path(path) if path else DEFAULT_REGISTRY
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    rules = []
    for entry in data.get("rules", []):
        rid = entry.get("id")
        pattern = entry.get("pattern")
        replacement = entry.get("replacement")
        if not rid or not pattern or not replacement:
            raise ValueError(f"queryRewrites: incomplete rule entry {entry!r}")
        rules.append(RewriteRule(rid, pattern, replacement))
    if rules:
        joined = " ".join(r.replacement for r in rules)
        for r in rules:
            if r.rx.search(joined):
                raise ValueError(
                    f"queryRewrites: replacement of {r.id} matches another "
                    "rule - single-pass guarantee violated")
    return rules


_RULES: Optional[List[RewriteRule]] = None
_LOAD_ERROR: Optional[str] = None


def _rules() -> List[RewriteRule]:
    """Lazy singleton; a broken registry fails open (no rewrite) and is
    reported once."""
    global _RULES, _LOAD_ERROR
    if _RULES is not None:
        return _RULES
    try:
        _RULES = load_rules()
    except Exception as exc:  # noqa: BLE001 - registry is configuration
        _LOAD_ERROR = repr(exc)
        _RULES = []
    if _LOAD_ERROR:
        print(f"[query-rewrite] registry disabled: {_LOAD_ERROR}", flush=True)
    return _RULES


def _rewrite_plain(
    text: str, active: List[RewriteRule],
) -> Tuple[str, List[Tuple[str, int, int]]]:
    """Single-pass rewrite core (original offsets relative to *text*)."""
    matches: List[Tuple[str, int, int]] = []
    out = text
    shift = 0
    for rule in active:
        for m in rule.rx.finditer(out):
            s, e = m.start() + shift, m.end() + shift
            rep = rule.replacement
            out = out[:m.start()] + rep + out[m.end():]
            shift += len(rep) - ((m.end() - m.start()))
            matches.append((rule.id, s, s + len(rep)))
    return out, matches


def rewrite_query(
    text: str, rules: Optional[List[RewriteRule]] = None,
) -> Tuple[str, List[Tuple[str, int, int]]]:
    """Rewrite person-addressing patterns; returns (new_text, matches)
    where matches are (rule_id, start, end). Applied once per invocation;
    safe to call again (idempotent).

    change: quoted-phrase-search — quoted spans are literal user terms:
    the query is split at the quoted spans (a quoted span = opening quote,
    content, closing quote — kept as one verbatim piece) and only the
    unquoted text between them is rewritten; a pattern can therefore never
    splice into a phrase. Match log positions are per-segment
    (segment offset + rewritten position) — pattern-id + offsets only,
    as before."""
    active = rules if rules is not None else _rules()
    matches: List[Tuple[str, int, int]] = []
    if not text:
        return text, matches
    from src.search.queryPhrase import QUOTE, split_quoted
    spans = split_quoted(text, strict=False).spans if QUOTE in text else []
    if not spans:
        return _rewrite_plain(text, active)

    pieces: List[str] = []
    cursor = 0
    for a, b in spans:
        seg = text[cursor:a]  # unquoted text incl. the opening quote at a-1
        if seg:
            seg_new, seg_matches = _rewrite_plain(seg, active)
            pieces.append(seg_new)
            matches.extend(
                (rid, cursor + s, cursor + e) for rid, s, e in seg_matches)
        else:
            pieces.append(seg)
        pieces.append(text[a:b])  # span content incl. both quotes, verbatim
        cursor = b
    tail = text[cursor:]  # trailing text incl. the last closing quote
    if tail:
        tail_new, tail_matches = _rewrite_plain(tail, active)
        pieces.append(tail_new)
        matches.extend(
            (rid, cursor + s, cursor + e) for rid, s, e in tail_matches)
    else:
        pieces.append(tail)
    return "".join(pieces), matches


def rewrite_and_log(
    text: str, log: Callable[..., None], log_args: Tuple = (),
) -> str:
    """Convenience for API wiring: rewrite and emit the pattern-id+offset
    event (never raw or rewritten query text)."""
    new_text, matches = rewrite_query(text)
    if matches:
        try:
            log("query rewritten: %s",
                ["%s@%d-%d" % m for m in matches], *log_args)
        except Exception:  # noqa: BLE001 - logging must not break the path
            pass
    return new_text
