"""Quoted-phrase parsing for user queries (change: quoted-phrase-search).

A user can mark a word combination as a single search term with straight
double quotes — ``suche "die Anstoß"`` searches the phrase verbatim
instead of whole-string trigram similarity over both words. The sanitizer
(``validate_user_query``) allows the straight double quote exclusively as
a phrase delimiter; THIS module owns the structural rules and the parsing:

- at most ``MAX_PHRASES`` quoted spans per query,
- spans are non-empty (whitespace-only = empty) and non-nested (a single
  quote character scans as a deterministic toggle — any apparent nesting
  parses into sequential spans),
- a span is at most ``MAX_SPAN_CHARS`` characters,
- only the straight double quote ``"`` (U+0022) delimits; single quotes,
  backticks and typographic quotes are separate characters the sanitizer
  rejects on its own.

Two query forms travel through the pipeline (design D3):

- **raw** — the user input with quotes kept: thread state, follow-up
  concatenation, result echo (recipients re-parse quotes on demand).
- **bare** — quote-free form with the span words kept inline: every
  LLM-facing surface (decoder, rerank, summarizer) and the embedding
  inputs. ``bare_query`` degrades gracefully — on malformed quoting it
  returns the whitespace-normalized input instead of raising (internal
  surfaces never re-validate; a thread concat can exceed the span count).

Strictness: ``split_quoted(query)`` (default) raises
:class:`QuotedPhraseError` for malformed quoting — the sanitizer maps that
to HTTP 400 with the error's German message. ``split_quoted(query,
strict=False)`` is the recall-side tolerant parse (unclosed quote is
treated as a span to the end of the string, empty/oversized spans handled,
span count silently capped) — recall must never fail on stored/concatenated
queries that bypass re-validation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Tuple

MAX_PHRASES = 3
MAX_SPAN_CHARS = 150
QUOTE = '"'

# precompiled scan pairs
_MULTI_SPACE = re.compile(r"\s+")


class QuotedPhraseError(ValueError):
    """A query violates the quoted-phrase structural rules. ``kind`` is one
    of ``unbalanced``, ``empty``, ``too_long``, ``too_many``; the message is
    the user-facing German 400 detail (the sanitizer surfaces it verbatim)."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.kind_message = message


@dataclass
class QuotedSplit:
    """Parse result. ``spans`` are (start, end) offsets of the span CONTENT
    (between the quotes) in ``raw`` — used by the rewrite masking."""

    raw: str
    bare: str
    phrases: List[str]
    spans: List[Tuple[int, int]]


def _squash(text: str) -> str:
    return _MULTI_SPACE.sub(" ", text).strip()


def split_quoted(query: str, strict: bool = True) -> QuotedSplit:
    """Parse straight-double-quoted spans out of *query*.

    Returns a :class:`QuotedSplit` with the raw input, the bare (quote-free,
    whitespace-normalized) form, the phrase texts and their span offsets.
    With ``strict`` set, raises :class:`QuotedPhraseError` for unbalanced
    quotes, empty spans, oversized spans or too many spans."""

    raw = query or ""
    quotes = [i for i, ch in enumerate(raw) if ch == QUOTE]
    if len(quotes) % 2 == 1:
        if strict:
            raise QuotedPhraseError(
                "unbalanced",
                "Die Anfrage enthält ein nicht geschlossenes Anführungszeichen. "
                "Bitte setzen Sie Anführungszeichen paarweise.")
        # tolerate: the unterminated span reaches the end of the string
        closes = quotes[1::2] + [len(raw)]
    else:
        closes = quotes[1::2]

    phrases: List[str] = []
    spans: List[Tuple[int, int]] = []
    for a, b in zip(quotes[0::2], closes):
        content = raw[a + 1:b]
        if not content.strip():
            if strict:
                raise QuotedPhraseError(
                    "empty",
                    "Die Anfrage enthält leere Anführungszeichen. "
                    "Bitte tragen Sie einen Suchbegriff ein.")
            continue
        if strict and len(content) > MAX_SPAN_CHARS:
            raise QuotedPhraseError(
                "too_long",
                f"Der Begriff in Anführungszeichen ist zu lang "
                f"(maximal {MAX_SPAN_CHARS} Zeichen).")
        if len(phrases) >= MAX_PHRASES:
            if strict:
                raise QuotedPhraseError(
                    "too_many",
                    f"Bitte verwenden Sie maximal {MAX_PHRASES} Begriffe "
                    f"in Anführungszeichen.")
            continue
        phrases.append(_squash(content))
        spans.append((a + 1, b))

    bare = _squash(raw.replace(QUOTE, " "))
    return QuotedSplit(raw=raw, bare=bare, phrases=phrases, spans=spans)


def bare_query(query: str) -> str:
    """Quote-free form of *query* for prompt- and embedding-facing surfaces.

    Never raises: malformed quoting degrades to the whitespace-normalized
    input (internal surfaces carry no 400 path)."""
    try:
        return split_quoted(query, strict=False).bare
    except Exception:  # pragma: no cover - defensive: below is equivalent
        return _squash((query or "").replace(QUOTE, " "))
