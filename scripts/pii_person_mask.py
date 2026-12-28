#!/usr/bin/env python3
"""
pii_person_mask.py - sentence-level person-name masking (privacy improvement)

Improves the PII mirror columns of the riski_agentic database:

    File         teaser_pii    (row key: sid)
    File_chunks  text_pii      (row key: file_sid + chunk_index)

HARD RULE: the original, non-_pii columns (``File.teaser`` /
``File_chunks.text``) are NEVER written. They are read-only sources; every
write goes exclusively to the *_pii mirror columns. The mirror is fully
re-derived from the raw text on every run: idempotent, and street-name
damage from the older vocabulary pass (e.g. ``XXXX-XXXXXXXXX-Straße``)
heals automatically.

Gated-table audit (change: person-privacy-port): this pipeline reads
``District``/``Location`` stems and the raw/``*_pii`` document columns —
it never touches ``"Person"``/``"Person_meta"`` (the RLS-gated table,
capability person-privacy), so no ``app.access_level`` credential is
needed here; the masking vocabulary is supplied by the two mirrored
pass-pipeline scripts (``src.update.pgPiiMask`` /
``pii_givenvocab_mask``), which are the credentialed decrypt-paths.

How it works
  1. read raw + mirror; map previously-masked char spans (diff raw vs
     mirror; equal lengths => exact positions),
  2. walk the RAW text sentence by sentence (spaCy de_core_news_md, NER +
     sentencizer) and classify every PER-labeled span through a guard
     chain (below),
  3. drop previous mask spans that sit inside a street/place compound
     ending in a way/street suffix (restores ``Hans-Sachs-Straße 10``),
  4. rebuild the mirror = raw, with every surviving old span plus every new
     person-name span replaced by a same-length run of ``X``; cell length
     (and each sentence's length) stays constant and the chunk offsets
     (``char_start``/``char_end``) remain valid.

Guard chain ("think twice: person or place"):
  * suffix guard: hyphen-chained compound must not end in a street/place/
    building suffix (Straße, Weg, Platz, Hof, ...), extended right across
    '-' so "Hans-Sachs" in "Hans-Sachs-Straße" is seen as street,
  * location stems: districts/localities (District/Location tables + well
    known Karlsruhe parts) and derived forms (Stupfericher, Grötzinger),
  * POS guard: name tokens must be PROPN (kills Kita, Pflegeheim, Feedback),
  * council-vocabulary substrings (Ausschuss, Fraktion, Planungs-...) and
    full-role words (Oberbürgermeister, Mitglied, ...) are never masked;
    honorific titles (Frau/Herr/Dr.) are stripped from the mask span,
  * markdown neutralization (tables/images/URLs/bold) with 1:1 length,
  * shape: Latin letters only, name-like capitalization, no digits/junk.

Policy (user preference): prefer masking a non-name over missing a person
name. Every PER entity that passes the guards is masked — multi-token names
and single tokens with person context (STRONG) as well as single tokens
without context (WEAK auto-mask). The optional summarizer-LLM stage
(private.SUMMARY_*, --no-llm to skip) is a RECALL booster only: it reviews
windows without NER hits (mid-sentence proper nouns nobody labeled and
windows around weak hits) and returns additional guarded person names found
there — false negatives are the harm, false positives are accepted.

Usage (needs /home/agent/bin/python - has spacy, psycopg2, requests):

    python scripts/pii_person_mask.py --file --csv changes.csv            # dry run
    python scripts/pii_person_mask.py --file --csv changes.csv --apply    # write
    python scripts/pii_person_mask.py --chunk --csv changes.csv --apply   # write chunks
    python scripts/pii_person_mask.py --file --csv changes.csv --no-llm   # spaCy only

  [--llm-workers 8] [--llm-batch 20] [--no-llm]

Row-scoped maintenance runs: add `--sid N` to mask only File row N
(--file) or all chunks of file N (--chunk) — the update-pipeline hook for
newly ingested entries.

Writes one CSV line (table, sid | table, file_sid, chunk_index) per row
whose mirror is modified. Rows without modification are not logged.
Without --apply nothing is written (dry-run preview).
"""

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg2
import requests
import spacy

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from src import private  # noqa: E402  (DB_USER/DB_PWD/DB_NAME/DB_HOST, SUMMARY_*)

BATCH_ROWS = 400
PROGRESS_EVERY_S = 20.0

# ---------------------------------------------------------------------------
# guard data
# ---------------------------------------------------------------------------

_SUFFIXES = [
    "strasse", "straße", "str", "weg", "pfad", "steg", "steige", "gasse",
    "allee", "ring", "damm", "ufer", "brücke", "tunnel", "tor", "platz",
    "hof", "chaussee", "promenade", "brunnen", "garten", "wiese",
    "schule", "gymnasium", "realschule", "hochschule", "fakultät",
    "bibliothek", "klinikum", "hospital", "bad", "halle", "stadion",
    "museum", "mühle", "friedhof", "kirche", "kapelle", "turm", "haus",
    "bahnhof", "haltestelle", "heim", "stift", "kloster", "schloss",
    "wohnanlage", "siedlung", "berg", "tal", "grund", "feld", "wald",
    "bach", "see", "weiher", "graben", "kanal", "steig", "insel", "park",
]
_SUFFIX_RE = re.compile("(?i)(" + "|".join(_SUFFIXES) + r")\Z")
_SUFFIX_SET = {s.lower() for s in _SUFFIXES}

_PARTICLES = {"von", "van", "de", "del", "della", "di", "da", "zu", "zum",
              "zur", "der", "den", "la", "le", "y", "ibn", "bint"}

# honorific / function-title tokens, stripped from the replacement span
_TITLES = {"frau", "herr", "herrn", "fau", "fräulein", "dr", "prof", "dipl",
           "ing", "mag", "stv", "stellv", "vertreter", "vertreterin"}

_CONTEXT_RE = re.compile(
    r"(?i)\b(?:frau|herr|herrn|fau|dr\.?|prof\.?|stadtrat|stadträtin|"
    r"gemeinderat(in)?|ortschaftsrat|ortsvorsteher(in)?|bürgermeister(in)?|"
    r"oberbürgermeister(in)?|landrat|landrätin|vorsitzende[rdn]?|"
    r"leitungs?:?|autor(in)?:?|berichterstatter(in)?:?|mitglied(er)?n?:?|"
    r"gewählt:?|namentlich:?|anwesend:?|referent(in)?:?|\bstv\.?)\W*$")

# token-substring vocabulary that is never a person
_STOP_SUBSTR = [
    "ausschuss", "gremium", "fraktion", "dezernat", "behörde", "abteilung",
    "dienststelle", "vorlage", "antrag", "anfrage", "beschlu", "satzung",
    "verordnung", "richtlinie", "planungs", "programm", "projekt",
    "maßnahme", "korridor", "matrix", "kita", "pflegeheim", "verwaltung",
    "sachstand", "fraktions", "gemeinderats", "ortschaftsrats", "stadtrats",
    "landtags", "bundesrats", "sprecher", "sitzung", "protokoll",
]

_STOP_WORDS_FULL = {
    "gremium", "ausschuss", "fraktion", "dezernat", "behörde", "stadt",
    "gemeinderat", "stadtrat", "landrat", "orff", "corona", "kita",
    "pflegeheim", "aula", "feedback", "studi", "terminus", "phon",
    "anwesend", "mitglied", "vertreter", "vertreterin", "stadträtin",
}

# role/function words inside an entity token -> salvageable leading junk
_ROLE_TOK_RE = re.compile(r"(?i)(bürgermeister|stadtrat|landrat|ortschaftsrat|"
                          r"orchester|vorsteher|referent|sprecher|mitglied|"
                          r"vertreter|vorsitz|dezernent|präsident|direktor|"
                          r"beamte|fraktion|ausschuss|gremium|\bamt\b|leiter)")

_X_RUN = re.compile(r"X{3,}")

_JUNK_CHARS = set('|[](){}!¡?¿*§$€%&<>="~^°`+#_')

_Latin_re = re.compile(r"[A-Za-zÄÖÜäöüß]")

_NEUTRAL_RES = [
    re.compile(r"<!\[CDATA\[[^>\n]*\]\]>"),     # CDATA (no \n crossing)
    re.compile(r"<!DOCTYPE[^>\n]*>"),           # doctype
    re.compile(r"<!--[^>\n]*-->"),              # comments
    re.compile(r"</?[a-zA-Z][^<>\n]{0,120}>"),  # html/xml tags
    re.compile(r"&[a-zA-Z#0-9]{1,8};"),         # entities &amp; &#160;
    re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)"),   # ![alt](img)
    re.compile(r"\][ \t]*\([^)\n]*\)"),         # ](link) — link text kept
    re.compile(r"https?://\S+"),                # URLs
    re.compile(r"[\w.+-]+@[\w.-]+\.\w+"),       # e-mails
    re.compile(r"\|+"),                         # table glyphs
    re.compile(r"-{3,}|_{3,}|={3,}|~{3,}"),     # separators
    re.compile(r"\*+|`+|_{1,2}"),               # markdown emphasis
    re.compile(r"#{1,6}(?= )"),                 # heading hashes
]


def neutralize(text: str) -> str:
    """Same-length whitespace replacement of markdown noise (offsets intact)."""
    for rx in _NEUTRAL_RES:
        text = rx.sub(lambda m: " " * len(m.group(0)), text)
    return text


def merge_spans(spans):
    out = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            if e > out[-1][1]:
                out[-1][1] = e
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _last_letter(chain_text):
    for tok in reversed(re.split(r"[-\s.]", chain_text)):
        if _Latin_re.search(tok):
            return tok
    return ""


def is_street_compound(text: str, s: int, e: int) -> bool:
    """True when span, extended right across ('-'|'‑'), ends in a suffix
    ("Hans-Sachs" in "Hans-Sachs-Straße", "Max-von-Laue" in "-Str." ...)."""
    chain = text[s:e]
    pos = e
    while pos < len(text) and text[pos] in "-‑":
        nxt = pos + 1
        while nxt < len(text) and _Latin_re.match(text[nxt]):
            nxt += 1
        chain += text[pos:nxt]
        pos = nxt
    last = _last_letter(chain).lower().rstrip(".")
    return bool(last) and bool(_SUFFIX_RE.search(last))


def latin_ok(txt: str) -> bool:
    """Letters/umlauts/spaces/hyphens/initial-dots only (rejects CJK etc.)."""
    for ch in txt:
        if ch.isspace() or _Latin_re.match(ch):
            continue
        if ord(ch) < 0x2000 and ch.isalpha():     # other latin accents
            continue
        if ch in "-'\u2011.":
            continue
        return False
    return True


def shape_pieces(text, s, e, guards):
    """Structural validation of the span's name pieces. Returns None or a
    reason string. pieces = token split at hyphens/dots (keeps 'R.Karg').
    Mid-span title pieces are tolerated ('Dr. Adam Müller'); an all-title
    span is still rejected."""
    txt = text[s:e]
    if _X_RUN.fullmatch(txt):
        return "xrun"
    if len(txt.strip()) < 3 or any(ch.isdigit() for ch in txt):
        return "digits-or-short"
    if any(ch in _JUNK_CHARS for ch in txt):
        return "junk"
    if not latin_ok(txt):
        return "nonlatin"
    name_pieces = 0
    title_hits = []
    for tok in re.split(r"[\s]+", txt):
        low_tok = tok.lower()
        for piece in re.split(r"[-\u2011.]+", tok):
            if not piece:
                continue
            low = piece.lower()
            if _X_RUN.fullmatch(piece) or low in _PARTICLES:
                continue
            if not any(c.isalpha() for c in piece):
                continue                # numeric/garbled piece: not a name
            if len(piece) == 1:
                if piece.isupper():
                    continue
                return "case:" + tok
            first = next(c for c in piece if c.isalpha())
            if not first.isupper():
                return "case:" + tok
            # acronyms (SPD, CDU, KULT, TSK, ...) are orgs/thing-names,
            # never person names; mixed-caps short forms (AfD) too
            letters = [c for c in piece if c.isalpha()]
            if len(letters) >= 2 and not any(c.islower() for c in letters):
                return "acronym:" + tok
            if re.fullmatch(r"[A-ZÄÖÜ][a-zäöü]{1,2}[A-ZÄÖÜ]{1,3}", piece):
                return "acronym:" + tok
            if low in _TITLES:
                title_hits.append(tok)
                continue                # mid-span titles may precede a name
            if low in _STOP_WORDS_FULL or any(sub in low for sub in _STOP_SUBSTR):
                return "stopword:" + tok
            for stem in guards.loc_stems:
                if low.startswith(stem) or (
                        len(stem) >= 6 and stem.endswith("en")
                        and low.startswith(stem[:-2])):
                    return "location:" + tok
            name_pieces += 1          # a validated name piece
    if title_hits and not name_pieces:
        return "title:" + title_hits[0]
    return None


def person_context_before(text, start, max_look=40):
    pre = text[max(0, start - max_look):start].replace("\n", " ")
    return bool(_CONTEXT_RE.search(pre))


# ---------------------------------------------------------------------------
# LLM recall booster
# ---------------------------------------------------------------------------

_LLM_SYS = (
    "Du bist ein präziser Assistent zur Erkennung von Personennamen in "
    "deutschen Gemeinderats-Dokumenten. Nenne in jedem Auszug ALLE "
    "Personennamen (Vor- und/oder Nachnamen von Menschen) als "
    "wortgenaue Teilzeichenketten.\n"
    "Das schließt ein: Genitiv-Formen mit angehängtem s oder Apostroph "
    "(z. B. 'Mentrups') und Namen, die Bestandteil eines Kompositums sind "
    "(z. B. 'Mentrupblase') - gib sie wortgenau zurück.\n"
    "Niemals nennen: Straßen/Weg/Platz-Namen (Mozartstraße, Hans-Sachs-Weg, "
    "Max-von-Laue-Str.), Gebäude/Institutionen (Hans-Sachs-Gymnasium, "
    "Orff-Institut), Ortsteile/Städte (Stupferich, Grötzingen, Durlach, "
    "Karlsruhe), Funktionstitel (Oberbürgermeister, Mitglied, Stadtrat), "
    "Gremien/Fraktionen (Ausschuss, Fraktion, Kult-Gemeinderatsfraktion), "
    "Firmen (GmbH), Methoden/Systeme (Saint-Laguë), Dinge (Kita, "
    "Pflegeheim, Aula, Corona, Orff bei Musik).\n"
    "Antworte AUSSCHLIESSLICH mit JSON:\n"
    '{"auszuege": [{"nr": <n>, "personen": ["<wortgenauer Name>"]}]}\n'
    "Leeres Personen-Array, wenn kein Personenname vorkommt. Niemals Namen "
    "erfinden oder ändern.")


def llm_extract_batch(url, key, model, items, timeout=120, retries=2):
    """items: [(nr, window_text)] -> ({nr: [names]}, error|None)."""
    prompt = "\n\n".join(f"Auszug {nr}:\n{txt}" for nr, txt in items)
    msgs = [{"role": "system", "content": _LLM_SYS},
            {"role": "user", "content": prompt}]
    last_err = None
    for attempt in range(retries + 5):
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {key}"},
                              json={"model": model, "temperature": 0.0,
                                    "messages": msgs}, timeout=timeout)
            if r.status_code in (429, 500, 502, 503, 504):
                retry_after = r.headers.get("Retry-After")
                try:
                    wait = float(retry_after) if retry_after \
                        else 3.0 * (2 ** attempt)
                except ValueError:
                    wait = 3.0 * (2 ** attempt)
                wait = min(wait, 45)
                last_err = f"HTTP {r.status_code}"
                time.sleep(wait)
                continue
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]
            return _parse_llm_json(content), None
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
            time.sleep(min(3.0 * (2 ** attempt), 30))
    return {}, last_err


def _parse_llm_json(content: str) -> dict:
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S)
    a, b = content.find("{"), content.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON object in LLM answer")
    data = json.loads(content[a:b + 1])
    out = {}
    for e in data.get("auszuege", []):
        if e.get("nr") is None:
            continue
        out[int(e["nr"])] = [str(x) for x in e.get("personen", []) if x]
    return out


# ---------------------------------------------------------------------------
# redactor
# ---------------------------------------------------------------------------

# ONLY these UPDATE statements are ever executed by this script. They touch
# exclusively the *_pii mirror columns — the original columns ``teaser`` and
# ``text`` are never written (hard user rule).
SQL_UPD_FILE = 'UPDATE "File" SET teaser_pii = %s WHERE sid = %s'
SQL_UPD_CHUNK = ('UPDATE "File_chunks" SET text_pii = %s '
                 "WHERE file_sid = %s AND chunk_index = %s")


class LlmDecider:
    """Deduped window review against the summarizer LLM (recall booster)."""

    def __init__(self, red, args):
        self.red = red
        self.args = args
        self.decisions = {}                     # hex(digest) -> [names]|None
        # Row-scoped runs (--sid) force fresh LLM evaluation: no cache read,
        # no cache write — the update workflow must not resurrect stale
        # review decisions, and a running full pass keeps its cache file.
        self.cache_path = Path(args.decisions_cache) if \
            (args.decisions_cache and args.sid is None) else None
        if args.sid is not None and args.llm:
            print("[pii-person] row-scoped run: decisions cache disabled "
                  "(forced fresh LLM evaluation)", flush=True)
        self._load_cache()
        self.url = args.llm_url or private.SUMMARY_URL
        self.model = args.llm_model or private.SUMMARY_MDL
        self.key = args.llm_key or private.SUMMARY_KEY
        self.pool = ThreadPoolExecutor(max_workers=args.llm_workers)

    CACHE_VERSION = 1

    def _load_cache(self):
        """Persisted decisions: reruns (also --no-llm) keep the same
        resolutions — without this, unresolved-clean sentences would be
        erased on every rerun."""
        if not self.cache_path or not self.cache_path.exists():
            return
        try:
            data = json.loads(self.cache_path.read_text())
            if data.get("v") == self.CACHE_VERSION:
                self.decisions.update(data.get("decisions", {}))
                print(f"[llm] decisions cache loaded: "
                      f"{len(self.decisions)} entries", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[llm] cache load failed: {exc}", flush=True)

    def save_cache(self):
        if not self.cache_path:
            return
        try:
            self.cache_path.write_text(json.dumps(
                {"v": self.CACHE_VERSION, "decisions": self.decisions},
                ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            print(f"[llm] cache save failed: {exc}", flush=True)

    @staticmethod
    def digest(norm_window: str) -> str:
        return hashlib.sha1(norm_window.encode()).hexdigest()

    def handle(self, jobs, red):
        """jobs: [(digest, norm_window)] new windows only; blocks until done."""
        if not self.args.llm:
            return          # no-llm run: cached decisions only, no network
        if not jobs:
            return
        batches = [jobs[i:i + self.args.llm_batch]
                   for i in range(0, len(jobs), self.args.llm_batch)]
        futs = []
        for b in batches:
            futs.append(self.pool.submit(
                llm_extract_batch, self.url, self.key, self.model,
                [(i + 1, w) for i, (_, w) in enumerate(b)]))
        n_fail = 0
        for fut, batch in zip(futs, batches):
            try:
                parsed, err = fut.result()
            except Exception as exc:  # noqa: BLE001
                parsed, err = {}, str(exc)
            if err:
                n_fail += 1
                red.stats["llm_fail"] += 1
                if n_fail <= 3:
                    print(f"[llm] batch failed: {err}", flush=True)
            for k, (dig, _w) in enumerate(batch, start=1):
                self.decisions[dig] = self._validated(parsed.get(k, []))
            self.save_cache()
        if n_fail:
            print(f"[llm] {n_fail} batch(es) failed", flush=True)

    def _validated(self, names):
        """Same guards as the spaCy path: street suffix, location stems,
        stopwords, shape — an LLM answer can never weaken the guards."""
        ok = []
        for nm in names:
            nm = nm.strip()
            if not nm or len(nm) < 3 or _X_RUN.fullmatch(nm):
                continue
            g = self.red.guards
            if shape_pieces(nm, 0, len(nm), g):
                continue
            if is_street_compound(nm, 0, len(nm)):
                continue
            ok.append(nm)
        return ok

    def lookup(self, dig):
        return self.decisions.get(dig) or []


class Redactor:
    def __init__(self, args, guard_stems):
        self.args = args
        self.nlp = spacy.load(args.model, disable=["parser", "lemmatizer",
                                                   "attribute_ruler"])
        self.nlp.add_pipe("sentencizer")
        self.guards = GuardStems(guard_stems)
        self.sent_spans = {}        # digest -> sentence span of review window
        self.stats = {"rows": 0, "changed": 0, "mask": 0, "multi": 0,
                      "ctx": 0, "weak": 0, "ctxloc": 0, "restored": 0,
                      "noop_x": 0, "llm_windows": 0, "llm_names": 0,
                      "llm_fail": 0, "skip_len": 0, "dropped": 0,
                      "blanked": 0, "rows_err": 0, "upd_err": 0}
        self.rejects = {}
        self._t0 = time.monotonic()
        self._last_print = [self._t0]

    # -- entity classification ------------------------------------------------
    def classify(self, text, ent):
        """verdict/reason/span for a PER entity (raw coordinates). Leading or
        trailing role/junk tokens are stripped (salvage), so 'Gegensprecher
        Herr Weber' masks 'Weber' and 'Frank Mentrup Anwesende' masks
        'Frank Mentrup' instead of being rejected wholesale."""
        toks = list(ent)
        n = 0
        for t in toks[:4]:
            lowt = t.text.lower().strip(". ")
            if (lowt in _TITLES or _ROLE_TOK_RE.search(t.text)):
                n += 1
            else:
                break
        e_adj = ent.end_char
        for _ in range(6):                           # salvage rounds
            if n >= len(toks):
                return ("reject", "only-titles",
                        (ent.start_char, ent.end_char))
            s = toks[n].idx
            if s >= e_adj:
                return ("reject", "only-titles", (s, e_adj))
            if _X_RUN.fullmatch(text[s:e_adj]):
                return ("noop", "xrun", (s, e_adj))
            reason = shape_pieces(text, s, e_adj, self.guards)
            if reason:
                if reason in ("digits-or-short", "junk", "nonlatin"):
                    nxt = self._trim_bad_token(reason, toks, n, e_adj)
                    if nxt is not None:
                        n, e_adj = nxt
                        continue
                nxt = self._salvage(reason, toks, n)
                if nxt is not None:
                    n = nxt
                    continue
                if (reason == "junk" and ent.label_ == "PER"
                        and not is_street_compound(text, s, e_adj)
                        and (e_adj - s) <= 60):
                    alpha_cnt = sum(1 for t in toks[n:]
                                    if s <= t.idx < e_adj
                                    and _Latin_re.search(t.text))
                    if alpha_cnt >= 2:
                        # PER-labelled but glued by table pipes/underscores
                        # ('Rose Marie | Beck'): mask with structure kept —
                        # _mask_fill preserves | _ = < > and whitespace
                        return ("mask", "salvage-glue", (s, e_adj))
                return ("reject", reason, (s, e_adj))
            if is_street_compound(text, s, e_adj):
                # shrink salvage: spaCy can glue the person name to a
                # following institution word across a line break (e.g.
                # 'Dominika Szope\nStadtbibliothek') — the trailing word
                # dooms the whole span, the name inside must still be
                # masked. Never shrink into a true street-suffix chain.
                e_try = e_adj
                for _ in range(4):
                    last_i = self._last_alpha_index(toks, n, e_try)
                    if last_i is None or last_i <= n:
                        break
                    e_try = toks[last_i].idx
                    drop_low = toks[last_i].text.lower().rstrip(".")
                    if drop_low in _SUFFIX_SET:
                        break                    # genuine street/POI tail
                    if not is_street_compound(text, s, e_try):
                        last_in = self._last_alpha_index(toks, n, e_try)
                        e_out = toks[last_in].idx + len(toks[last_in].text)
                        if not is_street_compound(text, s, e_out):
                            alpha = [t for t in toks[n:]
                                     if s <= t.idx < e_out
                                     and _Latin_re.search(t.text)]
                            if len(alpha) >= 2:
                                return ("mask", "salvage-street",
                                        (s, e_out))
                    break
                return ("reject", "suffix-street", (s, e_adj))
            pos_bad = self._first_pos_bad(toks, n, e_adj)
            if pos_bad is not None:
                ti, tbad = pos_bad
                role = (tbad.text.lower() in _STOP_WORDS_FULL
                        or _ROLE_TOK_RE.search(tbad.text) is not None
                        or tbad.text.lower().strip(". ") in _TITLES)
                if ti == n and (role or tbad.pos_ == "PUNCT"):
                    n += 1                           # leading role/junk
                    continue
                if ti == self._last_alpha_index(toks, n, e_adj) and role:
                    e_adj = toks[ti].idx             # trailing role word
                    continue
                return ("reject", "pos:" + tbad.text + "/" + tbad.pos_,
                        (s, e_adj))
            alpha = [t for t in toks[n:]
                     if s <= t.idx < e_adj
                     and _Latin_re.search(t.text)
                     and not _X_RUN.fullmatch(t.text)]
            if len(alpha) >= 2:
                return ("mask", "multi", (s, e_adj))
            if person_context_before(text, s):
                return ("mask", "context", (s, e_adj))
            return ("mask", "weak-single", (s, e_adj))
        return ("reject", "salvage-exhausted", (ent.start_char, ent.end_char))

    @staticmethod
    def _last_alpha_index(toks, n, e_adj):
        last = None
        for i in range(n, len(toks)):
            if toks[i].idx >= e_adj:
                break
            if _Latin_re.search(toks[i].text):
                last = i
        return last

    @staticmethod
    def _trim_bad_token(reason, toks, n, e_adj):
        """Strip leading/trailing tokens carrying the offending feature
        (digit / junk / non-latin char). Returns (n, e_adj) or None."""
        def bad(t):
            txt = t.text
            if reason == "digits-or-short":
                return any(c.isdigit() for c in txt)
            if reason == "junk":
                return any(c in _JUNK_CHARS for c in txt)
            return any(c not in "-'\u2011. " and not c.isspace()
                       and not c.isalpha() and not c.isdigit() for c in txt)
        # leading edge
        if n < len(toks) and bad(toks[n]):
            return (n + 1, e_adj)
        # trailing edge
        last = Redactor._last_alpha_index(toks, n, e_adj)
        if last is not None and bad(toks[last]):
            return (n, toks[last].idx)
        return None

    @staticmethod
    def _first_pos_bad(toks, n, e_adj):
        """(index, token) of the first POS-violating token in [n, e_adj)."""
        for i in range(n, len(toks)):
            t = toks[i]
            if t.idx >= e_adj:
                break
            if not _Latin_re.search(t.text) or _X_RUN.fullmatch(t.text) \
                    or t.text.lower() in _PARTICLES \
                    or t.text.lower().strip(". ") in _TITLES:
                continue
            if t.ent_type_ == "PER":
                # change 2026-12-01: a NER-PER verdict outranks POS noise
                # (md tags rare surnames as NOUN/ADV — e.g. 'Frau Szope')
                continue
            parts = [p for p in re.split(r"[-\u2011.]+", t.text) if p]
            ok = (t.pos_ in ("PROPN", "X")
                  and all(_Latin_re.search(p) for p in parts))
            if not ok:
                return (i, t)
        return None

    @staticmethod
    def _salvage(reason, toks, n):
        """If the shaped reject's culprit token is the first alpha token of
        the still-available span, return the next start index, else None."""
        kind, _, tok_txt = reason.partition(":")
        if kind not in ("stopword", "location", "title", "case") or not tok_txt:
            return None
        low = tok_txt.lower()
        for i in range(n, len(toks)):
            t = toks[i]
            if not _Latin_re.search(t.text):
                continue               # skip punct; culprit must be alpha
            pieces = [p.lower() for p in re.split(r"[-\u2011.]+", t.text)
                      if p]
            if low in pieces or any(p.endswith(low) for p in pieces):
                return i + 1           # drop all up to and incl. culprit
            return None                # culprit is NOT leading -> reject
        return None

    # -- previous masks from diff ------------------------------------------------
    def old_mask_spans(self, raw, pii):
        """Diff raw vs mirror -> (kept X-mask spans, previously erased
        blank spans). Street-shaped and acronym regions are RESTORED
        (neither kept as mask nor erased)."""
        if pii is None or len(pii) != len(raw):
            return [], []
        spans, start = [], None
        for i, (a, b) in enumerate(zip(raw, pii)):
            if a != b:
                if start is None:
                    start = i
            elif start is not None:
                spans.append((start, i))
                start = None
        if start is not None:
            spans.append((start, len(raw)))
        keep, erases, n_restored = [], [], 0
        for s, e in spans:
            rsn = shape_pieces(raw, s, e, self.guards)
            if is_street_compound(raw, s, e) or (rsn and rsn.startswith("acronym")):
                n_restored += 1
                continue
            if not pii[s:e].strip():
                erases.append((s, e))       # was blank-filled / erased
                continue
            keep.append((s, e))
        self.stats["restored"] += n_restored
        return keep, erases

    # -- sentence splitting (markdown-aware) ---------------------------------
    @staticmethod
    def _iter_sents(doc):
        """Sentence token ranges splitting at . ! ? ; : … and newline runs —
        robust for markdown headings/lists that lack ending punctuation.
        Yields (start_tok, end_tok) half-open ranges."""
        start = 0
        for tok in doc:
            nl = tok.is_space and "\n" in tok.text
            if (tok.is_punct and tok.text in (".", "!", "?", ";", ":", "…")) \
                    or nl:
                yield start, tok.i + 1
                start = tok.i + 1
        if start < len(doc):
            yield start, len(doc)

    def _sent_chars(self, doc, a, b):
        s_tok, e_tok = doc[a], doc[b - 1]
        return s_tok.idx, e_tok.idx + len(e_tok.text)

    # -- per-chunk processing ----------------------------------------------
    def process_chunk(self, chunk, llm):
        """chunk: [(rowkey, raw, pii)] -> list of per-row results:
        new masks, review windows, anchor approvals and per-sentence
        candidate records (for the low-confidence erasure policy)."""
        texts = [neutralize(raw) for _, raw, _ in chunk]
        try:
            docs = list(self.nlp.pipe(texts, n_process=self.args.workers,
                                      batch_size=max(10, len(chunk) // 8)))
        except Exception as exc:  # noqa: BLE001  garbled rows: per-doc retry
            print(f"[pii-person] pipe fallback ({exc})", flush=True)
            docs = []
            for txt in texts:
                try:
                    docs.append(self.nlp(txt))
                except Exception:  # noqa: BLE001
                    docs.append(None)
        results, jobs = [], []
        for i, (rowkey, raw, pii) in enumerate(chunk):
            if docs[i] is None:
                self.stats["rows_err"] = self.stats.get("rows_err", 0) + 1
                results.append(self._fallback_row(rowkey, raw, pii,
                                                  "doc-failed"))
                continue
            doc = docs[i]
            try:
                res = self._analyze_row(doc, raw, pii, rowkey, llm)
            except Exception as exc:  # noqa: BLE001
                self.stats["rows_err"] = self.stats.get("rows_err", 0) + 1
                res = self._fallback_row(rowkey, raw, pii, repr(exc)[:80])
            results.append(res)
            jobs.extend((d, w) for d, w, _ in res["windows"])
        if llm is not None:
            fresh = list(dict.fromkeys(
                (d, w) for d, w in jobs if llm.decisions.get(d) is None))
            self.stats["llm_windows"] += len(fresh)
            for d in fresh:
                llm.decisions.setdefault(d[0], None)  # reserve
            llm.handle(fresh, self)
        return results

    def _analyze_row(self, doc, raw, pii, rowkey, llm):
        """Per-row analysis: PER masks, candidate scan, windows, anchors and
        per-sentence candidate records for the erasure policy."""
        new_spans, windows, details = [], [], []
        anchors, sents = [], []
        for a, b in self._iter_sents(doc):
            s0, e0 = self._sent_chars(doc, a, b)
            sent_win, sent_dig = None, None
            sents_ents = [e for e in doc.ents
                          if a <= e.start < b and e.label_ == "PER"]
            per_masked = {t.i for ent in sents_ents for t in ent}
            for ent in sents_ents:
                verdict, reason, span = self.classify(raw, ent)
                if verdict == "reject":
                    self.rejects[reason.split(":")[0]] = \
                        self.rejects.get(reason.split(":")[0], 0) + 1
                    details.append(("reject", reason, span))
                    continue
                if verdict == "noop":
                    self.stats["noop_x"] += 1
                    details.append(("noop", reason, span))
                    continue
                self.stats["mask"] += 1
                if reason == "multi":
                    self.stats["multi"] += 1
                elif reason == "context":
                    self.stats["ctx"] += 1
                else:
                    self.stats["weak"] += 1
                details.append((verdict, reason, span))
                new_spans.append(span)
            # name-shaped single tokens the NER left unlabeled or labeled
            # otherwise (LOC/ORG/...): review windows for the LLM, direct
            # masking when person-context exists and no LLM is configured
            cands = []
            for t in doc[a:b]:
                if t.i in per_masked or t.pos_ != "PROPN":
                    continue
                labeled = t.ent_type_ != ""
                if labeled and t.ent_type_ not in ("LOC", "GPE"):
                    # ORG/MISC/FAC labels are deterministic thing/org
                    # decisions; reviewing them all would flood the LLM
                    continue
                if labeled and t.ent_iob == "B" and t.i + 1 < len(doc) \
                        and doc[t.i + 1].ent_iob == "I":
                    continue                        # multi-token entity
                s, e = t.idx, t.idx + len(t.text)
                if len(t.text) < 3 or not t.text[0].isupper() \
                        or _X_RUN.fullmatch(t.text):
                    continue
                if shape_pieces(raw, s, e, self.guards) \
                        or is_street_compound(raw, s, e):
                    continue
                # LOC/GPE after a lowercase word (e.g. "in Bretten") reads
                # as a place; only person-ish neighbourhood gets reviewed
                if labeled and not person_context_before(raw, s):
                    prev = doc[t.i - 1] if t.i > 0 else None
                    if prev is None or prev.is_space or (
                            prev.text[:1].islower()
                            and prev.i + len(prev.text) <= s):
                        continue
                if sent_dig is None:
                    sent_win, sent_dig, sent_region = \
                        self._window_digest(raw, s0, e0, s)
                has_ctx = person_context_before(raw, s)
                if has_ctx:
                    # context-anchored: mask regardless of LLM verdict
                    # (mask over miss is the standing policy)
                    new_spans.append((s, e))
                    self.stats["ctxloc"] += 1
                    details.append(("mask", "ctx-anchor", (s, e)))
                cands.append((s, e, labeled, sent_dig))
            if cands:
                sents.append(((s0, e0), cands))
                if sent_dig is not None and llm is not None:
                    windows.append((sent_dig, sent_win, sent_region))
        cap = self.args.discovery_cap
        if cap > 0 and len(windows) > cap:
            windows = windows[:cap]
            self.stats["windows_capped"] = \
                self.stats.get("windows_capped", 0) + 1
        keep, erases = self.old_mask_spans(raw, pii)
        return {"rowkey": rowkey, "raw": raw, "pii": pii,
                "old": keep, "old_erases": erases,
                "new": merge_spans(new_spans), "windows": windows,
                "anchors": anchors, "sents": sents, "detail": details}

    def _window_digest(self, raw, s0, e0, center):
        """Sentence-centered review window, clipped to ~800 chars around the
        first candidate. Returns (window_text, digest, region)."""
        a, b = max(0, s0 - 30), min(len(raw), e0 + 30)
        if b - a > 800:
            a = max(0, center - 350)
            b = min(len(raw), a + 800)
            a = max(0, b - 800)
        win = raw[a:b].replace("\n", " ")
        dig = LlmDecider.digest(re.sub(r"\s+", " ", win).strip())
        return win, dig, (a, b)

    def _fallback_row(self, rowkey, raw, pii, reason):
        """Best-effort repair for garbled rows: keep previous masks
        (raw<->pii diff) and re-erased blanks; skip NER entirely."""
        keep, erases = self.old_mask_spans(raw, pii)
        return {"rowkey": rowkey, "raw": raw, "pii": pii,
                "old": keep, "old_erases": erases, "new": [],
                "windows": [], "anchors": [], "sents": [],
                "detail": [("error", reason, (0, 0))]}

    def final_spans(self, res, llm):
        """old spans + new masks + LLM-approved names (window-local)."""
        spans = list(res["old"]) + list(res["new"])
        n_llm_names = 0
        if llm is not None:
            for dig, win, region in res["windows"]:
                names = llm.lookup(dig)
                if not names:
                    continue
                base = res["raw"][region[0]:region[1]]
                for nm in names:
                    for m in re.finditer(re.escape(nm), base):
                        s = region[0] + m.start()
                        spans.append((s, s + len(nm)))
                        n_llm_names += 1
            for s, e, dig, atext in res.get("anchors", []):
                names = llm.lookup(dig)
                if any(len(nm) >= 3 and (nm == atext or nm in atext
                                         or atext in nm)
                       for nm in names):
                    spans.append((s, e))
                    n_llm_names += 1
        self.stats["llm_names"] += n_llm_names
        merged = merge_spans(spans)
        return [(s, e) for s, e in merged
                if not _X_RUN.fullmatch(res["raw"][s:e])]

    def _low_conf_sents(self, res, spans, llm):
        """Sentences whose confidence is too low: a name-shaped candidate
        neither masked nor successfully resolved (LLM decision missing or,
        without LLM, unlabeled). Whole sentence -> teaser: dropped,
        chunk: blank-filled."""
        bad = []
        for (sent_span, cands) in res["sents"]:
            for (cs, ce, labeled, dig) in cands:
                if any(ms <= cs and ce <= me for ms, me in spans):
                    continue                            # resolved: masked
                if llm is None:
                    if labeled:
                        continue        # spaCy's own LOC/ORG verdict = decision
                elif dig and llm.decisions.get(dig) is not None:
                    continue            # LLM reviewed the window: decision ok
                bad.append(sent_span)
                break
        return merge_spans(bad)

    @staticmethod
    def _subtract(spans, cutouts):
        """spans minus cutouts (both merged): [(s, e), ...]."""
        out = []
        for s, e in spans:
            cur = s
            for cs, ce in cutouts:
                if ce <= cur:
                    continue
                if cs >= e:
                    break
                if cs > cur:
                    out.append((cur, min(cs, e)))
                cur = max(cur, ce)
                if cur >= e:
                    break
            if cur < e:
                out.append((cur, e))
        return out

    @staticmethod
    def _mask_fill(raw, s, e):
        """Masked-span replacement preserving line structure: every
        whitespace char keeps its place; the literal OCR artifact
        ``\\n`` (backslash + n, 2 chars) becomes a real newline plus a
        filler space; all other chars become ``X``. Length is exact."""
        out = []
        i = s
        while i < e:
            c = raw[i]
            if c == "\\" and i + 1 < e and raw[i + 1] == "n":
                out.append("\n")
                out.append(" ")
                i += 2
                continue
            out.append(c if (c in " \n\t\r" or c in "|_=<>") else "X")
            i += 1
        return "".join(out)

    def assemble_row(self, res, llm):
        """Final mirror text for one row: masks, then low-confidence
        erasure (File: sentence dropped; File_chunks: blank-filled so the
        cell length stays identical). Returns (new_text, erases)."""
        raw = res["raw"]
        masks = self.final_spans(res, llm)
        erases = merge_spans(self._low_conf_sents(res, masks, llm)
                             + res.get("old_erases", []))
        masks = self._subtract(masks, erases)     # erasure wins
        is_file = self.args.table == "File"
        out, pos = [], 0
        i = j = 0
        while i < len(masks) or j < len(erases):
            if j >= len(erases) or (i < len(masks)
                                    and masks[i][0] < erases[j][0]):
                s, e = masks[i]
                i += 1
                kind = "m"
            else:
                s, e = erases[j]
                j += 1
                kind = "e"
            if e <= pos:
                continue
            s = max(s, pos)
            if s >= e:
                continue
            out.append(raw[pos:s])
            if kind == "e":
                out.append("" if is_file else " " * (e - s))
            else:
                out.append(self._mask_fill(raw, s, e))
            pos = e
        out.append(raw[pos:])
        return "".join(out), erases

    # -- driver ---------------------------------------------------------------
    def _load_sids_file(self):
        """Batch sid list for --sids-file (None when the flag is unset);
        empty file → empty list (run short-circuits with a note)."""
        path = self.args.sids_file
        if not path:
            return None
        sids = []
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                sids.append(int(line))
            except ValueError:
                raise SystemExit(f"--sids-file: not an integer: {line!r}")
        return sorted(set(sids))

    def _write_stats(self):
        """Run statistics JSON (change: pii-person-erasure-mirrors task
        4.2) — consumed by the update pipeline's pii_masks phase; masks
        counted as the mask/ctx/weak/llm/salvage verdicts applied."""
        if not self.args.stats_json:
            return
        st = dict(self.stats)
        st["masks"] = (st.get("mask", 0) + st.get("ctx", 0)
                       + st.get("weak", 0) + st.get("ctxloc", 0))
        payload = {"table": self.args.table, "stats": st}
        with open(self.args.stats_json, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)

    def run(self):
        args = self.args
        conn = self._connect()
        cur = conn.cursor()
        # cache loads even with --no-llm (idempotent dry-run reruns);
        # handle() must not touch the network when LLM is off
        llm = LlmDecider(self, args)
        csvf = open(args.csv, "w", newline="")
        wr = csv.writer(csvf)
        wr.writerow(("table",) + (("sid",) if args.table == "File"
                                  else ("file_sid", "chunk_index")))
        detail = dw = None
        if args.detail_csv:
            detail = open(args.detail_csv, "w", newline="")
            dw = csv.writer(detail)
            dw.writerow(("table", "row", "verdict", "reason", "span", "window"))
        last_key = (-1,) if args.table == "File" else (-1, -1)
        sid = getattr(args, "sid", None)
        sids = self._load_sids_file()
        if sids is not None and not sids:
            print(f"[pii-person] --sids-file empty: nothing to process "
                  f"({args.table})", flush=True)
            self._write_stats()
            self._summary()
            return
        if sids is not None:
            # batch row scoping (change: pii-person-erasure-mirrors task
            # 4.1): the update pipeline's per-run file set; the decisions
            # cache stays SHARED (bypass stays bound to the --sid review
            # mode)
            if args.table == "File":
                fetch = ('SELECT sid, teaser, teaser_pii FROM "File" '
                         "WHERE teaser IS NOT NULL AND teaser <> '' "
                         "AND sid = ANY(%s) AND sid > %s ORDER BY sid "
                         "LIMIT %s")
            else:
                fetch = ('SELECT file_sid, chunk_index, text, text_pii '
                         'FROM "File_chunks" '
                         "WHERE text IS NOT NULL AND text <> '' "
                         "AND file_sid = ANY(%s) "
                         "AND (file_sid, chunk_index) > (%s, %s) "
                         "ORDER BY file_sid, chunk_index LIMIT %s")
        elif args.table == "File":
            fetch = ('SELECT sid, teaser, teaser_pii FROM "File" '
                     "WHERE teaser IS NOT NULL AND teaser <> '' "
                     "AND sid > %s ORDER BY sid LIMIT %s")
            if sid is not None:
                fetch = fetch.replace(
                    "AND sid > %s", "AND sid = %s AND sid > %s")
            upd_sql, upd_fields = SQL_UPD_FILE, 2
        else:
            fetch = ('SELECT file_sid, chunk_index, text, text_pii '
                     'FROM "File_chunks" '
                     "WHERE text IS NOT NULL AND text <> '' "
                     "AND (file_sid, chunk_index) > (%s, %s) "
                     "ORDER BY file_sid, chunk_index LIMIT %s")
            if sid is not None:
                fetch = fetch.replace(
                    "AND (file_sid, chunk_index) > (%s, %s)",
                    "AND file_sid = %s "
                    "AND (file_sid, chunk_index) > (%s, %s)")
            upd_sql, upd_fields = SQL_UPD_CHUNK, 3
        sid_params = (sid,) if sid is not None else ()
        if sids is not None:
            upd_sql, upd_fields = (SQL_UPD_FILE, 2) if args.table == "File" \
                else (SQL_UPD_CHUNK, 3)
            sid_params = sids
        processed = 0
        remaining = args.limit if args.limit else 0
        try:
            while True:
                if sids is not None:
                    cur.execute(fetch, (sids, *last_key,
                                        min(BATCH_ROWS, remaining)
                                        if args.limit else BATCH_ROWS))
                else:
                    cur.execute(fetch, (*sid_params, *last_key,
                                        min(BATCH_ROWS, remaining)
                                        if args.limit else BATCH_ROWS))
                rows = cur.fetchall()
                if not rows:
                    break
                chunk = []
                for r in rows:
                    if args.table == "File":
                        chunk.append(((r[0],), r[1], r[2]))
                    else:
                        chunk.append(((r[0], r[1]), r[2], r[3]))
                remaining = max(0, remaining - len(chunk))
                results = self.process_chunk(chunk, llm)
                updates, csv_rows, detail_rows = [], [], []
                for (rowkey, raw, pii), res in zip(chunk, results):
                    last_key = rowkey
                    if pii is not None and len(pii) != len(raw):
                        self.stats["skip_len"] += 1
                        continue
                    try:
                        new_pii, erases = self.assemble_row(res, llm)
                    except Exception as exc:  # noqa: BLE001
                        self.stats["rows_err"] += 1
                        new_pii, erases = self._emergency_pii(raw, pii, exc)
                    if args.table == "File":
                        if len(new_pii) > len(raw):
                            self.stats["skip_len"] += 1
                            continue          # never grow a teaser
                    else:
                        if len(new_pii) != len(raw):
                            self.stats["skip_len"] += 1
                            continue          # chunk length must hold
                    if new_pii == (pii or ""):
                        continue
                    self.stats["changed"] += 1
                    self.stats["dropped"] += len(erases) \
                        if args.table == "File" else 0
                    self.stats["blanked"] += len(erases) \
                        if args.table != "File" else 0
                    if args.table == "File":
                        csv_rows.append(("File", rowkey[0]))
                        updates.append((new_pii, rowkey[0]))
                    else:
                        csv_rows.append(("File_chunks", rowkey[0], rowkey[1]))
                        updates.append((new_pii, rowkey[0], rowkey[1]))
                    if detail:
                        for verdict, reason, span in res.get("detail", []):
                            detail_rows.append((args.table,
                                                ":".join(map(str, rowkey)),
                                                verdict, reason,
                                                raw[span[0]:span[1]], ""))
                        for s, e in erases:
                            detail_rows.append((args.table,
                                                ":".join(map(str, rowkey)),
                                                "erase",
                                                "teaser-drop" if args.table
                                                == "File" else "chunk-blank",
                                                raw[s:e].replace("\n", " ")[:120],
                                                ""))
                if detail:
                    dw.writerows(detail_rows)
                if args.apply and updates:
                    self._apply_updates(cur, conn, upd_sql, updates)
                wr.writerows(csv_rows)
                csvf.flush()
                self.stats["rows"] += len(chunk)
                processed += len(chunk)
                self._progress()
                if args.limit and processed >= args.limit:
                    break
        finally:
            csvf.close()
            if detail:
                detail.close()
            cur.close()
            conn.close()
            if sid is not None and processed == 0:
                print(f"[pii-person] no maskable rows for sid={sid} "
                      f"({args.table})", flush=True)
        self._write_stats()
        self._summary()

    def _connect(self):
        return psycopg2.connect(host=private.DB_HOST, user=private.DB_USER,
                                password=private.DB_PWD,
                                dbname=private.DB_NAME)

    def _emergency_pii(self, raw, pii, exc):
        """Never crash on a garbled row: fall back to the diff-based
        remask (previous masks preserved, blanks re-erased)."""
        print(f"[pii-person] row fallback ({exc})", flush=True)
        try:
            out = list(raw)
            keep, erases = self.old_mask_spans(raw, pii)
            for s, e in keep:
                out[s:e] = list(self._mask_fill(raw, s, e))
            for s, e in erases:
                out[s:e] = " " * (e - s) if self.args.table != "File" \
                    else out[s:e]
            return "".join(out), []
        except Exception:  # noqa: BLE001
            return (pii or ""), []

    def _apply_updates(self, cur, conn, upd_sql, updates):
        """Batched UPDATE; on any error retry row-by-row so one bad row
        cannot roll back the batch."""
        try:
            cur.executemany(upd_sql, updates)
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            print(f"[pii-person] batch update retry ({exc})", flush=True)
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            for upd in updates:
                try:
                    cur.execute(upd_sql, upd)
                    conn.commit()
                except Exception as exc2:  # noqa: BLE001
                    self.stats["upd_err"] += 1
                    print(f"[pii-person] update failed {upd[1:]} "
                          f"({exc2})", flush=True)
                    try:
                        conn.rollback()
                    except Exception:  # noqa: BLE001
                        pass

    def _progress(self):
        now = time.monotonic()
        if now - self._last_print[0] < PROGRESS_EVERY_S:
            return
        self._last_print[0] = now
        s = self.stats
        rate = s["rows"] / (now - self._t0) if now > self._t0 else 0
        total = {"File": 53600, "File_chunks": 96010}[self.args.table]
        eta = (total - s["rows"]) / rate if rate else 0
        print(f"[pii-person] {self.args.table} {s['rows']}/{total} "
              f"({rate:.0f} rows/s eta {int(eta // 60):02d}:{int(eta % 60):02d}) "
              f"changed={s['changed']} masks={s['mask']}(m{s['multi']}"
              f"/c{s['ctx']}/w{s['weak']}) restored={s['restored']}", flush=True)

    def _summary(self):
        s = self.stats
        mode = "updated" if self.args.apply \
            else "WOULD be modified (dry run)"
        print(f"\n[pii-person] {self.args.table}: {s['rows']} rows scanned, "
              f"{s['changed']} rows {mode}")
        print(f"  PER masks: {s['mask']} (multi {s['multi']}, context "
              f"{s['ctx']}, weak-single {s['weak']}, ctx-anchor {s['ctxloc']})")
        print(f"  X-runs skipped (already masked): {s['noop_x']}  "
              f"old street damage restored spans: {s['restored']}  "
              f"skipped length-mismatch rows: {s['skip_len']}")
        print(f"  low-confidence sentences "
              f"{'dropped' if self.args.table == 'File' else 'blanked'}: "
              f"{s['dropped'] if self.args.table == 'File' else s['blanked']}")
        if s["rows_err"] or s["upd_err"]:
            print(f"  ERROR FALLBACKS: rows {s['rows_err']}, updates "
                  f"{s['upd_err']} (best-effort, previous masks kept)")
        if self.args.llm:
            print(f"  LLM: {s['llm_windows']} windows reviewed, "
                  f"{s['llm_names']} extra names, {s['llm_fail']} failed calls")
        top = sorted(self.rejects.items(), key=lambda x: -x[1])[:12]
        print("  rejected (kept):", ", ".join(f"{k}={v}" for k, v in top))


class GuardStems:
    def __init__(self, stems):
        self.loc_stems = stems


def load_location_stems(conn):
    cur = conn.cursor()
    cur.execute('SELECT name FROM "District"')
    stems = {r[0] for r in cur.fetchall()}
    cur.execute("SELECT locality, sublocality FROM \"Location\" "
                "WHERE locality IS NOT NULL OR sublocality IS NOT NULL")
    for loc, sub in cur.fetchall():
        for s in (loc, sub):
            if s:
                for part in re.split(r"[/,]\s*", s):
                    p = part.strip()
                    if 3 < len(p) < 30 and not re.search(r"\d", p):
                        stems.add(p)
    cur.close()
    stems |= {"Karlsruhe", "Baden", "Baden-Württemberg", "Durlach",
              "Stupferich", "Grötzingen", "Neureut", "Hohenwettersbach",
              "Wolfartsweier", "Knielingen", "Mühlburg", "Rüppurr",
              "Waldstadt", "Grünwinkel", "Bulach", "Hagsfeld", "Rintheim",
              "Palmbach", "Oberreut", "Grünwettersbach", "Staffort"}
    return sorted({s.strip().lower() for s in stems if len(s.strip()) >= 4},
                  key=len, reverse=True)


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Sentence-level person-name masking on the *_pii mirror "
                    "columns (originals teaser/text are never written)")
    tgt = p.add_mutually_exclusive_group(required=True)
    tgt.add_argument("--file", action="store_true",
                     help="process File.teaser_pii (key: sid)")
    tgt.add_argument("--chunk", action="store_true",
                     help="process File_chunks.text_pii (key: file_sid+chunk_index)")
    p.add_argument("--csv", required=True,
                   help="output CSV path (one line per modified row)")
    p.add_argument("--apply", action="store_true",
                   help="write the masks to the database (default: dry run)")
    p.add_argument("--no-llm", dest="llm", action="store_false",
                   help="skip the LLM recall booster (spaCy guards only)")
    p.add_argument("--llm-url", default=None, help="LLM endpoint override")
    p.add_argument("--llm-model", default=None, help="LLM model override")
    p.add_argument("--llm-key", default=None, help="LLM API key override")
    p.add_argument("--llm-workers", type=int, default=4)
    p.add_argument("--llm-batch", type=int, default=16,
                   help="sentences per LLM call")
    p.add_argument("--discovery-cap", type=int, default=12,
                   help="max LLM discovery windows per row (0=unlimited)")
    p.add_argument("--model", default="de_core_news_md")
    p.add_argument("--workers", type=int, default=1,
                   help="spaCy worker processes (>1 re-spawns a pool per "
                        "chunk, only worth it for very large runs)")
    p.add_argument("--limit", type=int, default=None,
                   help="stop after N rows (testing)")
    p.add_argument("--sid", type=int, default=None,
                   help="row-scoped run: only this File sid (File: that "
                        "teaser row; File_chunks: all chunks of that file)")
    p.add_argument("--sids-file", default=None,
                   help="batch row scoping: plain-text file of File sids, "
                        "one per line (File: those teaser rows; "
                        "File_chunks: all chunks of those files). Unlike "
                        "--sid this SHARES the decisions cache between "
                        "runs (update-pipeline mode).")
    p.add_argument("--stats-json", default=None,
                   help="write run statistics (rows/changed/masks/errors) "
                        "as JSON to this path — consumed by the update "
                        "pipeline's pii_masks phase")
    p.add_argument("--detail-csv", default=None,
                   help="optional per-candidate review CSV")
    p.add_argument("--decisions-cache",
                   default=str(REPO_ROOT / "tmp" / "pii_redact" /
                               "llm_decisions.json"),
                   help="persistent LLM decisions (rerun idempotence)")
    args = p.parse_args(argv)
    args.table = "File" if args.file else "File_chunks"
    return args


def main():
    args = parse_args()
    conn = _open_conn()
    try:
        stems = load_location_stems(conn)
    finally:
        conn.close()
    Redactor(args, stems).run()


def _open_conn():
    return psycopg2.connect(host=private.DB_HOST, user=private.DB_USER,
                            password=private.DB_PWD, dbname=private.DB_NAME)


if __name__ == "__main__":
    main()
