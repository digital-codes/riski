#!/usr/bin/env python3
"""Debug: what markdown headings do Niederschrift p1 pages carry?"""
import json
import re

n = 0
for line in open('tmp/layout_eval/v3/results/ocr_transcriptions.jsonl', encoding='utf-8'):
    r = json.loads(line)
    if r['class'] == 'Niederschrift' and r['page'] == 1:
        m = re.findall(r"^#+\s*([^\n]{3,120})", r['text'], re.M)
        print(r['oparlKey'], '| titles:', m[:3])
        n += 1
        if n >= 5:
            break
