"""Tests for v1.7.0 Live Visual Watch Mode & Visible Plan Sign-Off UX:
- Interactive sessions default to visible Google Chrome (`headed=True, slow_mo=350ms`); `--headless` / CI overrides to `(False, 0)`
- On-screen Live QA HUD mounts, updates step text, spotlights target elements, and hides cleanly during screenshots & text extraction
- Agent prompt & skill rules forbid calling `ask_question` in Stage 3 so the QA Roadmap & Test Plan always renders visibly first
"""

from __future__ import annotations

from pathlib import Path

import pytest

from qa_agent.core.browser_hud import (
    clean_screenshot,
    install_live_hud,
    resolve_visual_mode,
    spotlight_locator,
    update_live_hud,
)
from qa_agent.core.project import default_config
from qa_agent.engines.uiux_a11y import UIUX_A11Y_JS
from qa_agent.engines.web_discovery import UI_EXTRACTION_JS

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_resolve_visual_mode_defaults_to_visible_watch_mode_for_real_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = default_config("demo", base_url="https://staging.example.com")
    assert cfg["execution"]["visualMode"] is True
    assert cfg["execution"]["browserChannel"] == "chrome"

    # Simulate real interactive user/agent session (no PYTEST_CURRENT_TEST or QA_HEADLESS)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("QA_HEADLESS", raising=False)
    headed, slow_mo = resolve_visual_mode(cfg)
    assert headed is True
    assert slow_mo == 350

    # --headless flag overrides to silent fast mode
    assert resolve_visual_mode(cfg, headless_flag=True) == (False, 0)

    # Custom --slow-mo respected in headed mode
    assert resolve_visual_mode(cfg, headed_flag=True, slow_mo_override=500) == (True, 500)


def test_live_hud_spotlight_clean_screenshot_and_zero_text_leakage(tmp_path: Path, fixture_server: str) -> None:
    from playwright.sync_api import sync_playwright

    shot_path = tmp_path / "clean.png"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        install_live_hud(context, enabled=True, surface_label="ADMIN DASHBOARD", accent_color="#a855f7")
        page = context.new_page()
        page.goto(f"{fixture_server}/", wait_until="domcontentloaded")

        update_live_hud(
            page,
            enabled=True,
            title="QA-Agent Live • ADMIN DASHBOARD",
            step="▶ Filling 'Email' = 'qa@example.com'",
        )
        hud_text = page.locator("#__qa_live_hud").inner_text()
        assert "ADMIN DASHBOARD" in hud_text
        assert "Filling 'Email'" in hud_text

        # Spotlight target input
        email_loc = page.locator("#email")
        spotlight_locator(email_loc, enabled=True, color="#22c55e", hold_ms=10)
        assert email_loc.get_attribute("data-qa-spotlight") == "1"

        # Ensure HUD text NEVER leaks into discovery snapshots or UI/UX copy/contrast audits
        disc_snap = page.evaluate(UI_EXTRACTION_JS)
        assert "QA-Agent Live" not in disc_snap["visibleText"]
        assert "ADMIN DASHBOARD" not in disc_snap["visibleText"]

        uiux_eval = page.evaluate(UIUX_A11Y_JS, {"name": "desktop", "width": 1280, "height": 800})
        assert "QA-Agent Live" not in uiux_eval["visibleText"]

        # Clean screenshot hides HUD during capture and restores HUD immediately after
        clean_screenshot(page, path=shot_path, full_page=True)
        assert shot_path.exists() and shot_path.stat().st_size > 500
        hud_display_after = page.evaluate("() => document.getElementById('__qa_live_hud').style.display")
        assert hud_display_after == ""
        browser.close()


def test_prompts_guarantee_visible_plan_before_signoff() -> None:
    agent_md = (REPO_ROOT / "plugin" / "agents" / "qa-testing-agent.md").read_text(encoding="utf-8")
    skill_md = (REPO_ROOT / "plugin" / "skills" / "qa-start" / "SKILL.md").read_text(encoding="utf-8")
    rules_md = (REPO_ROOT / "plugin" / "rules" / "AGENTS.md").read_text(encoding="utf-8")

    assert "DO NOT CALL `ask_question` IN STAGE 3" in agent_md
    assert "Live Visual Watch Mode" in agent_md
    assert "NEVER call `ask_question` in the same turn you present the plan" in skill_md
    assert "NEVER call `ask_question` in that same turn" in rules_md
