#!/usr/bin/env python3
"""Debug: how do ![title] placeholders + content actually render?"""
import json

n = 0
for line in open('tmp/layout_eval/v3/results/ocr_transcriptions.jsonl', encoding='utf-8'):
    r = json.loads(line)
    if r['class'] == 'Niederschrift' and r['page'] == 1:
        for i, ln in enumerate(r['text'].splitlines()):
            if '[title]' in ln:
                ctx = r['text'].splitlines()[i:i + 2]
                print(r['oparlKey'], '|', repr(ctx[0][:90]), '||', repr(ctx[1][:60]) if len(ctx) > 1 else '')
                n += 1
                if n >= 8:
                    raise SystemExit(0)
