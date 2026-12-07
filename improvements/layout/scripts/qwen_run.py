#!/usr/bin/env python3
"""Full Qwen3-VL layout-feature run over all 362 layout-eval pages.
Resumable JSONL checkpoint (qwen_layout.jsonl), 4 threads, heartbeats.
Each record: {key, class, page, status, json, usage, seconds}."""
import base64
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

BASE = Path("/home/agent/projects/riski/tmp/layout_eval")
PAGES = BASE / "hf_pages"
OUT = BASE / "results_qwen_layout.jsonl"
URL = "https://api.deepinfra.com/v1/openai/chat/completions"
MDL = "Qwen/Qwen3-VL-30B-A3B-Instruct"

PROMPT = open(BASE / "qwen_prompt.txt", encoding="utf-8").read()


def key2cls():
    m = {}
    for base in (BASE, BASE / "r2"):
        for r in csv.DictReader(open(base / "manifest.csv", encoding="utf-8")):
            m.setdefault(r["oparlKey"], r["class"])
    return m


def done_keys():
    s = set()
    if OUT.is_file():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                if r.get("status") == "ok":
                    s.add(r["key"])
            except json.JSONDecodeError:
                pass
    return s


def run_one(tok, cls_map):
    p = PAGES / f"{tok}.png"
    png = p.read_bytes()
    img = base64.b64encode(png).decode()
    body = {
        "model": MDL,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}},
            {"type": "text", "text": PROMPT}]}],
        "max_tokens": 700, "temperature": 0.0,
    }
    t0 = time.time()
    for attempt in (1, 2, 3):
        try:
            r = requests.post(URL, headers={"Authorization": f"Bearer {private.EMB_KEY}",
                                            "Content-Type": "application/json"},
                              json=body, timeout=240)
            if r.status_code == 429:
                time.sleep(20 * attempt)
                continue
            r.raise_for_status()
            d = r.json()
            text = d.get("choices", [{}])[0].get("message", {}).get("content") or ""
            usage = d.get("usage", {}) or {}
            strict, j = True, None
            try:
                j = json.loads(text[text.find("{"): text.rfind("}") + 1])
            except ValueError:
                strict = False
            return {"key": tok, "class": cls_map.get(tok.rsplit("_p", 1)[0], "UNKNOWN"),
                    "page": int(tok.rsplit("_p", 1)[1]), "status": "ok",
                    "strict": strict, "json": j if strict else {"raw": text[:1500]},
                    "usage": {"prompt": usage.get("prompt_tokens", 0),
                              "completion": usage.get("completion_tokens", 0)},
                    "seconds": round(time.time() - t0, 1)}
        except Exception as e:  # noqa: BLE001
            if attempt == 3:
                return {"key": tok, "class": cls_map.get(tok.rsplit("_p", 1)[0], "UNKNOWN"),
                        "page": int(tok.rsplit("_p", 1)[1]), "status": f"fail:{type(e).__name__}",
                        "error": str(e)[:180]}
            time.sleep(10 * attempt)


def main() -> int:
    toks = sorted(p.stem for p in PAGES.glob("*.png"))
    cls_map = key2cls()
    have = done_keys()
    todo = [t for t in toks if t not in have]
    print(f"pages: {len(toks)} total, {len(have)} done, {len(todo)} to run", flush=True)
    t0 = time.time()
    ok = fail = 0
    out = open(OUT, "a", encoding="utf-8")
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(run_one, t, cls_map): t for t in todo}
        for i, f in enumerate(as_completed(futs), 1):
            r = f.result()
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
            out.flush()
            if r["status"] == "ok":
                ok += 1
            else:
                fail += 1
            if i % 20 == 0 or i == len(futs):
                el = (time.time() - t0) / 60
                print(f"[{i}/{len(futs)}] ok={ok} fail={fail} elapsed={el:.1f}min", flush=True)
    out.close()
    print(f"done: {'ok':>6} {ok}, fail {fail}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
