# /// script
# requires-python = ">=3.11"
# dependencies = ["transformers>=5", "pillow", "torch"]
# ///
"""LightOnOCR-3 grounding-mode job for the layout eval.

Reads page PNGs from /pages (volume mount), runs grounding prompt per
page, prints one JSON line per page to stdout:
  {"key","page","grounding","labels":{n},"seconds","gen_tokens"}
Diagnostics go to stderr with prefix 'LOG'.
"""
import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

PAGES = Path("/pages")
LABEL_RE = re.compile(r"!\[([a-z_]+)\]\(")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keys", required=True,
                    help="comma list of page file tokens, e.g. 611890_p1")
    ap.add_argument("--max-new-tokens", type=int, default=2048)
    args = ap.parse_args()
    keys = [k for k in args.keys.split(",") if k.strip()]
    print(f"LOG pages available: {len(list(PAGES.glob('*.png')))}", file=sys.stderr)

    import torch
    from transformers import LightOnOcrForConditionalGeneration, LightOnOcrProcessor
    from PIL import Image

    model_id = "lightonai/LightOnOCR-3-1B"
    device = "cuda"
    t0 = time.time()
    model = LightOnOcrForConditionalGeneration.from_pretrained(
        model_id, dtype=torch.bfloat16).to(device)
    processor = LightOnOcrProcessor.from_pretrained(model_id)
    model.eval()
    print(f"LOG model loaded in {time.time() - t0:.0f}s",
          file=sys.stderr, flush=True)

    for token in keys:
        path = PAGES / f"{token}.png"
        if not path.is_file():
            print(json.dumps({"key": token, "status": "missing"}),
                  file=sys.stderr, flush=True)
            continue
        img = Image.open(path).convert("RGB")
        conversation = [{
            "role": "user",
            "content": [{"type": "image", "url": path.as_posix()},
                        {"type": "text", "text": "grounding"}],
        }]
        inputs = processor.apply_chat_template(
            conversation, add_generation_prompt=True, tokenize=True,
            return_dict=True, return_tensors="pt")
        inputs = {k: (v.to(device=device, dtype=torch.bfloat16)
                      if v.is_floating_point() else v.to(device))
                  for k, v in inputs.items()}
        t1 = time.time()
        with torch.inference_mode():
            out_ids = model.generate(**inputs, max_new_tokens=args.max_new_tokens)
        text = processor.decode(
            out_ids[0, inputs["input_ids"].shape[-1]:],
            skip_special_tokens=True)
        hist = dict(Counter(LABEL_RE.findall(text)))
        print(json.dumps({
            "key": token,
            "seconds": round(time.time() - t1, 2),
            "gen_tokens": int((out_ids.shape[1] - inputs["input_ids"].shape[-1])),
            "labels": hist,
            "grounding": text,
        }, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
