# CI run

- workflow: ci
- run: https://github.com/laisy25/clawhunt-2712-podcast-signed-audio/actions/runs/47599852992
- event: push to `main`, conclusion: success
- head commit: `182ad3c8b7c5` (Pin test-only S3 credentials so CI verifies the same signature key)
- started: 2026-12-06T02:45:38Z
- job: PostgreSQL 16 service container -> `alembic upgrade head` -> `python -m pytest`
  (131 tests, including the migration tests and the moto S3 loopback tests)

A local equivalent (`python -m pytest`) is recorded in `evidence/tests.txt`.
