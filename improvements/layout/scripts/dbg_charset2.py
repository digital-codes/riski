#!/usr/bin/env python3
"""Decisive: exact stored spelling of Beschluss* via ascii() escapes."""
import os
import subprocess
import sys

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

U, SZ = chr(0xFC), chr(0xDF)
env = dict(os.environ)
env["PGPASSWORD"] = private.DB_PWD  # never printed
env["PGCLIENTENCODING"] = "UTF8"
cmd = ["psql", "-h", private.DB_HOST or "localhost", "-U", private.DB_USER,
       "-d", private.DB_NAME, "-At", "-v", "ON_ERROR_STOP=1"]


def run(q):
    r = subprocess.run(cmd, input=q, capture_output=True, text=True, env=env,
                       check=False)
    return r.stdout.strip() or ("ERR: " + r.stderr.strip()[:300])


print("papertype values (ascii-escaped):")
print(run("SELECT ascii(papertype), papertype, count(*) FROM \"Paper\" "
          "WHERE papertype LIKE 'Besch%' GROUP BY 1,2 ORDER BY 3 DESC LIMIT 5"))
print("\nsample File.name hits (ascii-escaped):")
print(run("SELECT ascii(\"name\"), \"name\" FROM \"File\" "
          "WHERE \"name\" LIKE '%Beschluss%' LIMIT 4"))
print("\nnames spelled WITH umlaut (LIKE, no regex):")
print(run(f"SELECT count(*) FROM \"File\" WHERE \"name\" LIKE "
          f"'%Beschlu{U}ss%'"))
print("\nPaper papertype spelled WITH umlaut:")
print(run(f"SELECT count(*) FROM \"Paper\" WHERE papertype LIKE "
          f"'%Beschlu{U}ss%'"))
print("\nsanity: chr(FC) roundtrip:", run("SELECT chr(252), ascii(chr(252))"))
