#!/usr/bin/env python3
"""Probe Qwen3-VL-30B-A3B-Instruct (deepinfra) on layout pages: ask for a
strict JSON layout-feature vector. Validates instruction-following for a
direct, LLM-mediated feature extraction (contrast: LightOnOCR ignores
instructions)."""
import base64
import json
import sys
from pathlib import Path

import requests

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

BASE = Path("/home/agent/projects/riski/tmp/layout_eval")
PAGES = BASE / "hf_pages"
URL = "https://api.deepinfra.com/v1/openai/chat/completions"
MDL = "Qwen/Qwen3-VL-30B-A3B-Instruct"

PROMPT = """You are analyzing the first page of a German municipal council document (Stadt Karlsruhe RIS).
Return ONLY a strict JSON object, no prose, with exactly these keys:
{
 "page_role": one of "form_sheet", "letterhead_minutes", "minutes_content", "informational", "plan_or_image", "table_sheet", "other",
 "antrag_form_box": boolean  (visible ANTRAG/BESCHLUSSVORLAGE table header with Vorlage Nr.),
 "beschluss_form_box": boolean,
 "minutes_head": boolean  (letterhead + Sitzung/attendance header),
 "table_count": integer (visible tables),
 "image_regions": integer (photos/maps/stamps/logos as image areas),
 "top_markers": integer (occurrences of 'TOP' + number),
 "decision_block": boolean (a line starting with 'Beschluss:' or Abstimmung result),
 "signature_lines": integer (Unterschrift/Gez. lines),
 "page_number": integer or null,
 "class_guess": one of "Antrag", "Beschlussvorlage", "Anfrage", "Informationsvorlage", "Prozess", "Niederschrift", "Protokoll", "Beschluss", "Anlage", "Stellungnahme", "other",
 "confidence": number 0-1,
 "evidence": [short strings]
}"""


def run(tokens):
    for tok in tokens:
        img_b64 = base64.b64encode((PAGES / f"{tok}.png").read_bytes()).decode()
        r = requests.post(URL, headers={"Authorization": f"Bearer {private.EMB_KEY}",
                                        "Content-Type": "application/json"},
                          json={
                              "model": MDL,
                              "messages": [{"role": "user", "content": [
                                  {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                                  {"type": "text", "text": PROMPT}]}],
                              "max_tokens": 700, "temperature": 0.0,
                          }, timeout=180)
        if not r.ok:
            print(f"{tok}: HTTP {r.status_code} {r.text[:200]}")
            continue
        d = r.json()["choices"][0]["message"]["content"]
        usage = r.json().get("usage", {})
        ok = True
        try:
            j = json.loads(d[d.find("{"):d.rfind("}") + 1])
        except ValueError as e:
            ok, j = False, d
        print(f"=== {tok} | usage={usage.get('prompt_tokens')}/{usage.get('completion_tokens')} | strict_json={ok}")
        print(json.dumps(j, ensure_ascii=False, indent=1)[:900])


if __name__ == "__main__":
    run(["6199_p1", "611890_p1", "624025_p1", "644510_p1", "659918_p1"])
