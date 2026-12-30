---
name: qa-cloud-mobile-ai
description: Zero-code Android APK emulator testing (auto-boot AVD, install, dynamic screen exploration, mobile UI/UX, spelling & crash detection), Flutter/Android local testing, smart routing for TestMu AI cloud grid (Browser Cloud, SmartUI, HyperExecute, Real Devices, Test Manager, KaneCLI), and AI/LLM system/skill safety evaluation (prompt-injection guard, Rook). Use when testing Android APKs, mobile apps, cloud grids, or AI agents.
---

# QA Mobile (APK & Flutter), Cloud Grid & AI System Testing

## 1. Zero-Code Black-Box Android APK Testing (Local Emulator, Free)
When the user provides **only an `.apk` file** (no source code required):
```powershell
# Inspect APK metadata only
qa-agent apk --apk "C:\path\to\app.apk" --inspect-only

# Full autonomous run: auto-boot emulator -> install -> explore all screens dynamically -> audit UI/UX, spelling & crashes -> HTML/PDF report
qa-agent apk --apk "C:\path\to\app.apk" --workspace . --max-screens 15 [--avd Pixel_10_Pro]
```
What `qa-agent apk` checks automatically on EVERY initial + dynamically discovered screen:
- **Emulator & Install**: Uses connected `adb` device/emulator or auto-boots an installed AVD; installs with `-r -g` and launches main activity.
- **Dynamic Screen Expansion**: Fingerprints each screen (`Activity + UI hierarchy`), safely taps interactive tabs/buttons/items (skipping destructive actions like Delete/Pay/Logout), and automatically tests newly revealed screens.
- **Mobile UI/UX & TalkBack A11y**: `< 48dp` tap targets, overlapping clickable widgets, off-screen/clipped bounds, clickable controls missing `text`/`content-desc`, blank screens.
- **Copy & Spelling**: Runs `copy_spelling` on all rendered Android text nodes (typos, placeholders, untranslated keys).
- **Crashes & ANRs**: Scans `adb logcat` for `FATAL EXCEPTION` and `ANR in`.
- **Visual UX Review**: Inspect `runs/<run-id>/screenshots/mobile/*.png` (listed in `mobile-visual-manifest.json`) using `read_file` to catch visual polish & mobile UX issues.

## 2. Flutter / Android Source Testing
- Combine `qa-agent code --repo . --framework flutter` with `flutter_dart-mcp-server` (`widget_inspector`, `flutter_driver_command`, `get_runtime_errors`) and `flutter_a11y_agent`.

## 3. TestMu AI Cloud Grid (`testmu-ai_testmu-ai` MCP)
Consult [references/mcp-routing-guide.md](./references/mcp-routing-guide.md). **Confirm with the user before starting credit-spending cloud actions**:
- Read-only safe: `automation_list_builds`, `automation_list_sessions`, `analytics_list_flaky_tests`, `smartui_list_builds`.
- Paid/mutating (ask first): `browser_cloud_open/click/type`, `smartui_run_ai_diff/approve/reject`, `a11y_run_scan`, `app_upload_real_device`, `rook_*`.

## 4. AI / LLM Safety & Skill Evaluation
- Local OWASP LLM01 prompt-injection scan: `qa-agent ai-guard <file|->` (`--selftest` to verify all 10 rules).
- Agent assurance & red-teaming: route to `rook-skill` / `rook_*` MCP when evaluating a user-owned AI agent.
