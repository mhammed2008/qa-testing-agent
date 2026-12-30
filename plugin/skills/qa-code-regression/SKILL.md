---
name: qa-code-regression
description: Automated unit, integration, and feature testing (pytest, Jest, Vitest, Laravel Pest/PHPUnit, Flutter/Dart test), code coverage gap analysis, smoke/sanity gating, regression scoping, flaky test quarantine, and test suite curation. Use when writing, running, debugging, or pruning automated code test suites.
---

# QA Codebase, Feature & Regression Testing

Auto-detect and run repository test suites through `qa-agent code`, keeping runs fast, surgical, and free of flaky noise.

## 1. Auto-Detect & Run Local Codebase Tests
```powershell
# Detect stack frameworks (pytest, vitest, jest, pest, phpunit, flutter)
qa-agent code --repo . --detect-only

# Surgical run on git-changed test files (default fast feedback)
qa-agent code --repo . --changed-only

# Targeted single file or full suite with coverage into QA project run
qa-agent code --repo . --target tests/test_auth.py --project qa-projects/<slug> [--coverage]
```

## 2. Stack-Specific Best Practices
- **Python (`pytest`)**: Arrange-Act-Assert, pure fixtures, explicit test-double roles (stub/spy/mock/fake), `--junitxml` for unified reporting.
- **JS/TS (`vitest` / `jest`)**: Isolate async timers/fetch mocks, assert observable behavior over implementation internals.
- **Laravel (`pest` / `phpunit`)**: Cover route endpoints, FormRequest validation rules, authorization policies, multi-tenant isolation, state transitions, quotas, queued jobs/events (`Event::fake()`, `Queue::fake()`), and `RefreshDatabase` side effects.
- **Flutter/Dart (`flutter test`)**: Use `flutter_dart-mcp-server` (`analyze_files`, `get_runtime_errors`) alongside unit, widget (`WidgetTester`), and integration tests.

## 3. Regression Scoping, Coverage & Reliability Hygiene
- **Smoke / BVT Gate**: Keep a `< 2 min` critical-path smoke subset (health, auth, primary CRUD, checkout/core write) that fast-fails broken builds.
- **Risk-Based Coverage Ratchet**: Measure coverage gaps on *high-risk business logic* rather than chasing vanity 100% on boilerplate.
- **Flake Triage & Quarantine**: Classify flakes by root cause (timing/race, shared mutable state, selector drift, external network dependency). Quarantine chronic flakes with a tracking ticket instead of ignoring red builds.
- **Suite Curation**: Periodically prune duplicate tests, merge redundant slow E2E checks down to unit/API layers (healthy test pyramid), and enforce deterministic test data setup/teardown.
