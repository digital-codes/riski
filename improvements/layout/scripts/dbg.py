#!/usr/bin/env python3
"""Debug psql plumbing for pick.py — prints rc/stdout/stderr, no secrets."""
import os
import subprocess
import sys

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

env = dict(os.environ)
env["PGPASSWORD"] = private.DB_PWD  # value never printed
env["PGCLIENTENCODING"] = "UTF8"
print("host:", private.DB_HOST, "| user:", private.DB_USER,
      "| dbname:", private.DB_NAME, "| pwd_len:", len(private.DB_PWD or ""))
cmd = [
    "psql", "-h", private.DB_HOST or "localhost", "-U", private.DB_USER,
    "-d", private.DB_NAME, "-AtF", "\t",
]
sql = 'SELECT papertype, count(*) FROM "Paper" GROUP BY 1 ORDER BY 2 DESC LIMIT 3;'
r = subprocess.run(cmd, input=sql, capture_output=True, text=True, env=env, check=False)
print("rc:", r.returncode)
print("stdout:", repr(r.stdout[:400]))
print("stderr:", repr(r.stderr[:400]))
