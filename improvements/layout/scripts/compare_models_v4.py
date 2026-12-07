#!/usr/bin/env python3
"""Final model comparison on the identical 209-doc set:
- Mistral stage-2 over v2-transcripts (existing classification.jsonl)
- Mistral stage-2 over v3-grounding (done, v3/results)
- Qwen3-VL direct JSON (results_qwen_layout.jsonl) -> per-Doc majority vote
- deterministic rule layer (layout_features_rules.csv)
Plus family-level agreement. Writes results_v4_model_comparison.md."""
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path("/home/agent/projects/riski/tmp/layout_eval")
V3R = BASE / "v3" / "results"

FAM = {
    "Antrag": "proposal", "Beschlussvorlage": "proposal",
    "Aenderungs-/Ergaenzungsantrag": "proposal",
    "Änderungs-/Ergänzungsantrag": "proposal",
    "Anfrage": "proposal", "Stellungnahme": "proposal",
    "Informationsvorlage": "info", "Niederschrift": "minutes",
    "Protokoll": "minutes", "BeschlussLink": "minutes",
    "Beschluss": "packet", "Anlage": "anlage", "other": "other",
}
# semantic normalization: protocol decision links layout as minutes (operator rule)


def norm(c: str) -> str:
    return FAM.get(c, c)


def load_csv_cls(csv_paths):
    for p in csv_paths:
        for r in csv.DictReader(open(p, encoding="utf-8")):
            yield r


def main() -> None:
    cls_map = {}
    for r in load_csv_cls([BASE / "manifest.csv", BASE / "r2" / "manifest.csv"]):
        cls_map.setdefault(r["oparlKey"], r["class"])

    # --- per-doc model outputs -----------------------------------------
    v2v3 = {}   # mistral on v3 grounding
    for line in open(V3R / "classification.jsonl", encoding="utf-8"):
        r = json.loads(line)
        v2v3[r["oparlKey"]] = r["guess"]

    qwen = defaultdict(list)
    for line in open(BASE / "results_qwen_layout.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if r.get("status") == "ok" and r.get("strict"):
            g = (r["json"] or {}).get("class_guess", "other")
            qwen[r["key"].rsplit("_p", 1)[0]].append(g.lower())

    rules = {}
    for r in csv.DictReader(open(V3R / "layout_features_rules.csv", encoding="utf-8")):
        rules[r["oparlKey"]] = (r["rule_guess"], r["class"])

    rows = []
    agree = defaultdict(lambda: Counter())
    fam_agree = defaultdict(lambda: Counter())
    for key, cls in cls_map.items():
        row = {"oparlKey": key, "class": cls}
        # mistral v2/v3: from existing classification jsonls (r1+r2 merged runs)
        # (v2 2-run merged table built by the earlier comparison; here:
        #  mistral = v3 run, qwen = direct, rule = deterministic)
        row["mistral_v3"] = v2v3.get(key, "")
        qs = [g for g in qwen.get(key, [])]
        row["qwen_pages"] = ",".join(qs)
        qpick = Counter(qs).most_common(1)[0][0] if qs else ""
        row["qwen"] = {"antrag": "Antrag", "beschlussvorlage": "Beschlussvorlage",
                       "anfrage": "Anfrage", "informationsvorlage": "Informationsvorlage",
                       "prozess": "other", "niederschrift": "Niederschrift",
                       "protokoll": "Protokoll", "beschluss": "Beschluss",
                       "anlage": "Anlage", "stellungnahme": "Stellungnahme",
                       "other": "other"}.get(qpick, qpick.capitalize() if qpick else "")
        row["rule"] = rules.get(key, ("", ""))[0]
        rows.append(row)
        for m in ("mistral_v3", "qwen", "rule"):
            if row[m]:
                agree[m][row[m] == cls] += 1
                fam_agree[m][norm(row[m]) == norm(cls)] += 1

    out = V3R / "results_v4_model_comparison.md"
    md = ["# Model comparison on identical 209 docs (round 4)", "",
          "| model | label-agreement | family-agreement |", "|---|---|---|"]
    for m in ("mistral_v3", "qwen", "rule"):
        a = agree[m]
        fa = fam_agree[m]
        n = a[True] + a[False]
        md.append(f"| {m} | {a[True]}/{n} ({a[True]/max(n,1):.2f}) |"
                  f" {fa[True]}/{n} ({fa[True]/max(n,1):.2f}) |")
    md += ["", "## Per-model per-class agreement", ""]
    for m in ("mistral_v3", "qwen", "rule"):
        per = defaultdict(lambda: [0, 0])
        for row in rows:
            if row[m]:
                per[row["class"]][1] += 1
                per[row["class"]][0] += int(row[m] == row["class"])
        md.append(f"### {m}")
        md.append("| class | agreement | n |")
        md.append("|---|---|---|")
        for c in sorted(per):
            m_ok, n = per[c]
            md.append(f"| {c} | {m_ok/n:.2f} | {n} |")
        md.append("")
    out.write_text("\n".join(md), encoding="utf-8")
    print(out)
    print("\n".join(md[:12]))
    return None


if __name__ == "__main__":
    main()
