#!/usr/bin/env python3
"""Derive a model-free layout feature vector per doc from the v3 grounding
transcriptions and evaluate a deterministic decision list against the
stored papertype. Outputs:
  v3/results/layout_features_rules.csv   (per-doc features + rule guess)
  stdout: agreement + per-rule stats
"""
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path("/home/agent/projects/riski/tmp/layout_eval")
V3 = BASE / "v3"
RES = V3 / "results"

RE_ANTRAG_TH = re.compile(r">ANTRAG<", re.I)
RE_BESCHL_TH = re.compile(r"BESCHLUSSVORLAGE", re.I)
RE_VORLAGE_NR = re.compile(r"vorlage\s*nr", re.I)
RE_MINUTES_TITLE = re.compile(r"\b(niederschrift|protokollauszug|protokoll)\b", re.I)
RE_SITZUNG = re.compile(r"\bsitzung", re.I)
RE_TOP = re.compile(r"\bTOP\s*\.?\s*\d*", re.I)
RE_DECISION = re.compile(r"beschluss\s*:|\(ö\)|\(n[öo]\)|abgestimm", re.I)
RE_GEZ = re.compile(r"\bgez\.?", re.I)
RE_STELL = re.compile(r"\bstellungnahme\b", re.I)
RE_ANTRAG_TEXT = re.compile(r"\bantrag", re.I)
RE_ANFRAGE = re.compile(r"\banfrage\b", re.I)


def collect_titles(text: str):
    """Titles = markdown '# ' headings + content on the ![title] lines.
    Space-collapsed match handles letter-spaced headings like
    'N i e d e r s c h r i f t'."""
    titles = re.findall(r"^#+\s*([^\n]{3,120})", text, re.M)
    titles += re.findall(r"!\[title\]\([^)]*\)\s*([^\n]{3,120})", text)
    titles = [t.strip().lstrip("#").strip(" *") for t in titles]
    return [t for t in titles if t]


def doc_features() -> None:
    docs = {}
    cls_map = {}
    for p in (V3 / "manifest.csv",):
        for r in csv.DictReader(open(p, encoding="utf-8")):
            cls_map[r["oparlKey"]] = r["class"]
    for line in open(RES / "ocr_transcriptions.jsonl", encoding="utf-8"):
        r = json.loads(line)
        d = docs.setdefault(r["oparlKey"], {
            "labels": Counter(), "text2": "", "pages": 0, "first_title": ""})
        if not d["first_title"]:
            m = re.search(r"^#+\s*([^\n]{3,120})", r["text"], re.M)
            if m:
                d["first_title"] = m.group(1)
        d["labels"].update(r["labels"])
        d["text2"] = (d["text2"] + "\n" + r["text"])[:100000]
        d["pages"] += 1

    rows = []
    for key, d in docs.items():
        t = d["text2"]
        L = d["labels"]
        titles = collect_titles(t)
        title_kw = " ".join(titles).lower()
        cond = re.sub(r"[ \-]+", "", title_kw)  # letter-spaced headings collapse
        f = {
            "oparlKey": key,
            "class": cls_map.get(key, "UNKNOWN"),
            "first_title": " | ".join(titles[:3]),
            "pages": d["pages"],
            "header_blocks": L.get("header", 0),
            "header_image": L.get("header_image", 0),
            "table_blocks": L.get("table", 0),
            "image_regions": L.get("image", 0) + L.get("header_image", 0)
            + L.get("footer_image", 0) + L.get("caption", 0) + L.get("chart", 0),
            "list_blocks": L.get("list", 0),
            "title_blocks": L.get("title", 0),
            "page_number_blocks": L.get("page_number", 0),
            "antrag_form_table": int(bool(RE_ANTRAG_TH.search(t))),
            "beschluss_table": int(bool(RE_BESCHL_TH.search(t))),
            "vorlage_nr": int(bool(RE_VORLAGE_NR.search(t))),
            "minutes_head": int('niederschrift' in re.sub(r'[ \-]+', '', title_kw)
                                or 'protokoll' in re.sub(r'[ \-]+', '', title_kw)
                                or (L.get('header', 0) >= 1
                                    and bool(RE_SITZUNG.search(title_kw)))),
            "top_markers": len(RE_TOP.findall(t)),
            "decision_anchor": int(bool(RE_DECISION.search(t))),
            "signature_gez": int(bool(RE_GEZ.search(t))),
            "stellungnahme_hint": int("stellungnahme" in title_kw),
            "antrag_word": int(bool(re.search(r"\bantrag", title_kw + " " + t[:4000], re.I))),
            "anfrage_word": int(bool(RE_ANFRAGE.search(title_kw))),
        }
        f["rule_guess"] = rule(f, title_kw, cond)
        rows.append(f)

    # agreement
    agree = Counter()
    tot = Counter()
    confusion = defaultdict(Counter)
    for r in rows:
        c = r["class"]
        tot[c] += 1
        if r["rule_guess"] == c:
            agree[c] += 1
        confusion[c][r["rule_guess"]] += 1
    out = RES / "layout_features_rules.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"docs: {len(rows)} -> {out.name}")
    print(f"{'class':32s} {'n':>3} {'rule-agr':>8}  guesses")
    for c in sorted(tot):
        print(f"{c:32s} {tot[c]:3d} {agree[c]/tot[c]:8.2f}  " +
              json.dumps(dict(confusion[c].most_common(3)), ensure_ascii=False))

    # semantic agreement: minutes-vs-proposal macro families
    fam = {"Antrag": "proposal", "Beschlussvorlage": "proposal",
           "Änderungs-/Ergänzungsantrag": "proposal", "Anfrage": "proposal",
           "Informationsvorlage": "info", "Niederschrift": "minutes",
           "Protokoll": "minutes", "Beschluss": "other", "BeschlussLink": "minutes"}
    fam_ok = sum(1 for r in rows
                 if fam.get(r["class"], r["class"]) == fam.get(r["rule_guess"], r["rule_guess"]))
    print(f"\nmicro agreement: {sum(agree.values())}/{len(rows)}"
          f" | macro-family agreement: {fam_ok}/{len(rows)}")


def rule(f: dict, title_kw: str = "", cond: str = "") -> str:
    # 1) form-family first: rendered form tables are unambiguous
    if f["antrag_form_table"] and not f["minutes_head"]:
        return "Antrag"
    if f["beschluss_table"] and not f["minutes_head"]:
        return "Beschlussvorlage"
    # 2) minutes family: Niederschrift title keyword, then Protokoll
    if "niederschrift" in cond or "protokollauszug" in cond:
        return "Niederschrift"
    if "protokoll" in cond:
        return "Protokoll"
    if f["minutes_head"]:
        return "Protokoll"
    # 3) proposal/info family
    if f["vorlage_nr"]:
        if "stellungnahme" in cond:
            return "Stellungnahme"
        if "anfrage" in cond:
            return "Anfrage"
        return "Antrag" if f["antrag_word"] else "Informationsvorlage"
    if "stellungnahme" in cond:
        return "Stellungnahme"
    if "anfrage" in cond:
        return "Anfrage"
    # 4) image/plan sheets and misc
    if f["image_regions"] >= 2:
        return "Anlage"
    if f["top_markers"] >= 2 and f["list_blocks"] >= 1:
        return "Protokoll"
    return "other"


if __name__ == "__main__":
    doc_features()
