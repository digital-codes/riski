#!/usr/bin/env python3
"""Debug 2: print the EXACT generated pool SQL for one class and run it."""
import os
import subprocess
import sys

sys.path.insert(0, "/home/agent/projects/riski")
sys.path.insert(0, "/home/agent/projects/riski/tmp/layout_eval")
from src import private  # noqa: E402

import pick  # noqa: E402  (reuse the built POOLS verbatim)

cls = sys.argv[1] if len(sys.argv) > 1 else "Antrag"
sql = pick.POOLS[cls].replace("%PT%", cls)
print("=== generated SQL (repr) ===")
print(repr(sql)[:1200])

env = dict(os.environ)
env["PGPASSWORD"] = private.DB_PWD  # never printed
env["PGCLIENTENCODING"] = "UTF8"
cmd = ["psql", "-h", private.DB_HOST or "localhost", "-U", private.DB_USER,
       "-d", private.DB_NAME, "-AtF", "\t"]
r = subprocess.run(cmd, input=sql, capture_output=True, text=True, env=env, check=False)
print("rc:", r.returncode)
print("stdout len:", len(r.stdout))
print(repr(r.stdout[:600]))
print("stderr:", repr(r.stderr[:600]))
