Verified against the live server (PostgreSQL 18.6, current timeout = 0 = off, only superuser is postgres):

Role-scoped (recommended — only XYZ, takes effect for its new connections):

1
sudo -u postgres psql -d postgres -c "ALTER ROLE XYZ SET idle_in_transaction_session_timeout = '15min';"
or database-scoped:

1
sudo -u postgres psql -d postgres -c "ALTER ROLE XYZ IN DATABASE riski_agentic SET idle_in_transaction_session_timeout = '15min';"
Cluster-wide alternative (hits every role, usually unwanted):

1
sudo -u postgres psql -d postgres -c "ALTER SYSTEM SET idle_in_transaction_session_timeout = '15min';"
Follow-up after setting: restart the agent's uvicorn so its pool reconnects with the new session default, then verify:

1
2
3
4
/home/agent/bin/python -c "import sys; sys.path.insert(0,'scripts'); import pii_person_mask as ppm
conn = ppm._open_conn(); cur = conn.cursor()
cur.execute(\"SELECT rolname, rolconfig FROM pg_roles WHERE rolname='XYZ'\"); print(cur.fetchone())
conn.close()"
Notes: sessions already in the pool keep their old timeout, hence the restart; the parameter caps the idle window so the app's legitimate short transactions are untouched. Per your sudo rule I haven't run it — say the word and I'll execute the role-scoped one via sudo -u postgres (justification: XYZ-role ALTER ROLE is superuser-only, the agent-owned uvicorn restart covers the reconnect, and no alternative path exists in src/private.py — its creds are app/read-only tiers, no superuser DSN).
