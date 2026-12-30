# Unified QA & UI/UX Report Contract

Every execution writes immutable artifacts under `qa-projects/<slug>/runs/<run-id>/`:
- `web-results.json`, `api-results.json`, `code-results.json`, `ai-results.json` -> combined into `qa-report.html` + `qa-report.pdf`
- `uiux-results.json` -> rendered into separate `uiux-report.html` + `uiux-report.pdf`
- `summary.md` -> executive Go/No-Go scoreboard + top blockers
- `screenshots/functional/`, `screenshots/uiux/`, `traces/`, `logs/`

## Strict Sorting & Verdict Rules
- **Sort Order**: `FAIL` -> `BLOCKED` -> other non-`PASS` -> `PASS`; within each group: `CRITICAL` -> `HIGH` -> `WARNING` -> `INFO`.
- **Verdict**:
  - `NO-GO`: Any `CRITICAL` failure
  - `CONDITIONAL`: Any non-critical `FAIL`, `BLOCKED`, or `INCONCLUSIVE` check
  - `GO`: Zero failures/blockers and at least 1 executed `PASS`
  - `NOT_RUN`: Zero checks executed
- **No Inflated Coverage**: `BLOCKED`, `NOT_RUN`, `INCONCLUSIVE`, and `SKIPPED` are never counted in `PASS`.
