"""Surgical end-to-end integration tests for v3.0.0:
1. Project Archetype, State Machines, Full CRUD Capability Matrix & Dynamic RBAC Intelligence
2. Full Admin CRUD (navbar-logout-safe `submit_form` + `click_row_action` + confirm dialog),
   Dynamic RBAC Provisioning (`verifyRoleWeb` isolated BrowserContext), and Complete Customer Order Lifecycle + Rollback
3. Windows Android Emulator Crash Prevention (`build_emulator_launch_cmd`, cold-boot fallback recovery, `apkPath` auto-enable)
4. Product-Sense UX Information-Scent Critic, Mixed-Language Entity Leakage Detector & Arabic Proclitic / Brand Noise Removal
"""

from __future__ import annotations

import json
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from qa_agent.core.ai_brief import build_ai_architect_brief, validate_ai_test_plan
from qa_agent.core.plan_gate import apply_plan_edits
from qa_agent.core.project import create_run_dir, init_project, load_config
from qa_agent.engines.android_apk import build_emulator_launch_cmd, ensure_android_device
from qa_agent.engines.code_intelligence import analyze_repositories
from qa_agent.engines.copy_spelling import analyze_text_blocks
from qa_agent.engines.cross_surface import run_cross_surface_suite
from qa_agent.engines.uiux_a11y import run_uiux_a11y_audit
from qa_agent.engines.web_runner import run_web_suite


def test_archetype_crud_matrix_and_rbac_intelligence(tmp_path: Path) -> None:
    repo = tmp_path / "ecom_repo"
    (repo / "app" / "Models").mkdir(parents=True)
    (repo / "database" / "seeders").mkdir(parents=True)
    (repo / "routes").mkdir(parents=True)

    for mname in ("Product", "Category", "Order", "CartItem", "Role", "User", "Coupon", "ReturnRequest"):
        (repo / "app" / "Models" / f"{mname}.php").write_text(
            f"<?php namespace App\\Models; class {mname} extends Model {{ protected $fillable = ['name', 'is_active']; }}\n",
            encoding="utf-8",
        )
    (repo / "database" / "seeders" / "RolePermissionSeeder.php").write_text(
        "<?php $perms = ['products.view', 'products.create', 'roles.manage', 'orders.approve'];\n",
        encoding="utf-8",
    )
    (repo / "routes" / "web.php").write_text(
        """<?php
Route::get('/cart', 'CartController@index');
Route::get('/checkout', 'CheckoutController@index');
Route::get('/orders', 'OrderController@index');
Route::prefix('admin')->middleware('auth')->group(function () {
    Route::get('/products', 'AdminProductController@index');
    Route::get('/products/create', 'AdminProductController@create');
    Route::get('/categories', 'AdminCategoryController@index');
    Route::get('/orders', 'AdminOrderController@index');
    Route::get('/users', 'AdminUserController@index');
    Route::get('/roles', 'AdminRoleController@index');
});
""",
        encoding="utf-8",
    )

    info = init_project(
        tmp_path,
        name="arch-suite",
        base_url="http://127.0.0.1:9400",
        dashboard_url="http://127.0.0.1:9400/admin",
        repo_path=str(repo),
        env="local",
    )
    pdir = Path(info["projectDir"])
    intel = analyze_repositories([repo], discovery_dir=pdir / "discovery")

    assert intel["projectArchetype"] == "e_commerce_platform"
    assert intel["rbacModel"]["supportsDynamicRoleProvisioning"] is True
    assert "products.view" in intel["rbacModel"]["samplePermissions"]
    assert any("Order Lifecycle" in sm["name"] for sm in intel["stateMachines"])

    crud_mods = {c["module"]: c for c in intel["featureCrudMatrix"]}
    assert {"products", "categories", "orders", "users", "roles"} <= set(crud_mods.keys())
    assert crud_mods["products"]["hasDedicatedCreateRoute"] is True

    (pdir / "discovery" / "discovery-index.json").write_text(
        json.dumps({"pages": [], "dashboardPages": [], "apiEndpoints": [], "domainIntelligence": intel}),
        encoding="utf-8",
    )
    build_ai_architect_brief(pdir)
    brief_md_path = pdir / "discovery" / "ai-architect-brief.md"
    brief_md = brief_md_path.read_text(encoding="utf-8")
    assert brief_md_path.stat().st_size < 10_000  # <= ~2.5k tokens
    assert "e_commerce_platform" in brief_md
    assert "Complete Admin CRUD & Functional Capability Matrix" in brief_md
    assert "DYNAMIC RBAC MATRIX REQUIRED" in brief_md


def test_full_crud_scoped_submit_dynamic_rbac_login_and_complete_order_lifecycle(tmp_path: Path) -> None:
    """Verify full Admin CRUD (with navbar Logout trap!), isolated `verifyRoleWeb` Staff Role login, and Customer full Order -> Admin cancel."""
    state: dict[str, Any] = {
        "products": [{"id": "1", "name": "Wireless Console Pro", "price": "500"}],
        "roles": {"superadmin": ["products", "roles", "users", "orders"]},
        "users": {"admin@shop.test": {"password": "pw", "role": "superadmin"}},
        "orders": [],
        "sessions": {"adm_tok": "admin@shop.test", "cust_tok": "customer"},
        "logout_clicked": False,
    }

    class FullPlatformHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def _current_user(self) -> tuple[str, list[str]]:
            cookie_hdr = self.headers.get("Cookie", "")
            for part in cookie_hdr.split(";"):
                part = part.strip()
                if part.startswith("sid="):
                    tok = part.split("=", 1)[1]
                    uname = state["sessions"].get(tok, "")
                    if uname == "customer":
                        return ("customer", [])
                    uobj = state["users"].get(uname)
                    if uobj:
                        perms = state["roles"].get(uobj["role"], [])
                        return (uname, perms)
            return ("guest", [])

        def _send_html(self, html: str, status: int = 200, set_cookie: str = "") -> None:
            body = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if set_cookie:
                self.send_header("Set-Cookie", set_cookie)
            self.end_headers()
            self.wfile.write(body)

        def _admin_shell(self, inner: str) -> str:
            # Intentional trap: first <form><button type="submit"> in DOM is Navbar Logout!
            return f"""<html><body>
            <header><nav>
              <form method="POST" action="/logout"><button type="submit">Log Out</button></form>
            </nav></header>
            <main>{inner}</main>
            </body></html>"""

        def do_GET(self) -> None:
            uname, perms = self._current_user()
            parsed = urllib.parse.urlparse(self.path)
            qs = dict(urllib.parse.parse_qsl(parsed.query))

            if parsed.path == "/login":
                self._send_html(
                    """<html><body><main>
                    <form method="POST" action="/login">
                      <input type="email" name="email" placeholder="Email" />
                      <input type="password" name="password" placeholder="Password" />
                      <button type="submit">Sign In</button>
                    </form></main></body></html>"""
                )
                return

            if parsed.path == "/store":
                items = "".join(f"<li>{p['name']} - ${p['price']}</li>" for p in state["products"])
                self._send_html(
                    f"""<html><body><main>
                    <h1>Storefront Catalog</h1><ul>{items}</ul>
                    <a href="/checkout">Go To Checkout</a>
                    </main></body></html>"""
                )
                return

            if parsed.path == "/checkout":
                self._send_html(
                    """<html><body><main><h1>Checkout</h1>
                    <form method="POST" action="/checkout/place">
                      <input type="text" name="address" placeholder="Delivery Address" />
                      <select name="payment"><option value="cod">Cash on Delivery</option></select>
                      <button type="submit">Place Order</button>
                    </form></main></body></html>"""
                )
                return

            if parsed.path.startswith("/orders/"):
                oid = parsed.path.split("/")[-1]
                order = next((o for o in state["orders"] if o["id"] == oid), None)
                if not order:
                    self._send_html("<h1>Order Not Found</h1>", status=404)
                    return
                self._send_html(
                    f"""<html><body><main>
                    <h1>Order Confirmation</h1>
                    <p id="order-ref">Order #{order['id']} placed via {order['payment']} ({order['status']})</p>
                    <p class="order-items-summary">{order['items']}</p>
                    </main></body></html>"""
                )
                return

            # Admin routes enforce dynamic RBAC permissions!
            if parsed.path.startswith("/admin/"):
                mod = parsed.path.split("/")[2]
                if mod not in perms:
                    self._send_html("<h1>403 Forbidden Role Access</h1>", status=403)
                    return

                if parsed.path == "/admin/products":
                    edit_id = qs.get("edit")
                    edit_prod = next((p for p in state["products"] if p["id"] == edit_id), None)
                    rows = "".join(
                        f"<tr><td>{p['name']}</td><td>${p['price']}</td>"
                        f"<td><a href='/admin/products?edit={p['id']}'>Edit</a> "
                        f"<button type='button' onclick=\"if(confirm('Delete?')) window.location='/admin/products/delete?id={p['id']}'\">Delete</button></td></tr>"
                        for p in state["products"]
                    )
                    form_action = f"/admin/products/update?id={edit_prod['id']}" if edit_prod else "/admin/products/create"
                    val_name = edit_prod["name"] if edit_prod else ""
                    self._send_html(
                        self._admin_shell(
                            f"""<h1>Products CRUD</h1>
                            <table><tbody>{rows}</tbody></table>
                            <form method="POST" action="{form_action}">
                              <input type="text" name="name" placeholder="Product Name" value="{val_name}" />
                              <button type="submit">Save Product</button>
                            </form>"""
                        )
                    )
                    return

                if parsed.path == "/admin/products/delete":
                    pid = qs.get("id")
                    state["products"] = [p for p in state["products"] if p["id"] != pid]
                    self.send_response(302)
                    self.send_header("Location", "/admin/products")
                    self.end_headers()
                    return

                if parsed.path == "/admin/roles":
                    rows = "".join(
                        f"<tr><td>{rname}</td><td>{','.join(rperms)}</td>"
                        f"<td><a href='/admin/roles/delete?name={urllib.parse.quote(rname)}'>Delete</a></td></tr>"
                        for rname, rperms in state["roles"].items()
                    )
                    self._send_html(
                        self._admin_shell(
                            f"""<h1>Roles Matrix</h1><table><tbody>{rows}</tbody></table>
                            <form method="POST" action="/admin/roles/create">
                              <input type="text" name="role_name" placeholder="Role Name" />
                              <input type="text" name="allowed_module" placeholder="Allowed Module" />
                              <button type="submit">Save Role</button>
                            </form>"""
                        )
                    )
                    return

                if parsed.path == "/admin/roles/delete":
                    rname = qs.get("name", "")
                    state["roles"].pop(rname, None)
                    self.send_response(302)
                    self.send_header("Location", "/admin/roles")
                    self.end_headers()
                    return

                if parsed.path == "/admin/users":
                    rows = "".join(
                        f"<tr><td>{em}</td><td>{u['role']}</td>"
                        f"<td><a href='/admin/users/delete?email={urllib.parse.quote(em)}'>Delete</a></td></tr>"
                        for em, u in state["users"].items()
                    )
                    self._send_html(
                        self._admin_shell(
                            f"""<h1>Staff Users</h1><table><tbody>{rows}</tbody></table>
                            <form method="POST" action="/admin/users/create">
                              <input type="email" name="email" placeholder="Staff Email" />
                              <input type="password" name="password" placeholder="Staff Password" />
                              <input type="text" name="role" placeholder="Assigned Role" />
                              <button type="submit">Create Staff</button>
                            </form>"""
                        )
                    )
                    return

                if parsed.path == "/admin/users/delete":
                    em = qs.get("email", "")
                    state["users"].pop(em, None)
                    self.send_response(302)
                    self.send_header("Location", "/admin/users")
                    self.end_headers()
                    return

                if parsed.path == "/admin/orders":
                    rows = "".join(
                        f"<tr><td>#{o['id']}</td><td>{o['status']}</td>"
                        f"<td><a href='/admin/orders/cancel?id={o['id']}'>Cancel Order</a></td></tr>"
                        for o in state["orders"]
                    )
                    self._send_html(self._admin_shell(f"<h1>Admin Orders</h1><table><tbody>{rows}</tbody></table>"))
                    return

                if parsed.path == "/admin/orders/cancel":
                    oid = qs.get("id", "")
                    state["orders"] = [o for o in state["orders"] if o["id"] != oid]
                    self.send_response(302)
                    self.send_header("Location", "/admin/orders")
                    self.end_headers()
                    return

            self._send_html("<h1>Not Found</h1>", status=404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode("utf-8")))
            parsed = urllib.parse.urlparse(self.path)
            qs = dict(urllib.parse.parse_qsl(parsed.query))

            if parsed.path == "/logout":
                state["logout_clicked"] = True
                self._send_html("<h1>Logged Out</h1>", status=200)
                return

            if parsed.path == "/login":
                em = form.get("email", "")
                pw = form.get("password", "")
                u = state["users"].get(em)
                if u and u["password"] == pw:
                    tok = f"tok_{len(state['sessions']) + 1}"
                    state["sessions"][tok] = em
                    self.send_response(302)
                    self.send_header("Set-Cookie", f"sid={tok}; Path=/")
                    self.send_header("Location", "/admin/products")
                    self.end_headers()
                else:
                    self._send_html("<h1>Invalid Login</h1>", status=401)
                return

            if parsed.path == "/checkout/place":
                oid = str(5000 + len(state["orders"]) + 1)
                state["orders"].append(
                    {
                        "id": oid,
                        "address": form.get("address", ""),
                        "payment": form.get("payment", "cod"),
                        "items": "Wireless Console Pro (x1)",
                        "status": "Pending",
                    }
                )
                self.send_response(302)
                self.send_header("Location", f"/orders/{oid}")
                self.end_headers()
                return

            uname, perms = self._current_user()
            if parsed.path == "/admin/products/create" and "products" in perms:
                nid = str(len(state["products"]) + 10)
                state["products"].append({"id": nid, "name": form.get("name", ""), "price": "299"})
                self.send_response(302)
                self.send_header("Location", "/admin/products")
                self.end_headers()
                return

            if parsed.path == "/admin/products/update" and "products" in perms:
                pid = qs.get("id")
                for p in state["products"]:
                    if p["id"] == pid:
                        p["name"] = form.get("name", p["name"])
                self.send_response(302)
                self.send_header("Location", "/admin/products")
                self.end_headers()
                return

            if parsed.path == "/admin/roles/create" and "roles" in perms:
                state["roles"][form.get("role_name", "")] = [form.get("allowed_module", "products")]
                self.send_response(302)
                self.send_header("Location", "/admin/roles")
                self.end_headers()
                return

            if parsed.path == "/admin/users/create" and "users" in perms:
                state["users"][form.get("email", "")] = {
                    "password": form.get("password", ""),
                    "role": form.get("role", ""),
                }
                self.send_response(302)
                self.send_header("Location", "/admin/users")
                self.end_headers()
                return

            self._send_html("<h1>Forbidden</h1>", status=403)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), FullPlatformHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        base_url = f"http://127.0.0.1:{port}"
        info = init_project(
            tmp_path,
            name="deep-crud-rbac",
            base_url=f"{base_url}/store",
            dashboard_url=f"{base_url}/admin/products",
            env="local",
        )
        pdir = Path(info["projectDir"])
        (pdir / "auth-dashboard.json").write_text(
            json.dumps({"cookies": [{"name": "sid", "value": "adm_tok", "domain": "127.0.0.1", "path": "/"}], "origins": []}),
            encoding="utf-8",
        )
        (pdir / "auth-state.json").write_text(
            json.dumps({"cookies": [{"name": "sid", "value": "cust_tok", "domain": "127.0.0.1", "path": "/"}], "origins": []}),
            encoding="utf-8",
        )

        # 1. Customer Complete Order Lifecycle (`Checkout -> Place Order -> extract {{ORDER_ID}} -> Verify Order Details`)
        (pdir / "plans" / "scenarios.json").write_text(
            json.dumps(
                {
                    "version": 3,
                    "autoSynthesized": False,
                    "scenarios": [
                        {
                            "id": "JOURNEY-FULL-ORDER-001",
                            "title": "Complete Customer Order Lifecycle (COD) & verify Order Details summary",
                            "severity": "CRITICAL",
                            "steps": [
                                {"action": "goto", "url": "/store", "expectStatus": 200},
                                {"action": "click", "target": {"by": "role", "role": "link", "value": "Go To Checkout"}},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Delivery Address"}, "value": "Sana'a Street 14"},
                                {"action": "submit_form"},
                                {"action": "extract_text", "target": "#order-ref", "name": "ORDER_ID", "pattern": "#([0-9]+)"},
                                {"action": "assert_text", "contains": "Wireless Console Pro (x1)"},
                            ],
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        run_dir = create_run_dir(pdir, "run-deep-v3")
        web_res = run_web_suite(pdir, run_dir=run_dir, headless=True, dynamic_expand=False)
        assert web_res["summary"]["statuses"]["PASS"] == 1
        assert len(state["orders"]) == 1
        placed_oid = state["orders"][0]["id"]

        # 2. Admin Full Product CRUD (Create -> Read -> Edit -> Storefront Verify -> Delete with confirm())
        #    + Dynamic RBAC Role & Staff User Provisioning (`verifyRoleWeb`) + Admin Order Cleanup!
        (pdir / "plans" / "cross-surface-scenarios.json").write_text(
            json.dumps(
                {
                    "version": 3,
                    "autoSynthesized": False,
                    "scenarios": [
                        {
                            "id": "XSURF-PROD-CRUD-001",
                            "title": "Full Product CRUD (Create -> Table Read -> Edit -> Storefront Sync -> Delete)",
                            "severity": "CRITICAL",
                            "dashboardSteps": [
                                {"action": "goto", "url": "/admin/products"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Product Name"}, "value": "Item {{RUN_TOKEN}}"},
                                # Even generic CSS `form button[type="submit"]` MUST skip navbar Logout!
                                {"action": "click", "target": {"by": "css", "value": "form button[type='submit']"}},
                                {"action": "assert_table_row", "contains": "Item {{RUN_TOKEN}}", "present": True},
                                {"action": "click_row_action", "rowContains": "Item {{RUN_TOKEN}}", "actionText": "Edit"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Product Name"}, "value": "Edited {{RUN_TOKEN}}"},
                                {"action": "submit_form"},
                                {"action": "assert_table_row", "contains": "Edited {{RUN_TOKEN}}", "present": True},
                            ],
                            "verifyUserWeb": [
                                {"action": "goto", "url": "/store"},
                                {"action": "assert_text", "contains": "Edited {{RUN_TOKEN}}"},
                            ],
                            "cleanupDashboardSteps": [
                                {"action": "goto", "url": "/admin/products"},
                                {"action": "click_row_action", "rowContains": "Edited {{RUN_TOKEN}}", "actionText": "Delete"},
                                {"action": "assert_table_row", "contains": "Edited {{RUN_TOKEN}}", "present": False},
                                {"action": "goto", "url": "/admin/orders"},
                                {"action": "click_row_action", "rowContains": f"#{placed_oid}", "actionText": "Cancel Order"},
                            ],
                        },
                        {
                            "id": "XSURF-RBAC-MATRIX-002",
                            "title": "Provision restricted Role + Staff User -> verify isolated login allowed (200) vs forbidden (403) -> delete both",
                            "severity": "CRITICAL",
                            "dashboardSteps": [
                                {"action": "goto", "url": "/admin/roles"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Role Name"}, "value": "CatalogOnly-{{RUN_TOKEN}}"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Allowed Module"}, "value": "products"},
                                {"action": "submit_form"},
                                {"action": "assert_table_row", "contains": "CatalogOnly-{{RUN_TOKEN}}", "present": True},
                                {"action": "goto", "url": "/admin/users"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Staff Email"}, "value": "staff.{{RUN_TOKEN}}@shop.test"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Staff Password"}, "value": "StaffPass!99"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Assigned Role"}, "value": "CatalogOnly-{{RUN_TOKEN}}"},
                                {"action": "submit_form"},
                                {"action": "assert_table_row", "contains": "staff.{{RUN_TOKEN}}@shop.test", "present": True},
                            ],
                            "verifyRoleWeb": {
                                "roleName": "CatalogOnly-{{RUN_TOKEN}}",
                                "login": {
                                    "url": f"{base_url}/login",
                                    "username": "staff.{{RUN_TOKEN}}@shop.test",
                                    "password": "StaffPass!99",
                                },
                                "steps": [
                                    {"action": "goto", "url": "/admin/products", "expectStatus": 200},
                                    {"action": "assert_text", "contains": "Products CRUD"},
                                    {"action": "goto", "url": "/admin/roles", "expectStatus": [401, 403]},
                                    {"action": "goto", "url": "/admin/users", "expectStatus": [401, 403]},
                                ],
                            },
                            "cleanupDashboardSteps": [
                                {"action": "goto", "url": "/admin/users"},
                                {"action": "click_row_action", "rowContains": "staff.{{RUN_TOKEN}}@shop.test", "actionText": "Delete"},
                                {"action": "assert_table_row", "contains": "staff.{{RUN_TOKEN}}@shop.test", "present": False},
                                {"action": "goto", "url": "/admin/roles"},
                                {"action": "click_row_action", "rowContains": "CatalogOnly-{{RUN_TOKEN}}", "actionText": "Delete"},
                                {"action": "assert_table_row", "contains": "CatalogOnly-{{RUN_TOKEN}}", "present": False},
                            ],
                        },
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        lint = validate_ai_test_plan(pdir)
        assert lint["valid"] is True

        cs_res = run_cross_surface_suite(pdir, run_dir=run_dir, headless=True)
        assert state["logout_clicked"] is False, "Navbar Logout form must NEVER be clicked by scoped submit!"
        assert cs_res["summary"]["statuses"]["FAIL"] == 0
        assert cs_res["summary"]["statuses"]["PASS"] == 2
        # Verify 100% deterministic teardown: synthetic product, order, staff user, and role all cleaned up!
        assert len(state["products"]) == 1
        assert len(state["orders"]) == 0
        assert list(state["users"].keys()) == ["admin@shop.test"]
        assert list(state["roles"].keys()) == ["superadmin"]
    finally:
        srv.shutdown()


def test_windows_emulator_crash_proof_flags_cold_boot_retry_and_apk_auto_enable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cmd = build_emulator_launch_cmd("C:/Sdk/emulator/emulator.exe", "Pixel_7_API_34")
    assert "-no-snapshot-load" in cmd
    assert "-no-snapshot-save" in cmd
    assert "-no-boot-anim" in cmd
    assert "-no-audio" in cmd
    assert "-feature" in cmd and "-Vulkan" in cmd
    assert cmd[cmd.index("-gpu") + 1] == "swiftshader_indirect"

    # Verify apkPath auto-enables `platforms.android.enabled` and survives `plan-status --domains web,cross_surface,android,uiux,api`
    fake_apk = tmp_path / "sample.apk"
    fake_apk.write_bytes(b"PK\x03\x04")
    info = init_project(tmp_path, name="mob-auto", base_url="https://example.com", apk_path=str(fake_apk))
    pdir = Path(info["projectDir"])
    assert load_config(pdir)["platforms"]["android"]["enabled"] is True

    apply_plan_edits(
        pdir,
        summary="Enable full multi-surface domains",
        domains=["web", "cross_surface", "android", "uiux", "api"],
    )
    cfg_after = load_config(pdir)
    assert cfg_after["platforms"]["android"]["enabled"] is True
    assert cfg_after["platforms"]["dashboard"]["enabled"] is True

    # Simulate QEMU crashing early on GPU attempt 1 (`host`), then succeeding cleanly on fallback (`swiftshader_indirect`)
    launched_cmds: list[list[str]] = []
    attempt_counter = {"n": 0}

    class FakePopen:
        def __init__(self, args: list[str], **kwargs: object) -> None:
            launched_cmds.append(list(args))
            attempt_counter["n"] += 1
            self.attempt = attempt_counter["n"]
            self.returncode = 1 if self.attempt == 1 else None

        def poll(self) -> int | None:
            return 1 if self.attempt == 1 else None

        def terminate(self) -> None:
            return

    monkeypatch.setattr("qa_agent.engines.android_apk.find_adb", lambda: "adb")
    monkeypatch.setattr("qa_agent.engines.android_apk.find_emulator", lambda: "emulator.exe")
    monkeypatch.setattr("qa_agent.engines.android_apk.list_avds", lambda: ["Test_AVD"])
    monkeypatch.setattr(
        "qa_agent.engines.android_apk.list_connected_devices",
        lambda: ["emulator-5554"] if attempt_counter["n"] >= 2 else [],
    )
    monkeypatch.setattr("qa_agent.engines.android_apk._is_emulator_responsive", lambda adb, ser: True)
    monkeypatch.setattr(
        "qa_agent.engines.android_apk.subprocess.run",
        lambda *a, **kw: subprocess.CompletedProcess(args=a[0], returncode=0, stdout="package:/system/framework/framework-res.apk\n", stderr=""),
    )
    monkeypatch.setattr("qa_agent.engines.android_apk.subprocess.Popen", FakePopen)
    monkeypatch.setattr("qa_agent.engines.android_apk.time.sleep", lambda _s: None)

    serial = ensure_android_device(avd_name="Test_AVD", gpu_mode="host", boot_timeout_sec=90)
    assert serial == "emulator-5554"
    assert len(launched_cmds) == 2
    assert launched_cmds[0][launched_cmds[0].index("-gpu") + 1] == "host"
    assert launched_cmds[1][launched_cmds[1].index("-gpu") + 1] == "swiftshader_indirect"


def test_product_sense_ux_scent_mixed_language_leak_and_arabic_proclitic_accuracy(tmp_path: Path) -> None:
    # 1. Arabic proclitics ('والمنتجات', 'والصوتيات', 'وملحقات', 'والضمان', 'للمنتجات') + 'JIE JIE' brand repeat -> 0 false positives!
    clean_ar_catalog = [
        "الأقسام والمنتجات",
        "السماعات والصوتيات وملحقات الكمبيوتر والضمان الشامل للمنتجات",
        "سماعة JIE JIE الاحترافية مع يد DualSense 825GB",
    ]
    fp_hits = analyze_text_blocks(clean_ar_catalog, target="https://shop.example.com/ar", lang="ar")
    assert fp_hits == [], f"Unexpected false positives on valid Arabic proclitics/brands: {[f.to_dict() for f in fp_hits]}"

    # 2. Mobile/App Arabic Order Details screen with:
    #    (a) Bare raw Order ID ('#10482') without contextual paragraph or merged product summary -> UX-SCENT FAIL
    #    (b) Untranslated English product name rendered inside Arabic screen -> L10N FAIL
    bad_mobile_order_details = [
        "تفاصيل الطلب",
        "#10482",
        "قيد المراجعة",
        "6,000 ر.ي",
        "2026-12-30",
    ]
    scent_only_hits = analyze_text_blocks(
        bad_mobile_order_details,
        target="OrderDetailsScreen",
        lang="auto",
        id_prefix="MOB-COPY",
    )
    assert any("UX-SCENT" in f.id and "raw Order ID" in f.title for f in scent_only_hits)

    mixed_lang_order_details = [
        "تفاصيل الطلب",
        "رقم الطلب #10482 — تم الطلب بتاريخ اليوم",
        "S10 Digital Gamepad Controller with Built-in Screen 520 Classic Games",
        "الإجمالي",
        "6,000 ر.ي",
    ]
    l10n_hits = analyze_text_blocks(
        mixed_lang_order_details,
        target="OrderDetailsScreen",
        lang="auto",
        id_prefix="MOB-COPY",
    )
    assert any("L10N" in f.id and "Untranslated English" in f.title for f in l10n_hits)

    # 3. Well-designed Arabic Order Details screen (contextual paragraph + localized merged product summary) -> 0 issues!
    good_mobile_order_details = [
        "تفاصيل الطلب",
        "رقم الطلب #10482 — تم استلام طلبك وجارٍ التجهيز",
        "جهاز ألعاب محمول S10 + يد تحكم لاسلكية Sony PS5 (منتجان)",
        "6,000 ر.ي",
    ]
    clean_order_hits = analyze_text_blocks(good_mobile_order_details, target="OrderDetailsScreen", lang="auto")
    assert clean_order_hits == []

    # 4. Web DOM Order List card check in `uiux_a11y.py` catching bare-ID order cards
    class OrderDomHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            html = """<!doctype html><html lang="ar" dir="rtl"><head>
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>طلباتي</title></head><body><main>
            <h1>طلباتي</h1>
            <div class="order-card">
              <span>#90812</span>
              <span>قيد المراجعة</span>
              <span>12,000 ر.ي</span>
            </div>
            </main></body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))

    srv = ThreadingHTTPServer(("127.0.0.1", 0), OrderDomHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        info = init_project(tmp_path, name="order-ux-dom", base_url=f"http://127.0.0.1:{port}/ar/orders", env="local")
        pdir = Path(info["projectDir"])
        res = run_uiux_a11y_audit(pdir, run_dir=create_run_dir(pdir, "run-order-ux"), viewport_names=["mobile"], headless=True)
        titles = " | ".join(f["title"] for f in res["findings"])
        assert "Low UX information scent" in titles
    finally:
        srv.shutdown()
