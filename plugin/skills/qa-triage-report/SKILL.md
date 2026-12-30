---
name: qa-triage-report
description: Minimal bug reproduction, actionable bug reporting, CI failure triage & deduplication, QA metrics, evidence-based release readiness (Go/No-Go), and concise human-readable quality reports. Use when triaging failures, filing defects, summarizing test runs, or making release sign-off decisions.
---

# QA Defect Triage, Bug Reporting & Release Readiness

Turn raw test outputs into crisp, honest, decision-ready engineering communications. Consult [references/report-contract.md](./references/report-contract.md).

## 1. Minimal Reproduction & Bug Filing
Before filing any defect:
1. **Verify Reproducibility**: Reproduce in isolation with minimal steps, exact URL/commit/environment, and deterministic payload.
2. **Capture Evidence**: Attach screenshot (`screenshots/`), Playwright trace (`traces/*.zip`), HTTP status/body, or JUnit log line.
3. **Standard Defect Template**:
   - **Title**: `[Severity][Domain] Concise symptom on target`
   - **Severity**: `CRITICAL` (data loss, auth bypass, 5xx blocker, empty render) | `HIGH` (core flow broken, WCAG AA contrast/label fail, security flag missing) | `WARNING` (minor layout overflow, degraded perf, edge polish) | `INFO`
   - **Steps to Reproduce**: Numbered minimal steps
   - **Expected vs. Actual**: Concrete observable delta
   - **Evidence & Scope**: Exact file paths, affected viewports/roles, regression test ID

## 2. CI Failure Triage & Root-Cause Cluster Deduplication (`triage-digest.json`)
`qa-agent run` and `qa-agent digest --run-dir <run_dir>` automatically generate `<run_dir>/triage-digest.json`, collapsing 300+ repetitive route/viewport findings into compact Root-Cause Clusters (`CLUST-*`):
- Normalize dynamic IDs, asset chunk hashes, timestamps, and memory addresses to fingerprint identical root causes.
- Separate **product defects** vs **domain-precondition mismatches** (check `discovery/domain-intelligence.md`) vs **test bugs (selector/auth-guard drift)** vs **environment/infra outages**.
- Always read `triage-digest.json` instead of loading multi-hundred-KB raw `*-results.json` files into LLM context.

## 3. Two-Subagent Verification & Rating Gate (Cluster-Level)
Before finalizing any report containing defects:
1. Run `qa-defect-verifier` subagent on `<run_dir>/triage-digest.json` + `discovery/domain-intelligence.md` (`<run_dir>/verification-audit.json` using `clusterId` -> `CONFIRMED` / `FALSE_POSITIVE` / `NEEDS_HUMAN_REVIEW`).
2. Run `qa-rating-auditor` subagent on `<run_dir>/triage-digest.json` + `<run_dir>/verification-audit.json` (`<run_dir>/rating-audit.json` using `clusterId` or `id`).
3. Apply both audits (automatically expanding `clusterId` across all member findings) and regenerate verified HTML/PDF/Markdown reports:
```powershell
qa-agent apply-audits --run-dir qa-projects/<slug>/runs/<run-id>
```

## 4. Generating & Communicating Quality Reports
Build or refresh dual HTML/PDF + Markdown reports from any run directory:
```powershell
qa-agent report --run-dir qa-projects/<slug>/runs/<run-id>
```

### Executive Communication Rules (Zero AI Slop)
- **Result & Blocker in First 2 Lines**: Start with `GO` / `CONDITIONAL` / `NO-GO` and the single highest-cost blocker.
- **Honest Denominators**: State `passed / executed`, plus explicit `BLOCKED`, `SKIPPED`, and `NOT_RUN` counts. Never hide untested scope.
- **Concrete Numbers**: Report exact counts, latencies (`ms`), pixel overflows (`px`), and contrast ratios (`2.1:1`) — avoid vague filler ("mostly works", "generally looks good").
- **Actionable Next Step**: End with the exact defect IDs to fix first and the 1-line `qa-agent run --project qa-projects/<slug>` re-verification command.
