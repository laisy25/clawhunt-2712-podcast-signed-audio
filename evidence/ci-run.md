# CI run

Workflow `ci` (`.github/workflows/ci.yml`) runs on every push to `main`: a `postgres:16`
service container, `alembic upgrade head`, then `python -m pytest` with
`PODCAST_TEST_ADMIN_DSN` set, so all 132 tests run (including the disposable-database
migration tests and the moto S3 loopback tests).

## Green run for the current code

- run: https://github.com/laisy25/clawhunt-2712-podcast-signed-audio/actions/runs/47600542129
- head commit: `ef510683ae232e9f99a23764f6cf57efb1e9a10a`
- event: push to `main`, conclusion: **success**, started 2026-12-06T02:54:06Z
- steps: Set up job, Initialize containers, Run actions/checkout@v4,
  Run actions/setup-python@v5, Install dependencies, Apply migrations,
  Run test suite, Upload test evidence, Post …, Stop containers, Complete job

## Earlier runs (same workflow, all green except the first push)

| run | head commit | note | conclusion |
| --- | --- | --- | --- |
| 47600171921 | `34a05108f750` | rate-limit manifest, Content-Type layers | success |
| 47600013989 | `c3b5b289ad04` | evidence commit | success |
| 47599852992 | `182ad3c8b7c5` | credential pinning (131 tests) | success |
| 47599501530 | `baff2610cc3c` | first push, before credential pinning | failure |

The run triggered by the evidence-refresh commit that carries this file is the next entry on
the same Actions page; the local equivalent of the suite (same 132 tests, PostgreSQL 16.2 on
Windows) is `evidence/tests.txt`.
