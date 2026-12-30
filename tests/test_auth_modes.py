"""End-to-end tests for 3-Mode Authentication (`browser`, `token`, `credentials`) in v1.6.0:
- Automatic `QUESTION-DASHBOARD-AUTH` detection offering all 3 sign-in methods
- Mode 2 (`token` / `${ENV_VAR}` Bearer header) unlocking protected dashboards & masking secrets
- Mode 3 (`credentials` automated Playwright form sign-in) saving `auth-dashboard.json` & unlocking behind-login tables
- Mode 1 (`BROWSER_SAVE_BANNER_JS`) floating `[Save QA Session & Continue]` button in Chromium
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qa_agent.cli import main
from qa_agent.core.auth import BROWSER_SAVE_BANNER_JS
from qa_agent.core.project import init_project
from qa_agent.engines.web_discovery import discover_project


def test_unauthenticated_dashboard_asks_3_modes_then_token_auth_unlocks_it(
    tmp_path: Path, fixture_server: str, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv("QA_TEST_DASH_TOKEN", "secret-dash-token-999")

    info = init_project(tmp_path, name="tok-dash", dashboard_url=f"{fixture_server}/protected-dashboard")
    pdir = Path(info["projectDir"])
    assert (pdir / ".gitignore").exists()
    assert ".auth-secrets.json" in (pdir / ".gitignore").read_text(encoding="utf-8")

    # 1. Before auth: discovery sees Sign In screen (0 tables) and raises QUESTION-DASHBOARD-AUTH with all 3 modes
    disc_before = discover_project(pdir, max_pages=3)
    assert disc_before["dashboardPages"][0]["title"] == "Admin Sign In"
    assert disc_before["dashboardPages"][0]["tables"] == 0
    q_dash = [q for q in disc_before["openQuestions"] if q["id"] == "QUESTION-DASHBOARD-AUTH"]
    assert len(q_dash) == 1
    opts_blob = " | ".join(q_dash[0]["options"]).lower()
    assert "--mode browser" in opts_blob
    assert "--mode token" in opts_blob
    assert "--mode credentials" in opts_blob

    # 2. Configure Mode 2 (`--mode token --token-env QA_TEST_DASH_TOKEN`) via CLI
    rc = main(["auth", "--project", str(pdir), "--surface", "dashboard", "--mode", "token", "--token-env", "QA_TEST_DASH_TOKEN"])
    assert rc == 0
    tok_out = capsys.readouterr().out
    assert "secret-dash-token-999" not in tok_out  # Raw token value never leaked to stdout!

    # 3. Re-discover: token header unlocks protected dashboard & data grid, and QUESTION-DASHBOARD-AUTH clears!
    disc_after = discover_project(pdir, max_pages=3)
    assert disc_after["dashboardPages"][0]["title"] == "Unlocked Executive Dashboard"
    assert disc_after["dashboardPages"][0]["tables"] == 1
    assert not any(q["id"] == "QUESTION-DASHBOARD-AUTH" for q in disc_after["openQuestions"])


def test_credentials_mode_logs_in_automatically_saves_session_and_unlocks_dashboard(
    tmp_path: Path, fixture_server: str, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv("QA_TEST_ADMIN_PASS", "SuperSecret123!")

    info = init_project(tmp_path, name="cred-dash", dashboard_url=f"{fixture_server}/protected-dashboard")
    pdir = Path(info["projectDir"])

    rc = main(
        [
            "auth",
            "--project",
            str(pdir),
            "--surface",
            "dashboard",
            "--mode",
            "credentials",
            "--username",
            "admin@acme.test",
            "--password",
            "${QA_TEST_ADMIN_PASS}",
        ]
    )
    out_raw = capsys.readouterr().out
    assert rc == 0, out_raw
    assert "SuperSecret123!" not in out_raw  # Password never echoed!
    parsed = json.loads(out_raw)
    assert parsed["authenticated"] is True
    assert (pdir / "auth-dashboard.json").exists()

    # Re-discover using saved cookie session -> Unlocked Executive Dashboard!
    disc = discover_project(pdir, max_pages=3)
    assert disc["dashboardPages"][0]["title"] == "Unlocked Executive Dashboard"
    assert disc["dashboardPages"][0]["tables"] == 1


def test_browser_self_signin_save_banner_sets_completion_signal(fixture_server: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        context.add_init_script(BROWSER_SAVE_BANNER_JS)
        page = context.new_page()
        page.goto(f"{fixture_server}/protected-dashboard", wait_until="domcontentloaded")
        btn = page.get_by_role("button", name="Save QA Session & Continue")
        btn.wait_for(state="visible", timeout=5000)
        btn.click()
        done = page.evaluate("() => Boolean(window.__qaAuthDone || localStorage.getItem('__qa_auth_done_signal') === '1')")
        assert done is True
        browser.close()
