# CI run

- workflow: ci
- run: https://github.com/laisy25/clawhunt-2712-podcast-signed-audio/actions/runs/47600171921
- event: push to `main`, conclusion: success
- head commit: `34a05108f750` -- Publish the rate-limit manifest, clarify Content-Type layers and add …
- started: 2026-12-06T02:49:31Z
- job `test` steps: Set up job, Initialize containers, Run actions/checkout@v4, Run actions/setup-python@v5, Install dependencies, Apply migrations, Run test suite, Upload test evidence, Post Run actions/setup-python@v5, Post Run actions/checkout@v4, Stop containers, Complete job
- test step conclusion: success

The job uses a PostgreSQL 16 service container, applies `python -m alembic upgrade head`,
then runs `python -m pytest` (132 tests, including the disposable-database migration tests
and the moto S3 loopback tests).

Runs for the two preceding commits are also green:
- `47599852992` -- credential pinning (131 tests)
- `47600013989` -- evidence commit

A local equivalent (`python -m pytest`, same 132 tests) is recorded in `evidence/tests.txt`.
