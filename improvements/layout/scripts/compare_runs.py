#!/usr/bin/env python3
"""Compare layout-eval rounds: per-class agreement stability + suspects.

Usage: python3 compare_runs.py --r1 <r1 workdir> --r2 <r2 workdir>
Output: <r2 workdir>/results/compare_rounds.md
"""
import argparse
import json
from pathlib import Path

CLASSES = ["Antrag", "Beschlussvorlage", "Anfrage",
           "Änderungs-/Ergänzungsantrag", "Informationsvorlage",
           "Niederschrift", "Protokoll", "Beschluss", "BeschlussLink"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--r1", required=True)
    ap.add_argument("--r2", required=True)
    args = ap.parse_args()
    r1, r2 = Path(args.r1).expanduser(), Path(args.r2).expanduser()

    a1 = json.loads((r1 / "results" / "analysis.json").read_text(encoding="utf-8"))
    a2 = json.loads((r2 / "results" / "analysis.json").read_text(encoding="utf-8"))

    lines = ["# Layout-eval run comparison (round1 vs round2)\n",
             f"- round1 docs: {a1['n_docs']}  |  round2 docs: {a2['n_docs']}",
             "- round2 adds the link-based decision pool 'BeschlussLink' "
             "(Entscheidung consultations with decided results)\n"]
    lines.append("| class | r1 docs | r1 agreement | r2 docs | r2 agreement | r1->r2 delta |")
    lines.append("|---|---|---|---|---|---|")
    for cls in CLASSES:
        p1 = a1["per_class"].get(cls, {})
        p2 = a2["per_class"].get(cls, {})
        d1, d2 = p1.get("label_agreement"), p2.get("label_agreement")
        delta = ("n/a" if d1 is None or d2 is None
                 else f"{round(d2 - d1, 2):+.2f}")
        lines.append(f"| {cls} | {p1.get('docs', 0)} | {d1} | "
                     f"{p2.get('docs', 0)} | {d2} | {delta} |")
    lines.append(f"\nSuspects: r1={a1['n_suspects']} r2={a2['n_suspects']} "
                 "(disjoint samples by design)\n")

    n1 = sum(p.get("docs", 0) for p in a1["per_class"].values())
    n2 = sum(p.get("docs", 0) for p in a2["per_class"].values())
    lines.append(f"Combined sample: n={n1 + n2} documents.")

    out = r2 / "results" / "compare_rounds.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
