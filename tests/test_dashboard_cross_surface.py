"""End-to-end tests for Complex SPA Dashboards & Cross-Surface Propagation (v1.5.0):
- Discovering complex SPA dashboard tabs, data grids, switches, comboboxes, and cross-surface approvals
- Mutating state in an isolated Admin Dashboard (tabs, comboboxes, switches, forms, toasts, data tables)
- Verifying live state reflection in both the Customer Website AND the Customer Mobile App view
- Automatic rollback cleanup + side-by-side Dashboard/User-View thumbnails in HTML reports
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from PIL import Image

from qa_agent.core.project import create_run_dir, init_project
from qa_agent.engines.auto_planner import synthesize_blackbox_plan
from qa_agent.engines.cross_surface import run_cross_surface_suite
from qa_agent.engines.report_builder import build_reports
from qa_agent.engines.web_discovery import discover_project


class _LiveHttpMobileAppStub:
    """Simulates the Android mobile app consuming the same live backend API (`/api/mobile-feed`)."""

    package_name = "com.shopflow.mobile"

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self._visible_texts: list[str] = ["ShopFlow Mobile"]
        self.pull_to_refresh()

    def pull_to_refresh(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/api/mobile-feed", timeout=5) as resp:
            feed = json.loads(resp.read().decode("utf-8"))
        texts = ["ShopFlow Mobile"]
        if feed.get("bannerEnabled"):
            texts.append("FLASH SALE LIVE")
        texts.extend(feed.get("publishedProducts", []))
        self._visible_texts = texts

    def relaunch(self) -> None:
        self.pull_to_refresh()

    def scroll_down(self) -> None:
        pass

    def dump_parsed(self) -> dict[str, object]:
        return {"visibleTexts": list(self._visible_texts), "clickables": [], "inputs": []}

    def screenshot(self, out_path: Path) -> bool:
        Image.new("RGB", (120, 220), (20, 30, 60)).save(out_path)
        return True


def test_complex_dashboard_discovery_spa_tabs_and_roadmap(tmp_path: Path, fixture_server: str) -> None:
    info = init_project(
        tmp_path,
        name="merchant-suite",
        base_url=f"{fixture_server}/store",
        dashboard_url=f"{fixture_server}/admin",
        env="staging",
    )
    pdir = Path(info["projectDir"])

    disc = discover_project(pdir, max_pages=5)
    assert disc["pagesCount"] >= 1
    assert disc["dashboardPagesCount"] >= 1

    # Verify hidden SPA tab "Catalog & Settings" was clicked and explored during dashboard discovery!
    dash_snap_rel = disc["dashboardPages"][0]["snapshot"]
    dash_snap = json.loads((pdir / dash_snap_rel).read_text(encoding="utf-8"))
    assert len(dash_snap["tabs"]) == 2
    assert any(tp["tab"] == "Catalog & Settings" and tp["tables"] >= 1 for tp in dash_snap["exploredTabPanels"])

    # Verify cross-surface approval & flow questions were surfaced automatically
    app_ids = {a["id"] for a in disc["approvalsNeeded"]}
    oq_ids = {q["id"] for q in disc["openQuestions"]}
    assert "APPROVAL-DASHBOARD-SYNC" in app_ids
    assert "QUESTION-CROSS-SURFACE-FLOWS" in oq_ids

    plan = synthesize_blackbox_plan(pdir)
    assert plan["crossSurfaceScenariosCount"] >= 1
    roadmap_txt = Path(plan["roadmapPath"]).read_text(encoding="utf-8")
    assert "Complex Dashboard & Cross-Surface Propagation" in roadmap_txt


def test_cross_surface_dashboard_to_user_web_and_mobile_propagation_with_rollback(
    tmp_path: Path, fixture_server: str
) -> None:
    info = init_project(
        tmp_path,
        name="live-sync",
        base_url=f"{fixture_server}/store",
        dashboard_url=f"{fixture_server}/admin",
        env="local",
    )
    pdir = Path(info["projectDir"])

    cross_plan = {
        "version": 3,
        "scenarios": [
            {
                "id": "XSURF-E2E-001",
                "title": "Publish product & enable promo banner in Dashboard -> verify on User Web & Mobile App -> rollback",
                "severity": "CRITICAL",
                "expected": "Published product and toggled promo banner appear immediately on User Web and Mobile App, then roll back cleanly.",
                "preUserWebSteps": [
                    {"action": "goto", "url": "/store"},
                    {"action": "assert_not_text", "contains": "FLASH SALE LIVE"},
                ],
                "dashboardSteps": [
                    {"action": "goto", "url": "/admin"},
                    {"action": "click_tab", "value": "Catalog & Settings"},
                    {"action": "toggle_switch", "target": {"by": "label", "value": "Promo Banner"}, "checked": True},
                    {"action": "wait_for_toast", "contains": "Changes saved"},
                    {"action": "fill", "target": {"by": "label", "value": "Product Name"}, "value": "Enterprise Suite {{RUN_TOKEN}}"},
                    {"action": "select_custom", "target": {"by": "label", "value": "Publish Status"}, "option": "Published"},
                    {"action": "click", "target": {"by": "role", "role": "button", "value": "Save Product"}},
                    {"action": "wait_for_toast", "contains": "Changes saved"},
                    {"action": "assert_table_row", "contains": "Enterprise Suite {{RUN_TOKEN}}", "present": True},
                ],
                "verifyUserWeb": [
                    {"action": "goto", "url": "/store"},
                    {"action": "assert_text", "contains": "FLASH SALE LIVE"},
                    {"action": "assert_text", "contains": "Enterprise Suite {{RUN_TOKEN}}"},
                ],
                "verifyUserMobile": [
                    {"action": "pull_to_refresh"},
                    {"action": "assert_text_present", "contains": "FLASH SALE LIVE"},
                    {"action": "assert_text_present", "contains": "Enterprise Suite {{RUN_TOKEN}}"},
                ],
                "cleanupDashboardSteps": [
                    {"action": "goto", "url": "/admin"},
                    {"action": "click_tab", "value": "Catalog & Settings"},
                    {"action": "click", "target": {"by": "role", "role": "button", "value": "Delete Enterprise Suite {{RUN_TOKEN}}"}},
                    {"action": "toggle_switch", "target": {"by": "label", "value": "Promo Banner"}, "checked": False},
                ],
            }
        ],
    }
    (pdir / "plans" / "cross-surface-scenarios.json").write_text(json.dumps(cross_plan, indent=2), encoding="utf-8")

    run_dir = create_run_dir(pdir, "run-xsurf")
    res = run_cross_surface_suite(
        pdir,
        run_dir=run_dir,
        mobile_adapter_factory=lambda: _LiveHttpMobileAppStub(fixture_server),
    )

    assert res["summary"]["statuses"]["FAIL"] == 0
    assert res["summary"]["statuses"]["PASS"] == 2  # XSURF-E2E-001-WEB + XSURF-E2E-001-MOBILE
    ids = {f["id"]: f for f in res["findings"]}
    assert ids["XSURF-E2E-001-WEB"]["status"] == "PASS"
    assert ids["XSURF-E2E-001-MOBILE"]["status"] == "PASS"

    # Confirm rollback actually restored clean storefront state!
    with urllib.request.urlopen(f"{fixture_server}/api/mobile-feed", timeout=5) as resp:
        after_feed = json.loads(resp.read().decode("utf-8"))
    assert after_feed["bannerEnabled"] is False
    assert all("Enterprise Suite" not in p for p in after_feed["publishedProducts"])

    # Confirm report builder embeds BOTH Dashboard and User View evidence thumbnails!
    rep = build_reports(run_dir, project_name="live-sync", render_pdf=False)
    assert rep["verdict"] == "GO"
    qa_html = (run_dir / "qa-report.html").read_text(encoding="utf-8")
    assert "Dashboard:" in qa_html and "User View:" in qa_html
    assert "XSURF-E2E-001-1-dashboard.png" in qa_html
    assert "XSURF-E2E-001-2-user-web.png" in qa_html
    assert "XSURF-E2E-001-3-user-mobile.png" in qa_html
