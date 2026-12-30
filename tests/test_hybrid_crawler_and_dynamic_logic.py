"""End-to-end tests for v2.3.0 Hybrid Crawler (Code + Sitemap + Dropdown + Modal Probing),
Git New-Feature Radar, and 2-Wave State-Gated Dynamic Logic Engine.
"""

from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from qa_agent.core.project import create_run_dir, init_project
from qa_agent.engines.web_discovery import discover_project
from qa_agent.engines.web_runner import run_web_suite


def test_hybrid_crawler_discovers_code_routes_sitemap_dropdowns_modals_git_radar_and_state_gated_logic(
    tmp_path: Path,
) -> None:
    # 1. Create a local backend repo with git history + uncommitted feature edits + unlinked route
    repo = tmp_path / "shop_repo"
    (repo / "routes").mkdir(parents=True)
    (repo / "app" / "Services").mkdir(parents=True)
    (repo / "resources" / "js" / "Pages").mkdir(parents=True)

    (repo / "routes" / "web.php").write_text(
        """<?php
use Illuminate\\Support\\Facades\\Route;

Route::prefix('{locale}')->group(function () {
    Route::get('/customer/returns', 'ReturnController@index');
    Route::get('/vouchers', 'VoucherController@index');
    Route::get('/checkout', 'CheckoutController@index');
});
""",
        encoding="utf-8",
    )
    (repo / "app" / "Services" / "VoucherService.php").write_text("<?php class VoucherService {}\n", encoding="utf-8")

    subprocess.run(["git", "init"], cwd=repo, capture_output=True, check=False)
    subprocess.run(["git", "config", "user.email", "qa@example.com"], cwd=repo, capture_output=True, check=False)
    subprocess.run(["git", "config", "user.name", "QA Bot"], cwd=repo, capture_output=True, check=False)
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True, check=False)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, capture_output=True, check=False)

    # Modify VoucherService + add VouchersPage.vue so Git Change Radar flags `/vouchers` as priority!
    (repo / "app" / "Services" / "VoucherService.php").write_text(
        "<?php class VoucherService { public function apply() {} }\n", encoding="utf-8"
    )
    (repo / "resources" / "js" / "Pages" / "VouchersPage.vue").write_text("<template><div/></template>\n", encoding="utf-8")

    # 2. Spin up a local SPA/SSR server testing:
    #    - `/sitemap.xml` -> reveals `/ar/orphan-promo`
    #    - `/{locale}/customer/returns` -> only reachable via code route seeding!
    #    - `/ar/orders` -> hidden inside collapsed `header button[aria-haspopup='menu']` until clicked!
    #    - `/ar/vouchers` -> 0 inline forms; clicking `+ Add Voucher` opens `[role='dialog']` with `Voucher Code` input!
    #    - `/ar/checkout` -> state-gated! Redirects to `/ar/cart` unless `cart_has_item=1` cookie was set during E2E journey!
    class SmartAppHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def _send_html(self, html: str, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            body = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            host = f"http://127.0.0.1:{self.server.server_address[1]}"
            cookies = self.headers.get("Cookie", "")

            if self.path == "/sitemap.xml":
                xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>{host}/ar/orphan-promo</loc></url>
</urlset>"""
                self.send_response(200)
                self.send_header("Content-Type", "application/xml")
                self.end_headers()
                self.wfile.write(xml.encode("utf-8"))
                return

            if self.path in ("/", ""):
                self.send_response(302)
                self.send_header("Location", "/ar")
                self.end_headers()
                return

            if self.path == "/ar":
                self._send_html(
                    """<html lang="ar"><body>
                    <header>
                      <a href="/ar/vouchers">Vouchers</a>
                      <a href="/ar/cart">Cart</a>
                      <button type="button" aria-haspopup="menu" aria-expanded="false"
                        onclick="document.getElementById('acct-menu').style.display='block'">Account Menu</button>
                      <div id="acct-menu" style="display:none">
                        <a href="/ar/orders">My Orders</a>
                      </div>
                    </header>
                    <main>
                      <h1>Smart Gadget Store</h1>
                      <button type="button" id="add-btn"
                        onclick="document.cookie='cart_has_item=1; path=/'; document.getElementById('co-slot').innerHTML='<a href=\\'/ar/checkout\\'>Proceed To Checkout</a>';">
                        Add Gadget To Cart
                      </button>
                      <div id="co-slot"></div>
                    </main>
                    </body></html>"""
                )
                return

            if self.path == "/ar/vouchers":
                self._send_html(
                    """<html><body><main>
                    <h1>My Vouchers</h1>
                    <button type="button" onclick="document.getElementById('v-modal').style.display='block'">+ Add Voucher</button>
                    <div id="v-modal" role="dialog" aria-modal="true" style="display:none; width:320px; height:220px;">
                      <h2>Redeem New Voucher</h2>
                      <input type="text" placeholder="Voucher Code" />
                      <button type="button">Apply Voucher</button>
                    </div>
                    </main></body></html>"""
                )
                return

            if self.path == "/ar/orphan-promo":
                self._send_html("<html><body><main><h1>Hidden Sitemap Flash Promo</h1></main></body></html>")
                return

            if self.path == "/ar/customer/returns":
                self._send_html("<html><body><main><h1>Code-Seeded Returns Center</h1></main></body></html>")
                return

            if self.path == "/ar/orders":
                self._send_html("<html><body><main><h1>Dropdown-Revealed Orders Page</h1></main></body></html>")
                return

            if self.path == "/ar/cart":
                self._send_html("<html><body><main><h1>Your Cart</h1></main></body></html>")
                return

            if self.path == "/ar/add-to-cart":
                # Sets stateful cart cookie and reveals the link to `/ar/checkout`!
                self._send_html(
                    """<html><body><main>
                    <h1>Item Added To Cart</h1>
                    <a href="/ar/checkout">Proceed To Checkout</a>
                    </main></body></html>""",
                    extra_headers={"Set-Cookie": "cart_has_item=1; Path=/"},
                )
                return

            if self.path == "/ar/checkout":
                if "cart_has_item=1" not in cookies:
                    self.send_response(302)
                    self.send_header("Location", "/ar/cart")
                    self.end_headers()
                    return
                self._send_html(
                    """<html><body><main>
                    <h1>Secure Checkout</h1>
                    <form onsubmit="event.preventDefault(); document.getElementById('cpn-msg').textContent='Invalid coupon';">
                      <input type="text" placeholder="Discount Coupon" required />
                      <input type="text" placeholder="Delivery Notes" />
                      <button type="submit">Apply Coupon</button>
                    </form>
                    <div id="cpn-msg"></div>
                    </main></body></html>"""
                )
                return

            self._send_html("<html><body><h1>Not Found</h1></body></html>", status=404)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), SmartAppHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        base_url = f"http://127.0.0.1:{port}"
        info = init_project(tmp_path, name="hybrid-crawl", base_url=base_url, repo_path=str(repo), env="local")
        pdir = Path(info["projectDir"])

        # A. Verify Hybrid Discovery (Code route seeding + Sitemap + Dropdown probing + Modal probing + Git Radar)
        disc = discover_project(pdir, max_pages=15, headless=True)
        discovered_paths = {p["path"] for p in disc["pages"]}

        assert "/ar/orphan-promo" in discovered_paths, f"Missed sitemap route: {discovered_paths}"
        assert "/ar/customer/returns" in discovered_paths, f"Missed code-seeded locale route: {discovered_paths}"
        assert "/ar/orders" in discovered_paths, f"Missed header dropdown-revealed route: {discovered_paths}"
        assert "/ar/vouchers" in discovered_paths

        brief_md = (pdir / "discovery" / "ai-architect-brief.md").read_text(encoding="utf-8")
        assert "Git New-Feature & Changed-Logic Radar" in brief_md
        assert "VoucherService.php" in brief_md
        assert "+ Add Voucher" in brief_md
        assert "Voucher Code" in brief_md
        assert "State-Gated Routes" in brief_md
        assert "/ar/checkout" in brief_md

        # B. Verify 2-Wave Adaptive Dynamic Logic on State-Gated `/ar/checkout`
        # Wave 1: Journey adds item to cart -> reveals `/ar/checkout` -> Phase 2 automatically probes `/ar/checkout` form
        #         with warm `cart_has_item=1` cookie AND writes `dynamic-wave-brief.md`!
        (pdir / "plans" / "scenarios.json").write_text(
            json.dumps(
                {
                    "version": 3,
                    "autoSynthesized": False,
                    "scenarios": [
                        {
                            "id": "JOURNEY-CART-001",
                            "title": "Add item to cart to unlock stateful checkout flow",
                            "severity": "HIGH",
                            "steps": [
                                {"action": "goto", "url": "/ar"},
                                {"action": "click", "target": {"by": "css", "value": "#add-btn"}},
                                {"action": "assert_text", "contains": "Proceed To Checkout"},
                            ],
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        run_dir = create_run_dir(pdir, "run-two-wave")
        wave1 = run_web_suite(pdir, run_dir=run_dir, headless=True, dynamic_expand=True)
        w1_ids = {f["id"]: f for f in wave1["findings"]}
        assert w1_ids["JOURNEY-CART-001"]["status"] == "PASS"
        assert any(fid.startswith("DYN-WEB-") for fid in w1_ids)
        assert any(fid.startswith("DYN-LOGIC-FORM-") and w1_ids[fid]["status"] == "PASS" for fid in w1_ids)

        dyn_brief = Path(wave1["meta"]["dynamicWaveBriefPath"])
        assert dyn_brief.exists()
        dyn_text = dyn_brief.read_text(encoding="utf-8")
        assert "/ar/checkout" in dyn_text
        assert "Discount Coupon" in dyn_text

        # Wave 2: AI reads the tiny `dynamic-wave-brief.md`, authors a targeted Checkout Coupon validation test,
        #         and appends results into the exact same `run_dir/web-results.json`!
        wave2_file = run_dir / "wave2-scenarios.json"
        wave2_file.write_text(
            json.dumps(
                {
                    "version": 3,
                    "scenarios": [
                        {
                            "id": "WAVE2-CHECKOUT-COUPON-001",
                            "title": "Add item & verify invalid checkout coupon shows validation feedback",
                            "severity": "HIGH",
                            "steps": [
                                {"action": "goto", "url": "/ar/add-to-cart"},
                                {"action": "goto", "url": "/ar/checkout"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Discount Coupon"}, "value": "EXPIRED99"},
                                {"action": "click", "target": {"by": "role", "role": "button", "value": "Apply Coupon"}},
                                {"action": "assert_text", "contains": "Invalid coupon"},
                            ],
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        wave2 = run_web_suite(
            pdir,
            run_dir=run_dir,
            headless=True,
            dynamic_expand=False,
            scenarios_override_file=wave2_file,
            append_results=True,
        )
        merged_ids = {f["id"]: f for f in wave2["findings"]}
        assert "JOURNEY-CART-001" in merged_ids
        assert merged_ids["WAVE2-CHECKOUT-COUPON-001"]["status"] == "PASS"
    finally:
        srv.shutdown()
