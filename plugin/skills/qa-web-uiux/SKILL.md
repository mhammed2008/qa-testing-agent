---
name: qa-web-uiux
description: Web E2E functional testing, continuous dynamic page expansion, expert UI/UX visual & layout audits (overlaps, clipped text, distortion, responsive ergonomics), visible text & spelling/localization analysis, exploratory sessions, Playwright semantic locators, selector drift recovery, and visual screenshot regression. Use when testing web pages, copy/spelling, user flows, or UI/UX quality.
---

# QA Web, Copy/Spelling & Expert UI/UX Testing

Combine deterministic Playwright execution, visible text/spelling auditing, automated visual layout heuristics, and multimodal screenshot UX review.

## 1. Functional E2E + Continuous Dynamic Page Expansion
Run planned scenarios AND automatically discover + test any newly uncovered pages:
```powershell
qa-agent web --project qa-projects/<slug> [--headed] [--max-dynamic-pages 20]
```
- Uses resilient semantic locators (`role` -> `label` -> `placeholder` -> `testid` -> `text` -> `css`).
- Any new same-origin route revealed by clicks, navigation, or form submissions is automatically crawled, snapshotted, spell-checked, and queued for UI/UX testing.

## 2. Visible Text, Spelling & Localization Audit
Run standalone or automatically inside `qa-agent uiux` / `qa-agent run`:
```powershell
qa-agent copy --project qa-projects/<slug>
```
Detects:
- Misspelled English words with suggested corrections (`pyspellchecker` + technical allowlist to avoid false positives)
- Duplicate consecutive words (`"the the"`)
- Placeholder/dev leaks (`Lorem ipsum`, `TODO`, `TBD`, `undefined`, `NaN`, `[object Object]`)
- Untranslated i18n keys (`auth.login.title`, `{{variable}}`, `%{count}`) and mojibake encoding errors

## 3. Expert UI/UX Audit (Scripted + Multimodal Vision)
Run across Desktop (`1440x900`), Tablet (`768x1024`), and Mobile (`390x844`):
```powershell
qa-agent uiux --project qa-projects/<slug>
```
Consult [references/uiux-rubric.md](./references/uiux-rubric.md). Automatically flags:
- Overlapping interactive elements / layout collisions
- Clipped or truncated text (`overflow: hidden` cutting off visible words)
- Stretched / aspect-ratio distorted images & broken images
- Horizontal overflow, WCAG 2.2 AA contrast failures, missing labels/headings, small mobile tap targets (`< 44x44px`)

**Multimodal Visual UX Expert Pass**: Open key screenshots from `runs/<run-id>/uiux-visual-manifest.json` via `read_file` to identify high-level design/UX flaws (visual clutter, weak visual hierarchy, awkward alignment, inconsistent spacing, unclear CTAs) and include them in your summary!

## 4. Complex Dashboards & Cross-Surface Propagation (`Dashboard -> User Web & Mobile App`)
When testing an Admin/Merchant/CMS Dashboard (`--dashboard-url`) alongside a Customer Website (`--url`) and/or Android Mobile App (`--apk`), define workflows in `plans/cross-surface-scenarios.json` and run:
```powershell
qa-agent sync --project qa-projects/<slug>
```
- **Isolated Sessions**: Runs `dashboardSteps` in an isolated Admin `BrowserContext` (`auth-dashboard.json`) and `verifyUserWeb` in a completely separate Customer `BrowserContext` (`auth-state.json` or anonymous) so admin cookies never leak!
- **Rich Complex-Dashboard Actions**: `click_tab` (`[role="tab"]`), `select_custom` (Radix/MUI/AntD comboboxes), `toggle_switch` (`[role="switch"]`), `assert_table_row` (`present: true/false`), `wait_for_toast`, `assert_no_skeleton`, `extract_text` / `set_var` + dynamic `{{RUN_TOKEN}}` & `${ENV_VAR}` interpolation!
- **Cross-Surface User Web & Mobile Verification + Rollback**:
  - `verifyUserWeb`: Eventual-consistency polling/reload on Customer Website (`assert_text`, `assert_not_text`, `assert_visible`, `assert_hidden`, `assert_table_row`).
  - `verifyUserMobile`: Live Android Emulator verification (`pull_to_refresh`, `relaunch_app`, `tap_text`, `tap_id`, `fill_input`, `scroll_down`, `assert_text_present`, `assert_text_absent`).
  - `cleanupDashboardSteps`: Always executes in `finally:` to delete synthetic `{{RUN_TOKEN}}` test items or restore toggled switches.

## 5. Exploratory Testing & Selector Drift Recovery
- Re-run `qa-agent discover` after UI refactors to diff `discovery/ui-snapshots/*.json` and heal broken locators.
- Use `browser` subagent or `chrome_devtools` MCP for live interactive state inspection.
