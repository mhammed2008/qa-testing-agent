---
name: qa-a11y-perf
description: WCAG 2.2 AA accessibility audits (web and Flutter), Core Web Vitals and Lighthouse performance testing, Chrome DevTools tracing/memory-leak inspection, and observability correlation (logs, metrics, traces). Use when checking accessibility, page speed, Web Vitals, memory leaks, or runtime telemetry.
---

# QA Accessibility, Performance & Observability

Combine automated local audits (`qa-agent uiux`) with live Chrome DevTools MCP telemetry and Flutter accessibility tooling.

## 1. WCAG 2.2 AA Accessibility Audits
- **Automated Web Pass (Free, Local)**:
  ```powershell
  qa-agent uiux --project qa-projects/<slug>
  ```
  Checks color contrast (`>= 4.5:1` normal / `>= 3:1` large), heading hierarchy (`<h1>`), missing image `alt`, unlabeled form controls, unnamed buttons/links, `<html lang>`, and mobile touch targets (`>= 44x44px`).
- **Deep Live A11y & Keyboard Audit**: Use `chrome_devtools` MCP (`lighthouse_audit`, `take_snapshot`, `press_key` Tab/Shift+Tab/Escape/Enter) to verify keyboard trap absence, visible focus rings, modal focus return, ARIA live regions, and screen-reader semantics.
- **Flutter Accessibility**: Delegate Flutter widget/screen accessibility audits to the specialist `flutter_a11y_agent` subagent (`Semantics`, `MergeSemantics`, contrast, tap targets).
- **Cloud Full-Site A11y Scan (Optional, Paid)**: Confirm with the user before running TestMu AI `a11y_run_scan` / `a11y_run_local_scan`.

## 2. Performance & Memory Leak Diagnostics
- **Core Web Vitals & Budgets**:
  - `LCP <= 2.5s` | `INP <= 200ms` | `CLS <= 0.1` | `TTFB <= 800ms`
  - Run `chrome_devtools` MCP `lighthouse_audit` and `performance_start_trace` -> `performance_stop_trace` -> `performance_analyze_insight`.
- **Memory Leaks**: Capture before/after heap snapshots via `chrome_devtools` MCP `take_heapsnapshot` across repeated open/close or navigation cycles to catch detached DOM nodes and leaked listeners.
- **Load / Stress Testing**: Always require explicit user approval + staging environment before running load scripts (k6/Locust). Define ramp-up, steady state, p95/p99 latency SLOs, and error-rate abort thresholds.

## 3. Observability-Driven Verification
When a test fails or flakes, correlate evidence across 3 pillars before filing a bug:
1. **Browser/Client**: Console errors, failed XHR/fetch status codes & request IDs (`chrome_devtools` `list_network_requests`, Playwright `traces/*.zip`).
2. **Backend Logs**: Match `X-Request-Id` / `traceparent` to server exceptions.
3. **Metrics/Traces**: Verify expected error counters, latency histograms, and alerts fire on injected failures.
