#!/usr/bin/env python3
"""Charset ground truth: do ü/ß regex literals match File.name correctly?"""
import os
import subprocess
import sys

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

U = chr(0xFC)   # ü
SZ = chr(0xDF)  # ß

env = dict(os.environ)
env["PGPASSWORD"] = private.DB_PWD  # never printed
env["PGCLIENTENCODING"] = "UTF8"
cmd = ["psql", "-h", private.DB_HOST or "localhost", "-U", private.DB_USER,
       "-d", private.DB_NAME, "-At", "-v", "ON_ERROR_STOP=1"]

pats = {
    "ascii stem beschluss[se]?:   ": r"beschluss[se]?\y",
    f"ue stem beschl{U}ss[se]?:    ": f"beschlu{U}ss[se]?\\y",
    f"ascii compound beschlussvorlagen?: ": r"beschlussvorlagen?\y",
    f"ue compound beschl{U}ssvorlagen?:  ": f"beschlu{U}ssvorlagen?\\y",
    f"sz word beschl{SZ}:           ": f"beschlu{SZ}",
}
print("lower() behaviour:")
q = ("SELECT length(lower('Beschluss')) AS len_ascii_stem, "
     f"length(lower('Beschlu{SZ}')) AS len_sz_word, "
     f"lower('Beschlu{SZ}') AS lowered_sz, "
     f"lower('Beschl{U}ss') AS lowered_ue")
r = subprocess.run(cmd, input=q, capture_output=True, text=True, env=env,
                   check=False)
print("lower():", r.stdout.strip() or "(empty)", "| stderr:", r.stderr.strip()[:300])

for name, pat in pats.items():
    q = f"SELECT count(*) FROM \"File\" WHERE \"name\" ~* '{pat}'"
    r = subprocess.run(cmd, input=q, capture_output=True, text=True, env=env,
                       check=False)
    print(f"{name} -> {r.stdout.strip() or '(empty)'}")
    if r.stderr.strip():
        print("  stderr:", r.stderr.strip()[:300])
