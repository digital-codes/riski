#!/usr/bin/env python3
"""Debug: count the Entscheidung-chain hop by hop; sample names at the end."""
import os
import subprocess
import sys

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

env = dict(os.environ)
env["PGPASSWORD"] = private.DB_PWD  # never printed
env["PGCLIENTENCODING"] = "UTF8"
cmd = ["psql", "-h", private.DB_HOST or "localhost", "-U", private.DB_USER,
       "-d", private.DB_NAME, "-At", "-v", "ON_ERROR_STOP=1"]


def run(label, q):
    r = subprocess.run(cmd, input=q, capture_output=True, text=True, env=env,
                       check=False)
    out = r.stdout.strip() or "(empty)"
    if r.stderr.strip():
        out += "  ERR: " + r.stderr.strip()[:250]
    print(f"{label}: {out}")


run("aux links raw", 'SELECT count(*) FROM "AgendaItem__auxiliaryFile__File"')
run("h1 aux->AgendaItem(src)", 'SELECT count(*) FROM "AgendaItem__auxiliaryFile__File" lf '
    'JOIN "AgendaItem" ai ON ai."sid" = lf."srcSid"')
run("h2 ai->Consultation(src=ai)", 'SELECT count(*) FROM "AgendaItem__auxiliaryFile__File" lf '
    'JOIN "AgendaItem" ai ON ai."sid" = lf."srcSid" '
    'JOIN "AgendaItem__consultation__Consultation" lc ON lc."srcSid" = ai."sid"')
run("h2b ai<-Consultation(src=c)", 'SELECT count(*) FROM "AgendaItem__auxiliaryFile__File" lf '
    'JOIN "AgendaItem" ai ON ai."sid" = lf."srcSid" '
    'JOIN "AgendaItem__consultation__Consultation" lc ON lc."tgtSid" = ai."sid"')
run("h3 +role=Entscheidung", 'SELECT count(*) FROM "AgendaItem__auxiliaryFile__File" lf '
    'JOIN "AgendaItem" ai ON ai."sid" = lf."srcSid" '
    'JOIN "AgendaItem__consultation__Consultation" lc ON lc."srcSid" = ai."sid" '
    'JOIN "Consultation" c ON c."sid" = lc."tgtSid" '
    "WHERE c.\"role\" = 'Entscheidung'")
run("h4 +ai.result", 'SELECT count(*) FROM "AgendaItem__auxiliaryFile__File" lf '
    'JOIN "AgendaItem" ai ON ai."sid" = lf."srcSid" '
    'JOIN "AgendaItem__consultation__Consultation" lc ON lc."srcSid" = ai."sid" '
    'JOIN "Consultation" c ON c."sid" = lc."tgtSid" '
    "WHERE c.\"role\" = 'Entscheidung' AND ai.\"result\" IS NOT NULL")
run("sample names (h4 top6)", 'SELECT f."name" FROM "AgendaItem__auxiliaryFile__File" lf '
    'JOIN "AgendaItem" ai ON ai."sid" = lf."srcSid" '
    'JOIN "AgendaItem__consultation__Consultation" lc ON lc."srcSid" = ai."sid" '
    'JOIN "Consultation" c ON c."sid" = lc."tgtSid" '
    'JOIN "File" f ON f."sid" = lf."tgtSid" '
    "WHERE c.\"role\" = 'Entscheidung' AND ai.\"result\" IS NOT NULL LIMIT 6")
