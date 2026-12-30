"""Tests for zero-code copy/spelling analysis, expert UI/UX checks, auto-planning, dynamic page expansion, and Android APK parser."""

from __future__ import annotations

from pathlib import Path

from qa_agent.core.project import create_run_dir, init_project
from qa_agent.engines.android_apk import find_aapt2, parse_uiautomator_xml
from qa_agent.engines.auto_planner import synthesize_blackbox_plan
from qa_agent.engines.copy_spelling import analyze_text_blocks
from qa_agent.engines.uiux_a11y import run_uiux_a11y_audit
from qa_agent.engines.web_discovery import discover_project
from qa_agent.engines.web_runner import run_web_suite


def test_copy_spelling_detects_typos_placeholders_and_i18n_leaks() -> None:
    dirty = [
        "Please enter your pasword to recieve the the invoice.",
        "Lorem ipsum dolor sit amet {{customerName}} [object Object] auth.login.submit",
    ]
    hits = analyze_text_blocks(dirty, target="https://example.com/checkout")
    titles = " | ".join(h.title.lower() for h in hits)
    assert "spelling" in titles
    assert "duplicate consecutive word" in titles
    assert "lorem ipsum" in titles
    assert "template variable" in titles
    assert "placeholder leaked" in titles
    assert "i18n key" in titles

    clean = ["Welcome to our dashboard. Sign in with your email and password to manage settings."]
    clean_hits = analyze_text_blocks(clean, target="https://example.com/clean")
    assert clean_hits == []


def test_expert_uiux_detects_overlaps_clipped_text_and_spelling(tmp_path: Path, fixture_server: str) -> None:
    info = init_project(tmp_path, name="ux-traps", base_url=f"{fixture_server}/ux-traps")
    pdir = Path(info["projectDir"])
    run_dir = create_run_dir(pdir, "run-ux-traps")

    res = run_uiux_a11y_audit(pdir, run_dir=run_dir, viewport_names=["desktop"])
    titles = " | ".join(f["title"].lower() for f in res["findings"])
    assert "overlapping interactive ui elements" in titles
    assert "clipped or truncated text" in titles
    assert "spelling" in titles
    assert (run_dir / "uiux-visual-manifest.json").exists()


def test_auto_planner_and_continuous_dynamic_page_expansion(tmp_path: Path, fixture_server: str) -> None:
    # Start ONLY on /dynamic-start; /hidden-page is NOT linked until button "Reveal Next" is clicked!
    info = init_project(tmp_path, name="dyn-app", base_url=f"{fixture_server}/dynamic-start")
    pdir = Path(info["projectDir"])

    disc = discover_project(pdir, max_pages=5)
    assert disc["pagesCount"] == 1  # /hidden-page is NOT visible yet during initial discovery

    plan = synthesize_blackbox_plan(pdir)
    assert plan["scenariosCount"] >= 2  # route smoke + safe click on "Reveal Next"
    assert (pdir / "plans" / "test-plan.md").exists()

    run_dir = create_run_dir(pdir, "run-dyn")
    web_res = run_web_suite(pdir, run_dir=run_dir, dynamic_expand=True)
    dyn_urls = web_res.get("meta", {}).get("dynamicallyDiscoveredUrls", [])
    assert any(u.endswith("/hidden-page") for u in dyn_urls), f"Expected /hidden-page in {dyn_urls}"

    # Verify the dynamically discovered page was tested AND spell/placeholder checked!
    titles = " | ".join(f["title"].lower() for f in web_res["findings"])
    assert "dynamically discovered" in titles
    assert "lorem ipsum" in titles or "spelling" in titles


def test_android_uiautomator_parser_detects_mobile_ux_a11y_and_copy() -> None:
    sample_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node index="0" text="Welcom to teh app" resource-id="com.demo:id/title" class="android.widget.TextView" clickable="false" enabled="true" bounds="[40,100][800,180]" />
      <node index="1" text="Pay Later" resource-id="com.demo:id/btn1" class="android.widget.Button" clickable="true" enabled="true" bounds="[40,200][300,340]" />
      <node index="2" text="Continue" resource-id="com.demo:id/btn2" class="android.widget.Button" clickable="true" enabled="true" bounds="[100,220][360,360]" />
      <node index="3" text="" content-desc="" resource-id="com.demo:id/tiny_icon" class="android.widget.ImageButton" clickable="true" enabled="true" bounds="[40,400][90,450]" />
    </hierarchy>"""

    parsed = parse_uiautomator_xml(sample_xml, screen_width=1080, screen_height=2400, density=420)
    assert parsed["fingerprint"] != "empty"
    assert len(parsed["clickables"]) == 3
    ui_titles = " | ".join(i["title"].lower() for i in parsed["uiIssues"])
    assert "overlapping mobile controls" in ui_titles
    assert "missing text/contentdescription" in ui_titles
    assert "smaller than 48dp" in ui_titles

    copy_hits = analyze_text_blocks(parsed["visibleTexts"], target="MainActivity")
    assert any("spelling" in h.title.lower() for h in copy_hits)
    assert find_aapt2() is not None  # Installed on this Windows machine
