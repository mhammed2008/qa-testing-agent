"""End-to-end Playwright discovery, functional scenario, visual baseline, and UI/UX-A11y tests."""

from __future__ import annotations

import json
from pathlib import Path

from qa_agent.core.project import create_run_dir, init_project
from qa_agent.engines.uiux_a11y import run_uiux_a11y_audit
from qa_agent.engines.web_discovery import discover_project
from qa_agent.engines.web_runner import generate_reusable_scripts, run_web_suite


def test_web_discovery_and_functional_runner(tmp_path: Path, fixture_server: str) -> None:
    info = init_project(tmp_path, name="web-fixture", base_url=fixture_server)
    pdir = Path(info["projectDir"])

    disc = discover_project(pdir, max_pages=10)
    assert disc["pagesCount"] >= 3
    assert (pdir / "discovery" / "discovery-summary.md").exists()
    assert (pdir / "discovery" / "discovery-index.json").exists()

    scenarios = {
        "version": 3,
        "scenarios": [
            {
                "id": "WEB-001",
                "title": "Navigate home, fill email, and capture visual baseline",
                "severity": "HIGH",
                "steps": [
                    {"action": "goto", "url": "/", "expectStatus": 200},
                    {"action": "assert_text", "contains": "Welcome to Fixture App"},
                    {"action": "fill", "target": {"by": "label", "value": "Email"}, "value": "qa@example.com"},
                    {"action": "visual_baseline", "name": "home-baseline"},
                    {"action": "click", "target": {"by": "role", "role": "link", "value": "About"}},
                    {"action": "assert_url", "contains": "/about"},
                ],
            }
        ],
    }
    (pdir / "plans" / "scenarios.json").write_text(json.dumps(scenarios, indent=2), encoding="utf-8")

    run_dir = create_run_dir(pdir, "run-web-test")
    res = run_web_suite(pdir, run_dir=run_dir)
    assert res["summary"]["statuses"]["PASS"] == 1
    assert res["summary"]["statuses"]["FAIL"] == 0
    assert (pdir / "baselines" / "home-baseline.png").exists()

    scripts = generate_reusable_scripts(pdir)
    assert len(scripts) == 3
    assert (pdir / "scripts" / "run_all.py").exists()


def test_uiux_a11y_detects_intentional_defects(tmp_path: Path, fixture_server: str) -> None:
    info = init_project(tmp_path, name="defects-fixture", base_url=f"{fixture_server}/defects")
    pdir = Path(info["projectDir"])
    run_dir = create_run_dir(pdir, "run-uiux-test")

    res = run_uiux_a11y_audit(pdir, run_dir=run_dir, viewport_names=["mobile"])
    titles = " | ".join(f["title"].lower() for f in res["findings"])
    assert "overflow" in titles
    assert "contrast" in titles
    assert "unlabeled" in titles
    assert "<h1>" in titles
    assert res["summary"]["defectSeverities"]["CRITICAL"] >= 1
