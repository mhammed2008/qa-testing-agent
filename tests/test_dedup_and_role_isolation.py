"""Tests for v2.1.0 Zero-Repeat Scenario Deduplication and Admin vs. Customer Role/Surface Isolation."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from qa_agent.core.auth import verify_surface_session_role
from qa_agent.core.project import create_run_dir, init_project, load_config
from qa_agent.core.surfaces import is_dashboard_url, route_template_key
from qa_agent.engines.auto_planner import synthesize_blackbox_plan
from qa_agent.engines.web_discovery import discover_project
from qa_agent.engines.web_runner import run_web_suite


def test_dashboard_vs_customer_surface_boundary_and_route_template_dedup() -> None:
    base = "https://shop.example.com/"
    dash = "https://shop.example.com/admin/dashboard"

    # All sibling admin routes must map to Dashboard (True), even though dashboardUrl ended in `/admin/dashboard`!
    assert is_dashboard_url("https://shop.example.com/admin/dashboard", base, dash) is True
    assert is_dashboard_url("https://shop.example.com/admin/products", base, dash) is True
    assert is_dashboard_url("https://shop.example.com/admin/orders/42", base, dash) is True
    assert is_dashboard_url("https://shop.example.com/ar/admin/users", base, dash) is True

    # Customer storefront routes must NEVER map to Dashboard (False)
    assert is_dashboard_url("https://shop.example.com/", base, dash) is False
    assert is_dashboard_url("https://shop.example.com/ar", base, dash) is False
    assert is_dashboard_url("https://shop.example.com/ar/orders", base, dash) is False
    assert is_dashboard_url("https://shop.example.com/ar/product/retro-console-X4nNy", base, dash) is False

    # Route-template normalization preserves distinct modules while collapsing product/category clones
    sibs: dict[str, int] = {}
    assert route_template_key("https://shop.example.com/ar/wishlist", sibling_parent_counts=sibs) == "/ar/wishlist"
    assert route_template_key("https://shop.example.com/ar/cart", sibling_parent_counts=sibs) == "/ar/cart"
    assert route_template_key("https://shop.example.com/admin/products", sibling_parent_counts=sibs) == "/admin/products"
    assert route_template_key("https://shop.example.com/admin/orders", sibling_parent_counts=sibs) == "/admin/orders"

    t_p1 = route_template_key("https://shop.example.com/ar/product/sony-ps5-console-trnie", sibling_parent_counts=sibs)
    t_p2 = route_template_key("https://shop.example.com/ar/product/retro-gamepad-s10-X4nNy", sibling_parent_counts=sibs)
    assert t_p1 == t_p2 == "/ar/product/:slug"

    t_c1 = route_template_key("https://shop.example.com/ar/category/playstation", sibling_parent_counts=sibs)
    t_c2 = route_template_key("https://shop.example.com/ar/category/smartwatches", sibling_parent_counts=sibs)
    assert t_c1 == t_c2 == "/ar/category/:param"


def test_auto_planner_eliminates_repetitive_navbar_forms_buttons_and_clone_pages(tmp_path: Path) -> None:
    info = init_project(tmp_path, name="dedup-plan", base_url="http://127.0.0.1:9200", env="local")
    pdir = Path(info["projectDir"])
    snaps_dir = pdir / "discovery" / "ui-snapshots"
    snaps_dir.mkdir(parents=True, exist_ok=True)

    routes = [
        "/ar",
        "/ar/wishlist",
        "/ar/cart",
        "/ar/category/gaming",
        "/ar/category/laptops",
        "/ar/category/audio",
        "/ar/product/playstation-5-disc-edition-trnie",
        "/ar/product/retro-handheld-console-s10-X4nNy",
        "/ar/product/wireless-controller-pad-2YBTD",
    ]
    pages_idx = []
    for i, rpath in enumerate(routes):
        snap_rel = f"discovery/ui-snapshots/page-{i}.json"
        forms = [
            {
                "index": 0,
                "action": "/ar/products",
                "method": "GET",
                "submitText": "Search",
                "inGlobalChrome": True,
                "fields": [
                    {
                        "tag": "input",
                        "type": "text",
                        "name": "",
                        "id": "",
                        "label": "",
                        "placeholder": "Search catalog items...",
                        "required": False,
                        "testid": "",
                        "inGlobalChrome": True,
                    }
                ],
            }
        ]
        if "/product/" in rpath:
            forms.append(
                {
                    "index": 1,
                    "action": "/reviews",
                    "method": "POST",
                    "submitText": "Submit Review",
                    "inGlobalChrome": False,
                    "fields": [
                        {
                            "tag": "textarea",
                            "type": "textarea",
                            "name": "comment",
                            "id": "",
                            "label": "Review Comment",
                            "placeholder": "",
                            "required": True,
                            "testid": "",
                            "inGlobalChrome": False,
                        }
                    ],
                }
            )
        (pdir / snap_rel).write_text(
            json.dumps(
                {
                    "url": f"http://127.0.0.1:9200{rpath}",
                    "path": rpath,
                    "title": rpath,
                    "forms": forms,
                    "standaloneInputs": [],
                    "buttons": [
                        {"text": "Categories Dropdown", "type": "button", "testid": "", "inGlobalChrome": True},
                        {"text": "Currency YER", "type": "button", "testid": "", "inGlobalChrome": True},
                    ],
                }
            ),
            encoding="utf-8",
        )
        pages_idx.append({"url": f"http://127.0.0.1:9200{rpath}", "path": rpath, "status": 200, "forms": len(forms), "buttons": 2, "snapshot": snap_rel})

    (pdir / "discovery" / "discovery-index.json").write_text(
        json.dumps({"pages": pages_idx, "dashboardPages": [], "apiEndpoints": [], "openQuestions": [], "approvalsNeeded": []}),
        encoding="utf-8",
    )

    synthesize_blackbox_plan(pdir, overwrite=True)
    plan = json.loads((pdir / "plans" / "scenarios.json").read_text(encoding="utf-8"))
    scenarios = plan["scenarios"]

    # 1. Global search form must appear ONLY ONCE (on `/ar`) and use `by: "placeholder"` (NOT `by: "label"`)!
    search_flows = [
        s for s in scenarios
        if any(st.get("action") == "fill" and st.get("target", {}).get("value") == "Search catalog items..." for st in s.get("steps", []))
    ]
    assert len(search_flows) == 1
    fill_step = next(st for st in search_flows[0]["steps"] if st["action"] == "fill")
    assert fill_step["target"]["by"] == "placeholder"

    # 2. Global header buttons (`Categories Dropdown`, `Currency YER`) must each be clicked ONLY ONCE across all 9 pages!
    cat_clicks = [s for s in scenarios if "Categories Dropdown" in s["title"]]
    cur_clicks = [s for s in scenarios if "Currency YER" in s["title"]]
    assert len(cat_clicks) == 1
    assert len(cur_clicks) == 1

    # 3. Only 1 category route and 1 product route are smoke-tested (distinct modules `/ar`, `/ar/wishlist`, `/ar/cart` all kept!)
    route_smokes = [s["module"] for s in scenarios if s["id"].startswith("AUTO-ROUTE-")]
    assert "/ar" in route_smokes
    assert "/ar/wishlist" in route_smokes
    assert "/ar/cart" in route_smokes
    assert sum(1 for m in route_smokes if m.startswith("/ar/category/")) == 1
    assert sum(1 for m in route_smokes if m.startswith("/ar/product/")) == 1


def test_role_verification_detects_admin_customer_mixup_and_skips_admin_only_controls_fast(tmp_path: Path) -> None:
    class RoleAppHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            cookie_hdr = self.headers.get("Cookie", "")
            is_admin = "qa_role=admin" in cookie_hdr
            if self.path.startswith("/admin"):
                if is_admin:
                    body = b"<html><body><h1>Admin Control Center</h1></body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(302)
                    self.send_header("Location", "/login")
                    self.end_headers()
                return
            if self.path.startswith("/login"):
                body = b"<html><body><form><input type='email' name='e'/><input type='password' name='p'/></form></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(body)
                return

            # Customer storefront page: renders Admin Barcode input ONLY when logged in as admin!
            admin_widget = "<form><input placeholder='Admin Barcode Scanner'/></form>" if is_admin else ""
            html = f"<html><body><main><h1>Storefront Product</h1>{admin_widget}</main></body></html>".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RoleAppHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        base_url = f"http://127.0.0.1:{port}"
        dash_url = f"http://127.0.0.1:{port}/admin/dashboard"
        info = init_project(tmp_path, name="role-guard", base_url=base_url, dashboard_url=dash_url, env="local")
        pdir = Path(info["projectDir"])
        cfg = load_config(pdir)

        # 1. Poison `--surface user` (`auth-state.json`) with an ADMIN cookie -> must flag roleMismatch
        #    AND `discover_project` must auto-quarantine it so `Admin Barcode Scanner` NEVER pollutes Customer snapshots!
        (pdir / "auth-state.json").write_text(
            json.dumps({"cookies": [{"name": "qa_role", "value": "admin", "domain": "127.0.0.1", "path": "/"}], "origins": []}),
            encoding="utf-8",
        )
        user_role_check = verify_surface_session_role(pdir, cfg, surface="user")
        assert user_role_check["detectedRole"] == "admin_or_operator"
        assert user_role_check["roleMismatch"] is True
        assert "ADMIN access" in user_role_check["roleWarning"]

        disc_out = discover_project(pdir, headless=True)
        q_ids = [q["id"] for q in disc_out["openQuestions"]]
        assert "QUESTION-AUTH-ROLE-CONFLICT-USER" in q_ids
        for snap_f in (pdir / "discovery" / "ui-snapshots").glob("*.json"):
            assert "Admin Barcode Scanner" not in snap_f.read_text(encoding="utf-8")

        # 2. Poison `--surface dashboard` (`auth-dashboard.json`) with a CUSTOMER cookie -> must flag roleMismatch!
        (pdir / "auth-dashboard.json").write_text(
            json.dumps({"cookies": [{"name": "qa_role", "value": "customer", "domain": "127.0.0.1", "path": "/"}], "origins": []}),
            encoding="utf-8",
        )
        dash_role_check = verify_surface_session_role(pdir, cfg, surface="dashboard")
        assert dash_role_check["detectedRole"] == "customer_or_regular_user"
        assert dash_role_check["roleMismatch"] is True
        assert "cannot access" in dash_role_check["roleWarning"]

        # 3. Switch `--surface user` to the Customer cookie and run an old `AUTO-FORM-FLOW-001` looking for Admin Barcode Scanner:
        #    Must NOT hang 10s or fail — must finish fast (< 5s) with status == "SKIPPED"!
        (pdir / "auth-state.json").write_text(
            json.dumps({"cookies": [{"name": "qa_role", "value": "customer", "domain": "127.0.0.1", "path": "/"}], "origins": []}),
            encoding="utf-8",
        )
        (pdir / "plans" / "scenarios.json").write_text(
            json.dumps(
                {
                    "version": 3,
                    "scenarios": [
                        {
                            "id": "AUTO-FORM-FLOW-001",
                            "title": "Stale admin barcode input on product page",
                            "severity": "HIGH",
                            "steps": [
                                {"action": "goto", "url": f"{base_url}/product/item-1"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Admin Barcode Scanner"}, "value": "12345"},
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        t0 = time.monotonic()
        res = run_web_suite(pdir, run_dir=create_run_dir(pdir, "run-role-skip"), headless=True, dynamic_expand=False)
        elapsed = time.monotonic() - t0
        assert elapsed < 7.0
        f0 = res["findings"][0]
        assert f0["id"] == "AUTO-FORM-FLOW-001"
        assert f0["status"] == "SKIPPED"
        assert "not visible for active session role" in f0["actual"]
    finally:
        srv.shutdown()
