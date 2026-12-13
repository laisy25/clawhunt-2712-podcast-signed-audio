# CI run

Workflow `ci` (`.github/workflows/ci.yml`) runs on every push to `main`: a `postgres:16`
service container, `alembic upgrade head`, then `python -m pytest` with
`PODCAST_TEST_ADMIN_DSN` set, so all 135 tests run (including the disposable-database
migration tests and the moto S3 loopback tests).

## Green runs for the current code

- run: https://github.com/laisy25/clawhunt-2712-podcast-signed-audio/actions/runs/49066613015
- head commit: `1bee2095034696488e1dcdf203fd60c17e814d4e` (empty object keys return 404, not 500; 135 tests)
- event: push to `main`, conclusion: **success**

- run: https://github.com/laisy25/clawhunt-2712-podcast-signed-audio/actions/runs/49064509008
- head commit: `dae2320a1df736b9f1c0f7e9b36ac5525a970c23` (CI evidence pointed at current runs)
- event: push to `main`, conclusion: **success**

- run: https://github.com/laisy25/clawhunt-2712-podcast-signed-audio/actions/runs/49064243444
- head commit: `ba41a9094a62d563b96ab90af4abd76d109890ed` (runnable repro path + evidence wording)
- event: push to `main`, conclusion: **success**

- run: https://github.com/laisy25/clawhunt-2712-podcast-signed-audio/actions/runs/49062495444
- head commit: `94d5f342843b475cc2cf8e5db8e2dad2402f7436` (full re-verification on PostgreSQL 16.2)
- event: push to `main`, conclusion: **success**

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

Convention: a run always targets the commit that triggered it, so the run for the commit that
carries this file is the next entry on the same Actions page.  The local equivalent of the
suite (same 135 tests, PostgreSQL 16.2 on Windows) is `evidence/tests.txt`.
