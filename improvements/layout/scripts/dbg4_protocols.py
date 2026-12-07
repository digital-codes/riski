#!/usr/bin/env python3
"""Protocol coverage structure: meeting-linked vs per-TOP vs orphans,
COVID window (2020-2022) and Ortschaftsrat share."""
import os
import subprocess
import sys

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

env = dict(os.environ)
env["PGPASSWORD"] = private.DB_PWD  # never printed
env["PGCLIENTENCODING"] = "UTF8"
cmd = ["psql", "-h", private.DB_HOST or "localhost", "-U", private.DB_USER,
       "-d", private.DB_NAME, "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"]


def run(label, q):
    r = subprocess.run(cmd, input=q, capture_output=True, text=True, env=env,
                       check=False)
    out = r.stdout.strip() or "(empty)"
    if r.stderr.strip():
        out += "  ERR: " + r.stderr.strip()[:250]
    print(f"{label}\n  {out}")


W = "\"name\" ~* 'protokoll\\y' AND \"deleted\" IS NOT TRUE AND \"name\" !~* 'anlagen?[0-9]*\\y'"
MEET = ("(EXISTS (SELECT 1 FROM \"Meeting__verbatimProtocol__File\" l "
        "WHERE l.\"tgtSid\"=f.\"sid\") OR EXISTS (SELECT 1 FROM "
        "\"Meeting__resultsProtocol__File\" l WHERE l.\"tgtSid\"=f.\"sid\"))")
COVID = "CASE WHEN f.\"date\" >= '2020-01-01' AND f.\"date\" < '2023-01-01' THEN 'covid2020-2022' ELSE 'other' END"

run("total protocol-named", f"SELECT count(*) FROM \"File\" f WHERE {W}")
run("meeting-linked (whole-session capture)", f"SELECT count(*) FROM \"File\" f WHERE {W} AND {MEET}")
run("meeting-linked by era", f"SELECT {COVID}, count(*) FROM \"File\" f WHERE {W} AND {MEET} GROUP BY 1 ORDER BY 1")
run("not-meeting-linked", f"SELECT count(*) FROM \"File\" f WHERE {W} AND NOT {MEET}")
run("'Protokoll TOP n' single-top-named", f"SELECT count(*) FROM \"File\" f WHERE {W} AND \"name\" ~* 'protokoll[[:space:]]*top'")
run("Ortschaftsrat protocols", f"SELECT count(*) FROM \"File\" f WHERE {W} AND \"name\" ~* 'ortschaftsrat'")
run("Ortschaftsrat by era", f"SELECT {COVID}, count(*) FROM \"File\" f WHERE {W} AND \"name\" ~* 'ortschaftsrat' GROUP BY 1 ORDER BY 1")
run("Ortschaftsrat meeting-linked", f"SELECT count(*) FROM \"File\" f WHERE {W} AND \"name\" ~* 'ortschaftsrat' AND {MEET}")
run("all protocol-named by era", f"SELECT {COVID}, count(*) FROM \"File\" f WHERE {W} GROUP BY 1 ORDER BY 1")
run("name contains 'sitzung' (session-style)", f"SELECT count(*) FROM \"File\" f WHERE {W} AND \"name\" ~* 'sitzung'")
