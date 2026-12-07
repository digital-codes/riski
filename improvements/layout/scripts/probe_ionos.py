#!/usr/bin/env python3
"""Probe: IONOS AI Model Hub vision via LightOnOCR-2-1B on one rendered page.

Checks GET /models (does the hub list the model?), then one chat/completions
call with a local PNG as a base64 data URL. Prints status + response text.
NEVER prints credentials or auth headers.
"""
import base64
import json
import sys

import requests

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

KEY = private.IO_EMB_KEY  # same IONOS hub product key family as embeddings
BASE = private.IO_EMB_URL.rsplit("/embeddings", 1)[0]  # .../v1
assert BASE.endswith("/v1"), f"unexpected IONOS base: {BASE}"

HEADERS = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
TIMEOUT = 180

PROMPT = (
    "You are analysing the first page of a German municipal council (RIS) "
    "document. Describe its LAYOUT as a JSON object with exactly these keys:\n"
    '  "doc_heading": verbatim transcription of the top lines/heading of the page,\n'
    '  "page_furniture": list of visible furniture (letterhead, logo, stamp, '
    "handwriting, page numbers, QR/barcodes, form boxes, signature lines),\n"
    '  "tables": number of tables and their column headers if any,\n'
    '  "form_fields": list of labelled form fields (e.g. "Antragsnummer", "Verteiler"),\n'
    '  "signature_block": true if signature lines/dates for officials are present,\n'
    '  "visual_type": one of "form", "letter", "minutes", "list", "flyer", "other",\n'
    '  "document_type_guess": one of "Antrag", "Beschlussvorlage", "Anfrage", '
    '"Aenderungs-/Ergaenzungsantrag", "Informationsvorlage", "Niederschrift", '
    '"Protokoll", "Beschluss", "Anlage", "other",\n'
    '  "confidence": 0.0-1.0,\n'
    '  "rationale": one short German sentence (max 30 words) justifying the guess.\n'
    "Respond ONLY with the JSON object, no further prose."
)


def b64_data_url(path: str, mime: str = "image/png") -> str:
    with open(path, "rb") as fh:
        return f"data:{mime};base64," + base64.b64encode(fh.read()).decode()


def main() -> int:
    img = sys.argv[1]
    model = sys.argv[2] if len(sys.argv) > 2 else "lightonai/LightOnOCR-2-1B"

    r = requests.get(f"{BASE}/models", headers=HEADERS, timeout=TIMEOUT)
    print(f"GET /models -> {r.status_code}")
    model_ids = []
    if r.ok:
        model_ids = [m.get("id") for m in r.json().get("data", [])]
    print(f"hub lists {len(model_ids)} models;"
          f" lighton/ocr-family: {[m for m in model_ids if m and ('lighton' in m.lower() or 'ocr' in m.lower())]}")
    if model not in model_ids:
        print(f"WARNING: requested model '{model}' not in hub list")

    url = f"{BASE}/chat/completions"
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {"url": b64_data_url(img)}},
            ],
        }],
        "max_tokens": 4096,
        "temperature": 0.2,
    }
    r2 = requests.post(url, headers=HEADERS, json=payload, timeout=TIMEOUT)
    print(f"POST /chat/completions -> {r2.status_code}")
    if not r2.ok:
        print("error body:", r2.text[:500])
        return 1
    data = r2.json()
    text = data["choices"][0]["message"]["content"]
    print(f"usage: {data.get('usage')}")
    print("--- response text ---")
    print(text[:2500])
    return 0


if __name__ == "__main__":
    sys.exit(main())
