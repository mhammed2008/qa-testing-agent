# Multi-Engine & MCP Routing Guide

| Testing Need | Primary Engine (Local-First / Free) | Cloud / Specialist Escalation (Ask First if Paid) |
|---|---|---|
| Site/repo discovery & snapshots | `qa-agent discover` (Playwright) | — |
| Functional Web E2E | `qa-agent web` (Playwright) | TestMu AI `browser_cloud_*` / `kane-cli` |
| Multi-viewport UI/UX & WCAG AA | `qa-agent uiux` (Playwright) | TestMu AI `smartui_*` (Visual AI) / `a11y_run_scan` |
| Live DOM, Network, Lighthouse, Heap | `chrome_devtools` MCP (`lighthouse_audit`, `performance_*`, `take_heapsnapshot`) | — |
| REST/GraphQL API & AuthZ/OWASP | `qa-agent api` | — |
| Unit / Feature / Coverage | `qa-agent code` (`pytest`, `vitest`, `jest`, `pest`, `flutter`) | TestMu AI `hyperexecute_*` (parallel CI) |
| Flutter UI & Accessibility | `flutter_dart-mcp-server` + `flutter_a11y_agent` | TestMu AI `app_*` (real devices) |
| AI / LLM Safety & Agent Eval | `qa-agent ai-guard` (OWASP LLM01) | TestMu AI `rook_*` / `agent_testing_*` |
| Reports & Release Gate | `qa-agent report` (HTML + PDF + MD) | TestMu AI `tm_*` (Test Manager sync) |
