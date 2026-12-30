# Unified QA & Testing Suite (`qa-testing-suite` + `qa-agent` v3.0.0)

Interactive AI QA Architect plugin for Antigravity paired with a local-first Python CLI engine (`qa-agent`) for **Websites**, **Complex Enterprise Dashboards**, **Cross-Surface Sync (`Dashboard → User Web & Mobile App`)**, **Android `.apk` Apps**, **REST/GraphQL APIs & Authorization Boundaries**, **Multi-Viewport UI/UX & WCAG 2.2 AA**, **Visible Copy/Spelling**, and **Codebase Test Suites**.

---

## 1. Architecture Overview

The suite splits work cleanly between **AI reasoning/vision** and **deterministic Python execution**:

### A. 3 Antigravity AI Agents (`plugin/agents/`)
1. **`qa-testing-agent` (Master QA Architect)**: Analyzes your product (URL, Dashboard URL, Android `.apk`, and/or local repository), asks targeted authentication & approval questions via `ask_question`, builds a phased **Project QA Roadmap & Test Plan**, waits for your **Accept / Edit / Decline** decision, executes tests, and performs multimodal screenshot UX review.
2. **`qa-defect-verifier` (Independent Defect Verifier)**: Skeptically inspects every reported failure (opening screenshots with vision, checking spelling in context, comparing Dashboard vs. User-View evidence, and reviewing logs/traces) to mark each item `CONFIRMED`, `FALSE_POSITIVE`, or `NEEDS_HUMAN_REVIEW`.
3. **`qa-rating-auditor` (Severity & Verdict Validator)**: Validates every confirmed defect's severity (`CRITICAL` / `HIGH` / `WARNING` / `INFO`), checks denominator math (`BLOCKED`/`SKIPPED` never inflate `PASS`), and verifies the final `GO` / `CONDITIONAL` / `NO-GO` release verdict.

### B. 7 Consolidated Domain Skills (`plugin/skills/`)
- `qa-start` — Read-only discovery, 3-mode auth intake, phased QA roadmap synthesis, and Accept/Edit/Decline governance.
- `qa-web-uiux` — Playwright E2E, complex SPA dashboard widgets, cross-surface propagation, dynamic route expansion, UI/UX & copy/spelling.
- `qa-api-security` — REST & GraphQL contract checks, RBAC/BOLA authorization matrices, and passive OWASP header/cookie/CORS verification.
- `qa-code-regression` — Auto-detected local test execution (`pytest`, `vitest`, `jest`, `pest`, `phpunit`, `flutter`) and untested-module gap tracking.
- `qa-a11y-perf` — WCAG 2.2 AA + Shadow DOM + optional local `axe-core` audits, Core Web Vitals, and Chrome DevTools telemetry.
- `qa-cloud-mobile-ai` — Zero-code Android Emulator `.apk` exploration, TestMu AI cloud grid routing, and OWASP LLM01 prompt-injection checks.
- `qa-triage-report` — Defect reproduction, 2-subagent audit merging (`apply-audits`), and dual HTML/PDF + executive Markdown reporting.

---

## 2. Installation & Setup

```powershell
# 1. Install qa-agent CLI with Playwright, Pillow, pyspellchecker, and PyYAML
pip install -e .[full]

# 2. Install headless/headed Chromium for Playwright E2E, UI/UX & PDF rendering
playwright install chromium

# 3. Sync the qa-testing-suite plugin into Antigravity (~/.gemini/config/plugins/qa-testing-suite)
python scripts\install_and_migrate.py --install --skip-cli

# 4. Verify runtimes, Playwright, spellchecker, Android SDK (adb, emulator, aapt2, AVDs), and plugin status
qa-agent doctor
```

---

## 3. Recommended Usage: Interactive AI Workflow in Antigravity

You do **not** need to write test plans or long prompts manually. Mention **`@qa-testing-agent`** (or type **`/qa-start`**) and pass whichever surfaces you have:

### Example Prompts
- **Website Only (Zero Code Needed)**:
  > `@qa-testing-agent Analyze and test https://staging.example.com`
- **Admin Dashboard + Customer Website + Mobile App (Cross-Surface Sync)**:
  > `@qa-testing-agent Test our platform: customer site https://shop.staging.example.com, admin dashboard https://admin.staging.example.com, and Android app C:\builds\shop.apk`
- **Website + Local Source Repository**:
  > `@qa-testing-agent Build a full QA roadmap and test https://staging.example.com with repo D:\projects\my-saas`
- **Android Mobile App Only (`.apk` File)**:
  > `@qa-testing-agent Analyze and test C:\builds\app.apk on the Android emulator`

### What Happens Step by Step
1. **Stage 1 — Read-Only Discovery & Static Domain Intelligence**: Crawls public routes/SPA tabs, inspects APK manifests, and runs zero-token static codebase analysis (`--repo`, `--mobile-repo`) to extract entity relationships, **storefront/mobile visibility preconditions** (e.g. parent entities requiring active child items, `is_active`/`is_featured` flags, stock guards), API auth boundaries (`bearer_token` vs `web_session_cookie`), and cache/queue layers into `discovery/domain-intelligence.md` and `plans/project-understanding.md`.
2. **Stage 2 — 3-Choice Auth & Safety Interview (`ask_question`)**:
   - If a Dashboard or login wall is detected, asks whether you want to **(1) Sign in yourself in a live Chrome window**, **(2) Provide a Token/Cookie**, or **(3) Provide Test Login Credentials**.
   - Asks permission before submitting forms on staging or mutating dashboard records (`APPROVAL-DASHBOARD-SYNC`, `APPROVAL-WRITES`).
3. **Stage 3 — Visible Phased QA Roadmap & Mandatory Sign-Off**:
   - Displays the full, readable **Phased QA Roadmap & Planned Scenarios** directly in chat alongside an interactive Plan Artifact card (`Proceed` button) so you can inspect every planned test before approving:
     - Click **`Proceed`** (or reply **`Accept`**) → unlocks `qa-agent run`.
     - Reply with **Requested Edits** → adjusts scope/scenarios/domains/writes, records revision history, and re-confirms.
     - Reply **`Decline`** → marks `DECLINED` and stops cleanly without executing tests.
4. **Stage 4 — Live Visual Watch Mode Execution & Dynamic Expansion**:
   - Opens **visible Google Chrome** on your desktop with a **Live QA HUD overlay** (color-coded for `USER VIEW` vs `ADMIN DASHBOARD` vs `UI/UX VIEWPORT`), **green target spotlight highlights**, and `350ms` human-watchable pacing — plus **visible finger-tap & swipe circles** (`show_touches`) on the **Android Emulator** — so you can watch every single click, form fill, tab switch, and assertion live! *(Pass `--headless` anytime for silent background CI speed.)*
   - Any new web route or mobile screen uncovered mid-test is automatically added and audited for functional health, UI/UX, WCAG 2.2 AA, and spelling.
5. **Stage 5 — Two-Subagent Audit Gate**: `qa-defect-verifier` filters false positives and `qa-rating-auditor` calibrates severities and the `GO` / `CONDITIONAL` / `NO-GO` verdict.
6. **Stage 6 — Verified Reports**: Delivers clickable links to `qa-report.pdf`, `uiux-report.pdf`, `qa-report.html`, `uiux-report.html`, and `summary.md`.

---

## 4. Three-Mode Authentication (`qa-agent auth`)

Authenticate either `--surface user` (Customer Site/API) or `--surface dashboard` (Admin/Operator Dashboard) without leaking secrets into logs or reports:

### Mode 1 — Sign In Yourself in Live Browser *(Recommended for 2FA, SSO, Passkeys)*
```powershell
qa-agent auth --project qa-projects\my-app --surface dashboard --mode browser
```
Opens a visible Chromium window with a floating green **`[Save QA Session & Continue]`** button in the bottom-right corner. Log in normally, click the button, and `qa-agent` saves `auth-dashboard.json` (or `auth-state.json`) automatically — no terminal `ENTER` required.

### Mode 2 — Provide a Bearer Token, Cookie, or `localStorage` Key
```powershell
# Reference an environment variable (recommended) or pass a token/cookie/header
qa-agent auth --project qa-projects\my-app --surface dashboard --mode token --token-env QA_DASHBOARD_TOKEN
qa-agent auth --project qa-projects\my-app --surface user --mode token --cookie "session_id=..." --local-storage "jwt=${QA_USER_JWT}"
```

### Mode 3 — Automated Credentials Login
```powershell
qa-agent auth --project qa-projects\my-app --surface dashboard --mode credentials `
  --username "admin@staging.example.com" `
  --password "${QA_DASHBOARD_PASSWORD}"
```

*(All auth files — `auth-*.json` and `.auth-secrets.json` — are automatically added to `qa-projects/<slug>/.gitignore`, and tokens/passwords are masked in CLI output.)*

---

## 5. Complex Dashboards & Cross-Surface Sync (`qa-agent sync`)

Verify that changes made in an **Admin/Merchant Dashboard** propagate accurately to the **Customer Website** and/or **Android Mobile App**, then clean up automatically.

### CLI Walkthrough
```powershell
# 1. Initialize multi-surface project
qa-agent init --workspace . --name store `
  --url https://shop.staging.example.com `
  --dashboard-url https://admin.staging.example.com `
  --apk C:\builds\shop.apk --env staging

# 2. Authenticate Dashboard (and User surface if needed), then discover & plan
qa-agent auth --project qa-projects\store --surface dashboard --mode browser
qa-agent discover --project qa-projects\store
qa-agent plan --project qa-projects\store

# 3. Approve cross-surface writes + rollback and run
qa-agent plan-status --project qa-projects\store --enable-writes --approve --notes "Approved with rollback"
qa-agent sync --project qa-projects\store
```

### Cross-Surface Scenario Schema (`plans/cross-surface-scenarios.json`)
`dashboardSteps` and `verifyUserWeb` execute in **strictly isolated Playwright `BrowserContext`s** (admin cookies never leak into the customer view) while sharing dynamic `{{RUN_TOKEN}}` and `extract_text` variables:

```json
{
  "version": 3,
  "scenarios": [
    {
      "id": "XSURF-001",
      "title": "Publish product & enable promo banner in Dashboard -> verify on Web & Mobile -> rollback",
      "severity": "CRITICAL",
      "propagationTimeoutMs": 8000,
      "preUserWebSteps": [
        { "action": "goto", "url": "/store" },
        { "action": "assert_not_text", "contains": "FLASH SALE LIVE" }
      ],
      "dashboardSteps": [
        { "action": "goto", "url": "/admin", "waitForNetworkIdle": true },
        { "action": "assert_no_skeleton" },
        { "action": "click_tab", "value": "Catalog & Settings" },
        { "action": "toggle_switch", "target": { "by": "label", "value": "Promo Banner" }, "checked": true },
        { "action": "fill", "target": { "by": "label", "value": "Product Name" }, "value": "Pro Plan {{RUN_TOKEN}}" },
        { "action": "select_custom", "target": { "by": "label", "value": "Publish Status" }, "option": "Published" },
        { "action": "click", "target": { "by": "role", "role": "button", "value": "Save Product" } },
        { "action": "wait_for_toast", "contains": "Saved" },
        { "action": "assert_table_row", "contains": "Pro Plan {{RUN_TOKEN}}", "present": true }
      ],
      "verifyUserWeb": [
        { "action": "goto", "url": "/store" },
        { "action": "assert_text", "contains": "FLASH SALE LIVE" },
        { "action": "assert_text", "contains": "Pro Plan {{RUN_TOKEN}}" }
      ],
      "verifyUserMobile": [
        { "action": "pull_to_refresh" },
        { "action": "assert_text_present", "contains": "FLASH SALE LIVE" },
        { "action": "assert_text_present", "contains": "Pro Plan {{RUN_TOKEN}}" }
      ],
      "cleanupDashboardSteps": [
        { "action": "goto", "url": "/admin" },
        { "action": "click_tab", "value": "Catalog & Settings" },
        { "action": "click", "target": { "by": "role", "role": "button", "value": "Delete Pro Plan {{RUN_TOKEN}}" } },
        { "action": "toggle_switch", "target": { "by": "label", "value": "Promo Banner" }, "checked": false }
      ]
    }
  ]
}
```

**Supported Web/Dashboard Actions**: `goto`, `reload`, `fill`, `submit_form` (auto-scoped to active `[role="dialog"]`/`<main>`), `click`, `click_row_action` (table-row Edit/Delete with auto-confirm), `click_tab`, `select`, `select_custom` (Radix/MUI/AntD comboboxes), `toggle_switch`, `press`, `wait`, `wait_for_toast`, `assert_no_skeleton`, `assert_visible`, `assert_hidden`, `assert_text`, `assert_not_text`, `assert_table_row`, `assert_url`, `extract_text` (with regex `pattern`), `set_var`, `save_auth_state`, `visual_baseline`, `captcha_verify_presence`, `captcha_hitl_gate`, plus `verifyRoleWeb` isolated multi-role RBAC login blocks.

**Supported Mobile Verification Actions**: `pull_to_refresh`, `relaunch_app`, `scroll_down`, `tap_text`, `tap_id`, `fill_input`, `wait`, `assert_text_present`, `assert_text_absent`.

---

## 6. Complete CLI Command Reference

| Command | Purpose |
|---|---|
| `qa-agent doctor` | Check Python, Playwright, `pyspellchecker`, Android SDK (`adb`, `emulator`, `aapt2`, AVDs, devices), and plugin sync status. |
| `qa-agent init` | Create an isolated project workspace under `qa-projects/<slug>/` (`--url`, `--dashboard-url`, `--apk`, `--repo`, `--mobile-repo`, `--openapi`, `--env`, `--generate-scripts`). |
| `qa-agent auth` | Configure User or Dashboard authentication (`--surface user\|dashboard --mode status\|browser\|token\|credentials`). |
| `qa-agent discover` | Crawl User & Dashboard routes/SPA tabs, capture XHR APIs, run static domain intelligence on backend/mobile repos, and emit `openQuestions` + `approvalsNeeded`. |
| `qa-agent analyze` | Run zero-token static domain & business-rule analysis across `--repo` and `--mobile-repo`, writing `discovery/domain-intelligence.json` & `.md`. |
| `qa-agent plan` | Synthesize `project-understanding.md`, `qa-roadmap.md`, `test-plan.md`, `scenarios.json`, `cross-surface-scenarios.json`, and `api-scenarios.json`. |
| `qa-agent plan-status` | Inspect, edit, approve, or decline the test plan (`--approve`, `--decline`, `--record-edit`, `--exclude-pattern`, `--domains`, `--enable-writes`, `--disable-writes`, `--answer KEY=VALUE`). |
| `qa-agent run` | Run all approved domains in **Live Visual Watch Mode** by default (`--headless` for background CI, `--slow-mo 350` pacing; locked until `plan-status --approve` or `--auto-approve`). |
| `qa-agent sync` | Run complex Dashboard & Cross-Surface (`Dashboard -> User Web & Mobile App`) propagation + rollback suite. |
| `qa-agent web` | Run Playwright functional E2E scenarios, visual-diff baselines (with red drift highlight PNGs), and dynamic page expansion. |
| `qa-agent uiux` | Run Desktop/Tablet/Mobile layout, overlap, clipped-text, contrast, Shadow DOM WCAG 2.2 AA, optional local `axe.min.js`, and copy audit. |
| `qa-agent copy` | Audit visible web & mobile text for spelling typos, duplicate words, `Lorem ipsum`/`undefined`/`{{var}}` placeholders, and raw i18n keys. |
| `qa-agent apk` | Inspect `.apk`, auto-boot Android Emulator (`emulator-*` only unless `--allow-physical`), fill `EditText`s, scroll, explore screens, and scan `logcat`. |
| `qa-agent api` | Run REST & GraphQL contract checks, `${ENV_VAR}` RBAC/BOLA `authMatrix` checks, and passive OWASP header/cookie/reflected-CORS checks. |
| `qa-agent code` | Auto-detect and parse per-test results for `pytest`, `vitest`, `jest`, `pest`, `phpunit`, and `flutter` (`--changed-only`, `--target`, `--timeout`). |
| `qa-agent ai-guard` | Scan untrusted files/stdin for OWASP LLM01 indirect prompt-injection markers (`--selftest` validates all 10 detection rules). |
| `qa-agent brief` | Compress discovery snapshots, live Customer vs. Admin account cues, page-specific locators, and domain preconditions into `discovery/ai-architect-brief.md` (~1.5k tokens). |
| `qa-agent validate-plan` | Lint AI-authored scenarios in `<50ms` (`0` tokens) for Admin/Customer role mixups, composite precondition traps, repetitive loops, and action typos. |
| `qa-agent digest` | Cluster repetitive non-PASS raw findings into `triage-digest.json` + ultra-compact `ai-triage-brief.md` (~1.2k tokens) for low-token subagent verification. |
| `qa-agent apply-audits` | Deterministically merge `qa-defect-verifier` (`verification-audit.json`, including `clusterId` expansion) and `qa-rating-auditor` (`rating-audit.json`) and rebuild verified reports. |
| `qa-agent report` | Render `qa-report.html`/`.pdf`, `uiux-report.html`/`.pdf`, and executive `summary.md` from any run directory. |

---

## 7. Isolated Project Workspace Layout

```text
qa-projects/<slug>/
├── .gitignore                        # Protects auth-*.json and .auth-secrets.json
├── config.json                       # Unified schema v3 configuration & safety policies
├── discovery/
│   ├── discovery-index.json          # Routes, APIs, repo/APK metadata, openQuestions & approvalsNeeded
│   ├── discovery-summary.md          # Compact human & LLM discovery overview
│   ├── domain-intelligence.json      # Entities, visibility preconditions, API auth guards & cache signals
│   ├── domain-intelligence.md        # Human & LLM domain invariants & cross-surface test guidance
│   ├── ui-snapshots/                 # Per-route user DOM & text snapshots
│   ├── dashboard-snapshots/          # Per-route dashboard grids, SPA tabs, switches & comboboxes
│   └── mobile-screens/               # Discovered Android uiautomator screen records
├── plans/
│   ├── project-understanding.md      # Product domain, architecture map & risk profile
│   ├── qa-roadmap.md                 # Multi-phase P0/P1 QA roadmap
│   ├── test-plan.md                  # Human-reviewable test plan with approval banner
│   ├── plan-approval.json            # SHA-256 hash-locked PENDING_APPROVAL / EDITED / APPROVED / DECLINED state
│   ├── scenarios.json                # Web functional E2E scenarios
│   ├── cross-surface-scenarios.json  # Dashboard -> User Web / Mobile sync + rollback scenarios
│   └── api-scenarios.json            # REST, GraphQL & RBAC/BOLA authorization matrix scenarios
├── baselines/                        # Reference PNG baselines for visual drift comparison
├── scripts/                          # Zero-token reusable regression wrappers (run_all.py, run_web.py, run_uiux.py)
└── runs/run-YYYYMMDD-HHMMSS/
    ├── summary.md                    # Release verdict (GO / CONDITIONAL / NO-GO) & top blockers
    ├── triage-digest.json            # Deduplicated Root-Cause Clusters (CLUST-*) for low-token audit
    ├── qa-report.html / .pdf         # Main QA, Cross-Surface, API, Mobile & Codebase report
    ├── uiux-report.html / .pdf       # Multi-viewport UI/UX, Copy/Spelling & WCAG 2.2 AA report
    ├── validated-results.json        # Post-audit merged findings & filtered false positives
    ├── screenshots/                  # functional/, uiux/, mobile/, cross-surface/ + *-diff.png overlays
    ├── traces/                       # Playwright failure trace archives (*.zip)
    └── logs/                         # Test runner & Android logcat outputs
```

---

## 8. Running Self-Tests

```powershell
python -m pytest -q
```
Runs the local integration and regression test suite (ephemeral local `ThreadingHTTPServer` + headless Chromium, zero external network dependencies).

---

## 9. Legal & Ethical Use

This toolkit is intended strictly for **authorized quality assurance, development debugging, accessibility compliance, and release verification** on applications, staging environments, and builds owned by or explicitly authorized for the operator:
- **Zero CAPTCHA / Anti-Bot Bypass**: CAPTCHAs are passively detected or handled via staging test keys / headed human-in-the-loop pauses — never solved or bypassed programmatically.
- **Safe Defaults**: Non-local environments default to read-only checks and synthetic test data (`qa.synthetic+test@example.com`); physical Android devices and mutating flows require explicit user opt-in.
