"""Ephemeral local HTTP fixture server for zero-network end-to-end engine tests."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterator
from urllib.parse import parse_qs

import pytest


HOME_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Fixture App Home</title>
</head>
<body style="background:#ffffff;color:#111111;font-size:16px;">
  <header><nav><a href="/about">About</a> <a href="/defects">Defects</a></nav></header>
  <main>
    <h1>Welcome to Fixture App</h1>
    <form action="/submit" method="POST">
      <label for="email">Email</label>
      <input id="email" name="email" type="email" required />
      <button type="submit" style="min-width:48px;min-height:48px;">Sign Up</button>
    </form>
  </main>
</body>
</html>"""

ABOUT_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>About Fixture</title>
</head>
<body style="background:#ffffff;color:#111111;font-size:16px;">
  <main><h1>About Us</h1><p>Deterministic test fixture page.</p></main>
</body>
</html>"""

DEFECTS_HTML = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Intentional Defects</title></head>
<body style="background:#ffffff;margin:0;">
  <div style="width:1600px;color:#dddddd;background:#ffffff;font-size:10px;">Low contrast wide text</div>
  <input type="text" name="unlabeled_field" />
  <button></button>
</body>
</html>"""

UX_TRAPS_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>UX Traps & Typos</title>
</head>
<body style="background:#ffffff;color:#111111;font-size:16px;">
  <h1>Welcom to teh Checkuot</h1>
  <p>Please enter your pasword to recieve the the order. auth.checkout.cta {{user_name}}</p>
  <div style="width:60px;overflow:hidden;white-space:nowrap;">This very long text label is clipped and truncated visually</div>
  <div style="position:relative;height:60px;">
    <button style="position:absolute;left:10px;top:10px;width:120px;height:48px;">Confirm</button>
    <button style="position:absolute;left:20px;top:15px;width:120px;height:48px;">Cancel</button>
  </div>
</body>
</html>"""

DYNAMIC_START_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Dynamic Start</title></head>
<body style="background:#ffffff;color:#111111;">
  <h1>Dynamic Flow</h1>
  <button id="reveal-btn" onclick="document.getElementById('hidden-nav').innerHTML='<a href=\\'/hidden-page\\'>Secret Step</a>'">Reveal Next</button>
  <div id="hidden-nav"></div>
</body>
</html>"""

HIDDEN_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Hidden Discovered Page</title></head>
<body style="background:#ffffff;color:#111111;">
  <h1>Secret Step</h1>
  <p>Lorem ipsum dolor sit amet — your pasword was submited!</p>
</body>
</html>"""

WCAG_SHADOW_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, user-scalable=no">
  <title>WCAG 2.2 & Shadow DOM Traps</title>
</head>
<body style="background:#ffffff;color:#111111;font-size:16px;">
  <h1>Primary Title</h1>
  <h4>Skipped Heading Level</h4>
  <div aria-labelledby="missing-dom-id">Broken ARIA Ref</div>
  <div aria-hidden="true"><button style="min-width:48px;min-height:48px;">Hidden Focus Trap</button></div>
  <button tabindex="5" style="min-width:48px;min-height:48px;">Positive Tabindex</button>
  <div id="shadow-host">
    <template shadowrootmode="open">
      <input type="text" placeholder="Unlabeled Shadow Input" style="width:120px;height:32px;" />
    </template>
  </div>
</body>
</html>"""

_STORE_STATE: dict[str, object] = {
    "banner_enabled": False,
    "products": [{"name": "Starter Plan", "status": "Published"}],
}


def _render_store_html() -> str:
    banner = '<div id="promo-banner">FLASH SALE LIVE</div>' if _STORE_STATE["banner_enabled"] else ""
    items = "".join(
        f"<li>{p['name']}</li>"
        for p in _STORE_STATE["products"]  # type: ignore[index]
        if p.get("status") == "Published"
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Customer Storefront</title></head>
<body style="background:#ffffff;color:#111111;font-size:16px;">
  {banner}
  <h1>Store Catalog</h1>
  <ul id="catalog-list">{items}</ul>
</body>
</html>"""


def _render_admin_dashboard_html() -> str:
    checked_str = "true" if _STORE_STATE["banner_enabled"] else "false"
    rows = "".join(
        f"<tr role='row'><td>{p['name']}</td><td>{p['status']}</td>"
        f"<td><button type='button' onclick=\"deleteItem('{p['name']}')\">Delete {p['name']}</button></td></tr>"
        for p in _STORE_STATE["products"]  # type: ignore[index]
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Merchant Admin Dashboard</title></head>
<body style="background:#f8fafc;color:#0f172a;font-size:15px;">
  <h1>Merchant Control Center</h1>
  <div role="tablist">
    <button role="tab" aria-selected="true" onclick="showTab('overview')" id="tab-overview">Overview</button>
    <button role="tab" aria-selected="false" onclick="showTab('catalog')" id="tab-catalog">Catalog &amp; Settings</button>
  </div>
  <div id="toast-box" role="status" style="display:none;"></div>

  <section id="panel-overview">
    <h2>Revenue KPIs</h2>
    <canvas id="kpi-chart" width="300" height="120"></canvas>
  </section>

  <section id="panel-catalog" style="display:none;">
    <h2>Catalog Management</h2>
    <button role="switch" id="banner-switch" aria-label="Promo Banner" aria-checked="{checked_str}" onclick="toggleBanner()">Promo Banner</button>

    <form id="product-form" onsubmit="saveProduct(event)">
      <label for="prod-name">Product Name</label>
      <input id="prod-name" name="product_name" type="text" required />

      <button type="button" role="combobox" aria-label="Publish Status" id="status-combo" onclick="document.getElementById('status-Menu').style.display='block'">Draft</button>
      <div id="status-Menu" role="listbox" style="display:none;">
        <div role="option" onclick="pickStatus('Published')">Published</div>
        <div role="option" onclick="pickStatus('Draft')">Draft</div>
      </div>

      <button type="submit">Save Product</button>
    </form>

    <table role="grid">
      <thead><tr><th role="columnheader">Name</th><th role="columnheader">Status</th><th role="columnheader">Actions</th></tr></thead>
      <tbody id="grid-body">{rows}</tbody>
    </table>
  </section>

  <script>
    let chosenStatus = 'Draft';
    function showTab(which) {{
      document.getElementById('panel-overview').style.display = which === 'overview' ? 'block' : 'none';
      document.getElementById('panel-catalog').style.display = which === 'catalog' ? 'block' : 'none';
      document.getElementById('tab-overview').setAttribute('aria-selected', which === 'overview' ? 'true' : 'false');
      document.getElementById('tab-catalog').setAttribute('aria-selected', which === 'catalog' ? 'true' : 'false');
    }}
    function pickStatus(st) {{
      chosenStatus = st;
      document.getElementById('status-combo').innerText = st;
      document.getElementById('status-Menu').style.display = 'none';
    }}
    function showToast(msg) {{
      const t = document.getElementById('toast-box');
      t.innerText = msg;
      t.style.display = 'block';
    }}
    async function toggleBanner() {{
      const btn = document.getElementById('banner-switch');
      const next = btn.getAttribute('aria-checked') !== 'true';
      await fetch('/admin/api/mutate', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ op: 'set_banner', enabled: next }})
      }});
      btn.setAttribute('aria-checked', next ? 'true' : 'false');
      showToast('Changes saved');
    }}
    async function saveProduct(ev) {{
      ev.preventDefault();
      const name = document.getElementById('prod-name').value;
      await fetch('/admin/api/mutate', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ op: 'create_product', name, status: chosenStatus }})
      }});
      const tr = document.createElement('tr');
      tr.setAttribute('role', 'row');
      tr.innerHTML = '<td>' + name + '</td><td>' + chosenStatus + '</td><td><button type="button" onclick="deleteItem(\\'' + name + '\\')">Delete ' + name + '</button></td>';
      document.getElementById('grid-body').appendChild(tr);
      showToast('Changes saved');
    }}
    async function deleteItem(name) {{
      await fetch('/admin/api/mutate', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ op: 'delete_product', name }})
      }});
      Array.from(document.querySelectorAll('#grid-body tr')).forEach(r => {{
        if (r.innerText.includes(name)) r.remove();
      }});
      showToast('Deleted item');
    }}
  </script>
</body>
</html>"""


class _FixtureHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/", "/index.html"):
            self._send(200, HOME_HTML, "text/html; charset=utf-8", secure_headers=True)
        elif self.path == "/about":
            self._send(200, ABOUT_HTML, "text/html; charset=utf-8", secure_headers=True)
        elif self.path == "/defects":
            self._send(200, DEFECTS_HTML, "text/html; charset=utf-8", secure_headers=False)
        elif self.path == "/ux-traps":
            self._send(200, UX_TRAPS_HTML, "text/html; charset=utf-8", secure_headers=False)
        elif self.path == "/dynamic-start":
            self._send(200, DYNAMIC_START_HTML, "text/html; charset=utf-8", secure_headers=False)
        elif self.path == "/hidden-page":
            self._send(200, HIDDEN_PAGE_HTML, "text/html; charset=utf-8", secure_headers=False)
        elif self.path == "/wcag-shadow":
            self._send(200, WCAG_SHADOW_HTML, "text/html; charset=utf-8", secure_headers=True)
        elif self.path == "/store":
            self._send(200, _render_store_html(), "text/html; charset=utf-8", secure_headers=True)
        elif self.path == "/admin":
            self._send(200, _render_admin_dashboard_html(), "text/html; charset=utf-8", secure_headers=False)
        elif self.path == "/protected-dashboard":
            auth_hdr = self.headers.get("Authorization", "")
            cookie_hdr = self.headers.get("Cookie", "")
            is_authed = (auth_hdr == "Bearer secret-dash-token-999") or ("dash_session=valid-admin-cookie" in cookie_hdr)
            if is_authed:
                html_body = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Unlocked Executive Dashboard</title></head>
                <body><h1>Unlocked Executive Dashboard</h1>
                <table role="grid"><thead><tr><th role="columnheader">Metric</th><th role="columnheader">Value</th></tr></thead>
                <tbody><tr role="row"><td>MRR</td><td>$42,000</td></tr></tbody></table></body></html>"""
                self._send(200, html_body, "text/html; charset=utf-8", secure_headers=True)
            else:
                login_html = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Admin Sign In</title></head>
                <body><h1>Sign In Required</h1>
                <form action="/auth/login" method="POST">
                  <label for="em">Email</label><input id="em" type="email" name="email" required />
                  <label for="pw">Password</label><input id="pw" type="password" name="password" required />
                  <button type="submit">Sign In</button>
                </form></body></html>"""
                self._send(200, login_html, "text/html; charset=utf-8", secure_headers=True)
        elif self.path == "/api/mobile-feed":
            feed = {
                "bannerEnabled": _STORE_STATE["banner_enabled"],
                "publishedProducts": [
                    p["name"] for p in _STORE_STATE["products"] if p.get("status") == "Published"  # type: ignore[index]
                ],
            }
            self._send(200, json.dumps(feed), "application/json", secure_headers=True)
        elif self.path == "/api/reflected-cors":
            origin = self.headers.get("Origin", "")
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/health":
            self._send(200, json.dumps({"status": "ok", "service": "fixture"}), "application/json", secure_headers=True)
        elif self.path == "/api/profile/101":
            auth = self.headers.get("Authorization", "")
            if auth == "Bearer token-user-a":
                self._send(200, json.dumps({"id": 101, "owner": "userA"}), "application/json", secure_headers=True)
            elif auth == "Bearer token-user-b":
                self._send(403, json.dumps({"error": "forbidden"}), "application/json", secure_headers=True)
            else:
                self._send(401, json.dumps({"error": "unauthorized"}), "application/json", secure_headers=True)
        elif self.path == "/api/insecure-cors":
            body = json.dumps({"leak": "Traceback (most recent call last): ValueError"}).encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Set-Cookie", "sid=abc123; Path=/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self._send(404, "Not Found", "text/plain", secure_headers=True)

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/auth/login":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            form = parse_qs(raw)
            email = (form.get("email") or [""])[0]
            pw = (form.get("password") or [""])[0]
            if email == "admin@acme.test" and pw == "SuperSecret123!":
                self.send_response(302)
                self.send_header("Location", "/protected-dashboard")
                self.send_header("Set-Cookie", "dash_session=valid-admin-cookie; Path=/; HttpOnly; SameSite=Lax")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._send(401, "Invalid credentials", "text/plain", secure_headers=True)
        elif self.path == "/admin/api/mutate":
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length).decode("utf-8", errors="replace") or "{}")
            op = payload.get("op")
            prods: list[dict[str, str]] = _STORE_STATE["products"]  # type: ignore[assignment]
            if op == "set_banner":
                _STORE_STATE["banner_enabled"] = bool(payload.get("enabled"))
            elif op == "create_product":
                prods.append({"name": str(payload.get("name", "")), "status": str(payload.get("status", "Published"))})
            elif op == "delete_product":
                target_name = str(payload.get("name", ""))
                _STORE_STATE["products"] = [p for p in prods if p.get("name") != target_name]
            self._send(200, json.dumps({"ok": True, "state": _STORE_STATE}), "application/json", secure_headers=False)
        elif self.path == "/graphql":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
            query = str(payload.get("query") or "")
            if "__schema" in query:
                resp = {"data": {"__schema": {"queryType": {"name": "Query"}}}}
            else:
                resp = {"data": {"viewer": {"id": "u-1", "role": "member"}}}
            self._send(200, json.dumps(resp), "application/json", secure_headers=True)
        else:
            self._send(404, "Not Found", "text/plain", secure_headers=True)

    def _send(self, code: int, text: str, ctype: str, *, secure_headers: bool) -> None:
        raw = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if secure_headers:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'")
            self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture(scope="session")
def fixture_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
