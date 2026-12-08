# Contract tests

These tests record what the legacy Node server does on the HTTP API and
check that a new server does the same. They use the Python 3 stdlib only.

## Files

- `scenarios.py` - the steps, in groups. Each group starts from a fresh,
  seeded server.
- `runner.py` - runs the steps on one adapter; `record` or `check`.
- `adapters/legacy.py` - starts the legacy server (`legacy/server/`) with a
  fresh DB, a known API key and two users (`ct_admin`, `ct_user`).
- `fixtures/legacy.json` - the recorded legacy answers.
- `changes.json` - legacy bugs that the new server fixes on purpose.
  Each entry has the reason, the legacy record and the new expectation.

## Run against the legacy server

The legacy server must have its npm packages installed. On Node 22,
`sqlite3` 4.x does not build; use `sqlite3@5.1.7` and
`connect-sqlite3@0.9.13` in a copy of `legacy/server/` for the test run.

```
python3 -m contract.runner record --legacy-dir /path/to/server-copy
python3 -m contract.runner check  --legacy-dir /path/to/server-copy
```

The adapter writes `config/config.json` and `test/messages.db` in that
directory. Use a copy, not your production install.

## Run against the new Django server

```
python3 -m contract.runner check --adapter django --server-dir server \
    --python /path/to/venv/bin/python
```

The Django adapter loads the same legacy seed with
`manage.py import_legacy` (so every run also tests contract C5), then
applies `changes.json` on top of the legacy fixtures.
