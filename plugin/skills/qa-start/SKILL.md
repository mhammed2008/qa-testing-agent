---
name: qa-start
description: Entry-point QA Architect orchestrator skill — deep project discovery & comprehension (URL, Android APK, or Codebase), proactive clarifying & approval questions (`ask_question`), multi-phase QA Roadmap & Test Plan synthesis, and mandatory user Accept / Edit / Decline plan governance before test execution. Use first when beginning any QA engagement.
---

# QA Start — Project Understanding, Phased QA Roadmap & Interactive Plan Approval

Turn any input (a Website URL, an Android `.apk`, a local codebase, or a combination) into a deeply understood **Project QA Roadmap & Test Plan**, resolve approvals and uncertainties with the user, and obtain explicit **Accept / Edit / Decline** sign-off before running tests.

## Step 1 — Read-Only Project Discovery & Initial Plan Synthesis

```powershell
qa-agent init --workspace . --name "<slug>" [--url "<user-url>"] [--dashboard-url "<dashboard-url>"] [--apk "<app.apk>"] [--repo "<backend-repo>"] [--mobile-repo "<mobile-repo>"] [--openapi "<spec>"] --env staging --generate-scripts
qa-agent discover --project qa-projects/<slug>
qa-agent plan --project qa-projects/<slug>
```
What this generates (100% read-only; zero LLM tokens spent scanning code):
- `discovery/discovery-index.json` & `discovery-summary.md` — crawled user & complex dashboard routes (including SPA `[role="tab"]` panels, data tables, switches, comboboxes, stuck loaders), captured XHR APIs, CAPTCHAs, APK manifest/permissions, repo architecture & `untestedModules`, plus auto-detected **`openQuestions`** and **`approvalsNeeded`**.
- `discovery/domain-intelligence.json` & `domain-intelligence.md` — **static domain & business-rule intelligence** extracted across backend & mobile repositories: entity models/relations, **storefront & mobile visibility preconditions** (`non_empty_relation_required` such as `products_count > 0` / `whereHas`, `is_active`/`is_published`/`is_featured` flags, stock & schedule guards), `crossSurfaceEntityGuidance` (`composite_requires_children` vs `self_contained`), API auth guards (`bearer_token` vs `web_session_cookie`), and cache/queue/Service-Worker layers.
- `plans/project-understanding.md` — product purpose, user vs. dashboard control-plane surface map, **Domain Entity Visibility Preconditions & Business Invariants table**, risk hotspots, and pending questions/approvals.
- `plans/qa-roadmap.md` — phased P0/P1 QA roadmap across Smoke, Functional Journeys & Dynamic Expansion, **Complex Dashboard & Cross-Surface Propagation (`Dashboard -> User Web & Mobile App`)**, Mobile APK, API/AuthZ/OWASP, Multi-Viewport UI/UX & Copy, Codebase Unit/Integration Gaps, and Two-Subagent Audit Gate.
- `plans/test-plan.md`, `plans/scenarios.json`, `plans/cross-surface-scenarios.json`, `plans/api-scenarios.json`, and `plans/plan-approval.json` (`status: PENDING_APPROVAL`).

- `discovery/ai-architect-brief.md` & `ai-architect-brief.json` — **single-read ~1.5k-token semantic brief for AI reasoning**: live Customer vs. Admin account identity cues, real domain sample terms, Global Chrome vs. Page-Specific locators grouped by unique route template, Dashboard control-plane modules, entity visibility preconditions, and API auth guards.

**AI-First Smart Journey Design (Do NOT Rely Blindly on `AUTO-*` Starter Scripts!)**:
- `qa-agent plan` writes a minimal starter skeleton (`planMode: "starter_skeleton_for_ai_curation"`).
- Read **`discovery/ai-architect-brief.md`** (1 read replaces 50+ file reads!) and **author smart, stateful, non-repetitive business journeys** (`"autoSynthesized": false`) in `plans/scenarios.json`, `plans/cross-surface-scenarios.json`, and `plans/api-scenarios.json` using real catalog/domain terms, strict Customer vs. Admin role separation, and valid entity visibility preconditions — then verify in `<50ms` (0 tokens) via:
  ```powershell
  qa-agent validate-plan --project qa-projects/<slug>
  ```

## Step 2 — Proactive Authentication, Clarification & Approval Interview (`ask_question`)

**Never guess silently.** If `openQuestions` or `approvalsNeeded` is non-empty — especially for **Dashboards** or **Auth-protected apps/APIs** — immediately call `ask_question`:

### A. 3-Choice Authentication Intake (Whenever Dashboard or Auth Is Needed)
Offer the user all 3 ways to authenticate (`--surface dashboard` and/or `--surface user`):
1. **`(Recommended) Sign in myself in a live browser`** *(2FA / SSO / Passkey safe)*:
   ```powershell
   qa-agent auth --project qa-projects/<slug> --surface <dashboard|user> --mode browser
   ```
   *(Opens headed Chrome with a floating green **`[Save QA Session & Continue]`** button — user signs in and clicks Save!)*
2. **`Provide a Bearer Token / Session Cookie / Auth Header`**:
   Ask the user for the token/cookie/env-var, then run:
   ```powershell
   qa-agent auth --project qa-projects/<slug> --surface <dashboard|user> --mode token [--token "<jwt>" | --token-env QA_TOKEN | --cookie "sid=..." | --local-storage "token=..."]
   ```
3. **`Provide Test Login Data (Username/Email & Password)`**:
   Ask the user for the test credentials, then run automated form login:
   ```powershell
   qa-agent auth --project qa-projects/<slug> --surface <dashboard|user> --mode credentials --username "<user>" --password "<pass>"
   ```
*(CRITICAL: Keep `--surface dashboard` strictly for Admin/Operator accounts and `--surface user` strictly for non-admin Customer accounts or Guest. Check `roleMismatch` / `roleWarning` in `qa-agent auth` output, and ALWAYS re-run `qa-agent discover --project qa-projects/<slug>` and `qa-agent plan --project qa-projects/<slug>` after authenticating either `dashboard` or `user` so scenarios match that role's actual visible DOM!)*

### B. Safety Approvals & Scope Questions
- **Write & Cross-Surface Sync Approvals**: `APPROVAL-DASHBOARD-SYNC` (synthetic dashboard mutations + rollback), `APPROVAL-WRITES` (staging form submits vs read-only validation), checkout/email forms, sensitive APK permissions, physical devices, or paid cloud grids.
- **Roles, Flows & CAPTCHA**: RBAC roles (`anonymous`, `userA`, `userB`, `admin`), priority `Dashboard -> User Web/Mobile` flows, `passive-verify` vs headed `hitl-pause` CAPTCHA mode.

Record answers and update the plan:
```powershell
qa-agent plan-status --project qa-projects/<slug> --record-edit "<summary>" --answer KEY=VALUE [--enable-writes | --disable-writes] [--domains "..."] [--exclude-pattern "..."]
```

## Step 3 — Mandatory Visible Plan Presentation & Accept / Edit / Decline Gate

`qa-agent run` is **locked by default** until `plans/plan-approval.json` is `APPROVED`:
1. **Write the Plan Artifact**: Create a user-facing Plan Artifact (`write_file` in `<artifactDir>` with `ArtifactMetadata(UserFacing=True, RequestFeedback=True, Summary=...)`).
2. **NEVER call `ask_question` in the same turn you present the plan!** Calling `ask_question` pauses the UI inside the collapsed tool block before the plan renders, hiding the plan from the user.
3. **End your turn and print the readable QA Roadmap & Planned Scenarios directly in chat**:
   - Include the **Phased QA Roadmap table**, **exact key scenarios** (Web, Cross-Surface Dashboard -> User View, API/RBAC, Mobile, UI/UX), and note that execution runs in **Live Visual Watch Mode** (visible Google Chrome with Live QA HUD + spotlight rings & visible Android Emulator touch dots; `--headless` optional).
   - Ask the user in plain text at the bottom to click **`Proceed`** (or reply **`Accept`**), reply with **any edits**, or reply **`Decline`**.
4. **On User Reply**:
   - **Edited**: Apply edits (`qa-agent plan-status --record-edit "..."` + scenario/roadmap edits), update the artifact, and show the updated summary in chat.
   - **Declined**: `qa-agent plan-status --project qa-projects/<slug> --decline --notes "<reason>"` and stop.
   - **Accepted / Proceed**: `qa-agent plan-status --project qa-projects/<slug> --approve --notes "Approved by user"`, then run `qa-agent run --project qa-projects/<slug>` (live visible mode by default!).

## Step 4 — Deep Test Design & Token-Efficient Two-Subagent Quality Gate
- Consult [references/test-design-matrix.md](./references/test-design-matrix.md) to layer Equivalence Partitioning, Boundary Values, Decision Tables, State Transitions, and Pairwise coverage onto high-risk modules.
- After `qa-agent run` finishes, read `runs/<run-id>/summary.md` and **`runs/<run-id>/ai-triage-brief.md`** (~1.2k-token Root-Cause Cluster brief — do NOT load raw multi-hundred-KB `*-results.json` or `100 KB` `triage-digest.json` files!), inspect 3–5 representative screenshots via `read_file`, and **always run the 2-subagent verification gate** whenever any non-`PASS` finding exists:
  1. `invoke_subagent(TypeName="qa-defect-verifier", ...)` -> audits `ai-triage-brief.md` + `discovery/ai-architect-brief.md`, writing cluster-level `<run_dir>/verification-audit.json`
  2. `invoke_subagent(TypeName="qa-rating-auditor", ...)` -> audits `ai-triage-brief.md` + `verification-audit.json`, writing `<run_dir>/rating-audit.json`
  3. `qa-agent apply-audits --run-dir qa-projects/<slug>/runs/<run-id>` -> expands `clusterId` decisions via `triage-digest.json` and regenerates verified `qa-report.pdf`, `uiux-report.pdf`, and `summary.md`.
