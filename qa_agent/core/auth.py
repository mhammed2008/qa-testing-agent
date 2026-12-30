"""Unified 3-Mode Authentication Manager for User Views & Complex Dashboards.

Supports all three authentication workflows requested by users:
  1. `browser`     — User signs in themselves in a live headed Chromium window (2FA/SSO/Passkey safe)
                     with an injected `[Save QA Session & Continue]` floating pill (zero terminal stdin needed).
  2. `token`       — User supplies a Bearer Token, custom HTTP Header, Cookie, or localStorage token
                     (either direct value stored in gitignored `.auth-secrets.json` or `${ENV_VAR}` reference).
  3. `credentials` — User supplies test login data (email/username + password or `${ENV_VAR}`s) and
                     Playwright logs in automatically and persists `auth-state.json` / `auth-dashboard.json`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from qa_agent.core.models import utc_now_iso
from qa_agent.core.project import load_config
from qa_agent.core.surfaces import is_dashboard_url

SECRETS_FILENAME = ".auth-secrets.json"

BROWSER_SAVE_BANNER_JS = r"""
(() => {
  const mount = () => {
    if (!document.body || document.getElementById('__qa_auth_banner')) return;
    const bar = document.createElement('div');
    bar.id = '__qa_auth_banner';
    Object.assign(bar.style, {
      position: 'fixed', bottom: '16px', right: '16px', zIndex: '2147483647',
      background: '#0f172a', color: '#f8fafc', padding: '10px 14px',
      borderRadius: '10px', boxShadow: '0 8px 24px rgba(0,0,0,.35)',
      font: '600 13px/1.4 system-ui,sans-serif', display: 'flex',
      gap: '10px', alignItems: 'center', border: '1px solid #38bdf8'
    });
    const lbl = document.createElement('span');
    lbl.textContent = 'QA Sign-In Active: Log in normally, then click ->';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = 'Save QA Session & Continue';
    Object.assign(btn.style, {
      background: '#16a34a', color: '#fff', border: 'none',
      padding: '6px 12px', borderRadius: '6px',
      font: '700 12px system-ui,sans-serif', cursor: 'pointer'
    });
    btn.addEventListener('click', () => {
      window.__qaAuthDone = true;
      try { localStorage.setItem('__qa_auth_done_signal', '1'); } catch (e) {}
      btn.textContent = 'Saved! Closing...';
    });
    bar.appendChild(lbl);
    bar.appendChild(btn);
    document.body.appendChild(bar);
  };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mount);
  } else {
    mount();
  }
  setInterval(mount, 800);
})();
"""


def _expand_env(raw: str) -> str:
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: os.environ.get(m.group(1), ""), str(raw or ""))


def _mask_secret(val: str) -> str:
    if not val:
        return ""
    if val.startswith("${") and val.endswith("}"):
        return val
    if len(val) <= 6:
        return "***"
    return f"{val[:3]}***{val[-2:]}"


def _secrets_path(project_dir: Path) -> Path:
    return project_dir / SECRETS_FILENAME


def _ensure_gitignore(project_dir: Path) -> None:
    gi = project_dir / ".gitignore"
    required = ("auth-*.json", "auth-state.json", ".auth-secrets.json", "runs/*/traces/")
    existing = gi.read_text(encoding="utf-8") if gi.exists() else ""
    lines = existing.splitlines()
    changed = False
    for rule in required:
        if rule not in lines:
            lines.append(rule)
            changed = True
    if changed or not gi.exists():
        gi.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def load_auth_secrets(project_dir: Path) -> dict[str, Any]:
    p = _secrets_path(project_dir)
    if not p.exists():
        return {"surfaces": {}}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"surfaces": {}}


def _save_auth_secrets(project_dir: Path, data: dict[str, Any]) -> None:
    _ensure_gitignore(project_dir)
    _secrets_path(project_dir).write_text(json.dumps(data, indent=2), encoding="utf-8")


def state_filename_for_surface(cfg: dict[str, Any], surface: str) -> str:
    auth_cfg = cfg.get("auth", {})
    if surface == "dashboard":
        return str(auth_cfg.get("dashboardStorageStatePath", "auth-dashboard.json"))
    return str(auth_cfg.get("storageStatePath", "auth-state.json"))


def url_for_surface(cfg: dict[str, Any], surface: str, override_url: str = "") -> str:
    if override_url:
        return override_url
    if surface == "dashboard":
        return str(cfg.get("dashboardUrl") or cfg.get("baseUrl") or "").strip()
    return str(cfg.get("baseUrl") or cfg.get("dashboardUrl") or "").strip()


def has_active_auth(project_dir: Path, cfg: dict[str, Any], surface: str = "user") -> bool:
    """Return True if a saved storageState file OR configured token/header/cookie exists for surface."""
    state_path = project_dir / state_filename_for_surface(cfg, surface)
    if state_path.exists() and state_path.stat().st_size > 10:
        return True
    sec = load_auth_secrets(project_dir).get("surfaces", {}).get(surface, {})
    if sec.get("headers") or sec.get("cookies") or sec.get("localStorage"):
        return True
    return False


def compute_auth_fingerprint(project_dir: Path, cfg: dict[str, Any]) -> str:
    """Return a short deterministic SHA-256 hash of active surface auth states so stale discovery is detected."""
    parts: list[str] = []
    sec = load_auth_secrets(project_dir).get("surfaces", {})
    for surf in ("user", "dashboard"):
        spath = project_dir / state_filename_for_surface(cfg, surf)
        if spath.exists():
            st = spath.stat()
            parts.append(f"{surf}:file:{st.st_size}:{int(st.st_mtime)}")
        else:
            parts.append(f"{surf}:nofile")
        smeta = sec.get(surf, {})
        parts.append(
            f"{surf}:role={smeta.get('detectedRole', '')}:hdrs={sorted((smeta.get('headers') or {}).keys())}:"
            f"cookies={sorted(c.get('name', '') for c in (smeta.get('cookies') or []))}:"
            f"ls={sorted((smeta.get('localStorage') or {}).keys())}"
        )
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _check_stale_discovery(project_dir: Path, cfg: dict[str, Any]) -> bool:
    """Return True if discovery-index.json exists and was captured under a different auth state."""
    disc_p = project_dir / "discovery" / "discovery-index.json"
    if not disc_p.exists():
        return False
    try:
        disc = json.loads(disc_p.read_text(encoding="utf-8"))
    except Exception:
        return False
    prev_fp = str(disc.get("authFingerprint") or "")
    return bool(prev_fp) and prev_fp != compute_auth_fingerprint(project_dir, cfg)


def verify_surface_session_role(
    project_dir: Path,
    cfg: dict[str, Any],
    *,
    surface: str = "user",
    timeout_ms: int = 8000,
) -> dict[str, Any]:
    """Probe the saved session to detect whether it holds an Admin/Operator role vs. Customer/User role vs. Guest.

    Catches Admin vs. Customer session confusion immediately (e.g. a Customer session saved into `dashboard`,
    or an Admin session saved into `user` polluting storefront discovery with admin-only widgets).
    """
    base_url = str(cfg.get("baseUrl") or "").strip()
    dashboard_url = str(cfg.get("dashboardUrl") or "").strip()
    if not has_active_auth(project_dir, cfg, surface=surface):
        return {"detectedRole": "anonymous", "roleMismatch": False, "roleWarning": ""}
    if not dashboard_url and not base_url:
        return {"detectedRole": "authenticated_session", "roleMismatch": False, "roleWarning": ""}

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"detectedRole": "authenticated_session", "roleMismatch": False, "roleWarning": ""}

    can_access_dashboard = False
    dash_probe_url = ""
    dash_status = 0
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx_kwargs = build_authenticated_context_kwargs(
                project_dir, cfg, surface=surface, bypass_role_quarantine=True
            )
            context = browser.new_context(**ctx_kwargs)
            prepare_authenticated_context(context, project_dir, cfg, surface=surface, bypass_role_quarantine=True)
            page = context.new_page()

            if dashboard_url:
                resp = page.goto(dashboard_url, wait_until="domcontentloaded", timeout=timeout_ms)
                dash_status = resp.status if resp else 0
                try:
                    page.wait_for_load_state("networkidle", timeout=1500)
                except Exception:
                    pass
                dash_probe_url = page.url or ""
                has_pw_prompt = page.locator("input[type='password']:visible").count() > 0
                still_on_dash = is_dashboard_url(dash_probe_url, base_url, dashboard_url) if base_url else (dash_status < 400)
                login_redirect = any(seg in urlparse(dash_probe_url).path.lower().split("/") for seg in ("login", "signin", "sign-in", "auth"))
                can_access_dashboard = bool(
                    200 <= dash_status < 400 and still_on_dash and not has_pw_prompt and not login_redirect
                )
            browser.close()
    except Exception:
        return {"detectedRole": "authenticated_session", "roleMismatch": False, "roleWarning": ""}

    if dashboard_url and can_access_dashboard:
        detected_role = "admin_or_operator"
    else:
        detected_role = "customer_or_regular_user"

    role_mismatch = False
    warning = ""
    if surface == "dashboard" and dashboard_url and not can_access_dashboard:
        role_mismatch = True
        warning = (
            f"ROLE MISMATCH: The 'dashboard' session cannot access '{dashboard_url}' "
            f"(HTTP {dash_status}, landed on '{dash_probe_url}'). It appears signed into a Customer/User account "
            "or an expired/unauthenticated session rather than an Admin account."
        )
    elif surface == "user" and dashboard_url and can_access_dashboard and dashboard_url != base_url:
        role_mismatch = True
        warning = (
            f"ROLE CONFLICT: The 'user' (Customer/Storefront) session has ADMIN access to '{dashboard_url}'! "
            "Running storefront discovery or customer tests with an Admin account exposes Admin-only inline widgets "
            "and invalidates Customer vs. Admin RBAC checks. Sign into `--surface user` with a non-admin Customer account "
            "(or delete `auth-state.json` to test the public storefront as Guest)."
        )

    return {
        "detectedRole": detected_role,
        "canAccessDashboard": can_access_dashboard,
        "dashboardProbeStatus": dash_status,
        "dashboardProbeFinalUrl": dash_probe_url,
        "roleMismatch": role_mismatch,
        "roleWarning": warning,
    }


def get_auth_headers_for_surface(project_dir: Path, surface: str = "user") -> dict[str, str]:
    """Return resolved HTTP auth headers (e.g. Authorization: Bearer ...) for Playwright or API calls."""
    sec = load_auth_secrets(project_dir).get("surfaces", {}).get(surface, {})
    resolved: dict[str, str] = {}
    for k, v in (sec.get("headers") or {}).items():
        exp = _expand_env(str(v)).strip()
        if exp and exp != "Bearer":
            resolved[str(k)] = exp
    return resolved


def _is_user_session_admin_polluted(project_dir: Path, cfg: dict[str, Any], surface: str) -> bool:
    """Return True if `surface == 'user'` holds a quarantined Admin session on a dual-surface project."""
    if surface != "user":
        return False
    dash_url = str(cfg.get("dashboardUrl") or "").strip()
    base_url = str(cfg.get("baseUrl") or "").strip()
    if not dash_url or dash_url.rstrip("/") == base_url.rstrip("/"):
        return False
    smeta = load_auth_secrets(project_dir).get("surfaces", {}).get("user", {})
    return bool(smeta.get("roleMismatch") and smeta.get("detectedRole") == "admin_or_operator")


def build_authenticated_context_kwargs(
    project_dir: Path,
    cfg: dict[str, Any],
    *,
    surface: str = "user",
    viewport: dict[str, int] | None = None,
    bypass_role_quarantine: bool = False,
) -> dict[str, Any]:
    """Build Playwright `browser.new_context(**kwargs)` combining storageState and token headers.

    Automatically quarantines `auth-state.json` on `surface='user'` if role verification proved it holds
    an Admin session on a dual-surface project (preventing Admin inline widgets from leaking into Customer tests).
    """
    kwargs: dict[str, Any] = {"viewport": viewport or {"width": 1440, "height": 900}}
    if not bypass_role_quarantine and _is_user_session_admin_polluted(project_dir, cfg, surface):
        return kwargs
    state_file = project_dir / state_filename_for_surface(cfg, surface)
    if state_file.exists():
        kwargs["storage_state"] = str(state_file)
    hdrs = get_auth_headers_for_surface(project_dir, surface=surface)
    if hdrs:
        kwargs["extra_http_headers"] = hdrs
    return kwargs


def prepare_authenticated_context(
    context: Any,
    project_dir: Path,
    cfg: dict[str, Any],
    *,
    surface: str = "user",
    bypass_role_quarantine: bool = False,
) -> None:
    """Apply configured cookies and localStorage tokens onto a newly created Playwright BrowserContext."""
    if not bypass_role_quarantine and _is_user_session_admin_polluted(project_dir, cfg, surface):
        return
    sec = load_auth_secrets(project_dir).get("surfaces", {}).get(surface, {})
    target_url = url_for_surface(cfg, surface)
    parsed = urlparse(target_url) if target_url else None

    cookies_cfg = sec.get("cookies") or []
    if cookies_cfg and parsed and parsed.netloc:
        pw_cookies = []
        for c in cookies_cfg:
            val = _expand_env(str(c.get("value", "")))
            if c.get("name") and val:
                pw_cookies.append(
                    {
                        "name": str(c["name"]),
                        "value": val,
                        "url": f"{parsed.scheme}://{parsed.netloc}",
                    }
                )
        if pw_cookies:
            try:
                context.add_cookies(pw_cookies)
            except Exception:
                pass

    ls_items = sec.get("localStorage") or {}
    if ls_items:
        resolved_ls = {str(k): _expand_env(str(v)) for k, v in ls_items.items() if _expand_env(str(v))}
        if resolved_ls:
            js_payload = json.dumps(resolved_ls)
            try:
                context.add_init_script(
                    f"(() => {{ const items = {js_payload}; for (const [k, v] of Object.entries(items)) {{ try {{ window.localStorage.setItem(k, v); }} catch (e) {{}} }} }})();"
                )
            except Exception:
                pass


def configure_token_auth(
    project_dir: Path,
    *,
    surface: str = "user",
    bearer_token: str = "",
    token_env: str = "",
    headers: list[str] | None = None,
    cookies: list[str] | None = None,
    local_storage: list[str] | None = None,
) -> dict[str, Any]:
    """Configure Bearer token, custom header, cookie, or localStorage token auth for `user` or `dashboard`."""
    data = load_auth_secrets(project_dir)
    surf: dict[str, Any] = data.setdefault("surfaces", {}).setdefault(surface, {})
    hdr_map: dict[str, str] = dict(surf.get("headers") or {})
    cookie_list: list[dict[str, str]] = list(surf.get("cookies") or [])
    ls_map: dict[str, str] = dict(surf.get("localStorage") or {})

    if token_env:
        raw_tok = f"${{{token_env.strip()}}}"
        hdr_map["Authorization"] = f"Bearer {raw_tok}"
    elif bearer_token:
        tok = bearer_token.strip()
        hdr_map["Authorization"] = tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"

    for h in headers or []:
        if "=" in h:
            k, v = h.split("=", 1)
            hdr_map[k.strip()] = v.strip()
        elif ":" in h:
            k, v = h.split(":", 1)
            hdr_map[k.strip()] = v.strip()

    for c in cookies or []:
        if "=" in c:
            k, v = c.split("=", 1)
            cname = k.strip()
            cookie_list = [x for x in cookie_list if x.get("name") != cname]
            cookie_list.append({"name": cname, "value": v.strip()})

    for ls in local_storage or []:
        if "=" in ls:
            k, v = ls.split("=", 1)
            ls_map[k.strip()] = v.strip()

    surf.update(
        {
            "mode": "token",
            "updatedAt": utc_now_iso(),
            "headers": hdr_map,
            "cookies": cookie_list,
            "localStorage": ls_map,
        }
    )
    _save_auth_secrets(project_dir, data)
    return {
        "status": "ok",
        "surface": surface,
        "mode": "token",
        "configuredHeaders": {k: _mask_secret(v) for k, v in hdr_map.items()},
        "configuredCookies": [c["name"] for c in cookie_list],
        "configuredLocalStorageKeys": sorted(ls_map.keys()),
    }


def login_with_credentials(
    project_dir: Path,
    *,
    surface: str = "user",
    login_url: str = "",
    username: str = "",
    password: str = "",
    username_selector: str = "",
    password_selector: str = "",
    submit_selector: str = "",
    headed: bool = False,
    timeout_ms: int = 20000,
) -> dict[str, Any]:
    """Perform automated Playwright form login using provided credentials and save storageState."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is required. Install with: pip install -e .[web] && playwright install chromium") from exc

    cfg = load_config(project_dir)
    target_url = url_for_surface(cfg, surface, override_url=login_url)
    if not target_url:
        raise ValueError(f"No URL configured for surface '{surface}'. Pass --login-url or configure url/dashboardUrl.")

    resolved_user = _expand_env(username).strip()
    resolved_pass = _expand_env(password)
    if not resolved_user or not resolved_pass:
        raise ValueError("Both username/email and password (or non-empty ${ENV_VAR} values) are required for credentials login.")

    _ensure_gitignore(project_dir)
    state_fname = state_filename_for_surface(cfg, surface)
    state_path = project_dir / state_fname

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=3000)
        except Exception:
            page.wait_for_timeout(300)

        # Auto-switch multi-tab login forms (e.g. Phone/WhatsApp OTP default tab -> Email & Password tab)
        if page.locator("input[type='password']:visible").count() == 0:
            email_tab = page.locator(
                "button:has-text('Email'), [role='tab']:has-text('Email'), a:has-text('Email'), "
                "button:has-text('Password'), [role='tab']:has-text('Password'), "
                "button:has-text('البريد'), [role='tab']:has-text('البريد'), a:has-text('البريد'), "
                "button:has-text('كلمة المرور'), [role='tab']:has-text('كلمة المرور')"
            )
            try:
                if email_tab.count() > 0 and email_tab.first.is_visible():
                    email_tab.first.click(timeout=3000)
                    page.wait_for_timeout(250)
            except Exception:
                pass

        # 1. Fill username / email
        if username_selector:
            user_loc = page.locator(username_selector).first
        else:
            user_loc = page.locator(
                "input[type='email']:visible, input[autocomplete='username']:visible, input[name*='email' i]:visible, "
                "input[name*='user' i]:visible, input[name*='login' i]:visible, input[id*='email' i]:visible, "
                "input[id*='user' i]:visible, input[type='text']:visible"
            ).first
        user_loc.wait_for(state="visible", timeout=10000)
        user_loc.fill(resolved_user)

        # 2. Fill password
        if password_selector:
            pass_loc = page.locator(password_selector).first
        else:
            pass_loc = page.locator("input[type='password']:visible, input[type='password']").first
        pass_loc.wait_for(state="visible", timeout=10000)
        pass_loc.fill(resolved_pass)

        # 3. Click submit
        before_url = page.url
        if submit_selector:
            page.locator(submit_selector).first.click(timeout=10000)
        else:
            submit_loc = page.locator(
                "button[type='submit']:visible, input[type='submit']:visible, "
                "button:has-text('Sign in'):visible, button:has-text('Sign In'):visible, "
                "button:has-text('Log in'):visible, button:has-text('Log In'):visible, button:has-text('Login'):visible, "
                "button:has-text('تسجيل الدخول'):visible, button:has-text('دخول'):visible"
            )
            if submit_loc.count() > 0:
                submit_loc.first.click(timeout=10000)
            else:
                pass_loc.press("Enter")

        try:
            page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            page.wait_for_timeout(1200)

        after_url = page.url
        cookies_after = context.cookies()
        ls_keys = page.evaluate("() => Object.keys(window.localStorage || {})") or []
        still_has_pw = page.locator("input[type='password']:visible").count() > 0

        context.storage_state(path=str(state_path))
        browser.close()

    authenticated = bool(cookies_after or ls_keys or (after_url != before_url and not still_has_pw))
    role_check = verify_surface_session_role(project_dir, cfg, surface=surface) if authenticated else {
        "detectedRole": "anonymous",
        "roleMismatch": False,
        "roleWarning": "",
    }
    if surface == "dashboard" and role_check.get("roleMismatch"):
        authenticated = False

    data = load_auth_secrets(project_dir)
    data.setdefault("surfaces", {}).setdefault(surface, {}).update(
        {
            "mode": "credentials",
            "updatedAt": utc_now_iso(),
            "loginUrl": target_url,
            "maskedUser": _mask_secret(username),
            "storageStateFile": state_fname,
            "detectedRole": role_check.get("detectedRole", ""),
            "roleMismatch": bool(role_check.get("roleMismatch")),
            "roleWarning": role_check.get("roleWarning", ""),
        }
    )
    _save_auth_secrets(project_dir, data)
    stale_disc = _check_stale_discovery(project_dir, cfg)

    return {
        "status": "ok" if (authenticated and not role_check.get("roleMismatch")) else "warning",
        "authenticated": authenticated,
        "surface": surface,
        "mode": "credentials",
        "detectedRole": role_check.get("detectedRole", ""),
        "roleMismatch": bool(role_check.get("roleMismatch")),
        "roleWarning": role_check.get("roleWarning", ""),
        "staleDiscoveryRequiresRefresh": stale_disc,
        "maskedUser": _mask_secret(username),
        "beforeUrl": before_url,
        "afterUrl": after_url,
        "cookiesSaved": len(cookies_after),
        "localStorageKeysSaved": len(ls_keys),
        "storageStatePath": str(state_path),
    }


def interactive_browser_login(
    project_dir: Path,
    *,
    surface: str = "user",
    login_url: str = "",
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    """Open headed Chromium with a floating `[Save QA Session & Continue]` button so the user signs in themselves.

    Works seamlessly even from non-interactive AI agent `run_command` shells (zero terminal stdin required!).
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is required. Install with: pip install -e .[web] && playwright install chromium") from exc

    cfg = load_config(project_dir)
    target_url = url_for_surface(cfg, surface, override_url=login_url)
    if not target_url:
        raise ValueError(f"No URL configured for surface '{surface}'. Pass --login-url or configure url/dashboardUrl.")

    _ensure_gitignore(project_dir)
    state_fname = state_filename_for_surface(cfg, surface)
    state_path = project_dir / state_fname

    completed_via = "timeout"
    final_url = target_url
    cookies_count = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.add_init_script(BROWSER_SAVE_BANNER_JS)
        page = context.new_page()
        page.goto(target_url, wait_until="domcontentloaded", timeout=30000)

        deadline = time.monotonic() + max(10, timeout_seconds)
        while time.monotonic() < deadline:
            if page.is_closed():
                completed_via = "window_closed"
                break
            try:
                final_url = page.url
                done_clicked = page.evaluate(
                    "() => Boolean(window.__qaAuthDone || localStorage.getItem('__qa_auth_done_signal') === '1')"
                )
                if done_clicked:
                    page.evaluate("() => { try { localStorage.removeItem('__qa_auth_done_signal'); } catch (e) {} }")
                    completed_via = "save_button_clicked"
                    break
            except Exception:
                # Navigation in progress; keep polling
                pass
            time.sleep(0.5)

        try:
            cookies_count = len(context.cookies())
            context.storage_state(path=str(state_path))
        finally:
            browser.close()

    role_check = verify_surface_session_role(project_dir, cfg, surface=surface) if cookies_count > 0 else {
        "detectedRole": "anonymous",
        "roleMismatch": False,
        "roleWarning": "",
    }
    data = load_auth_secrets(project_dir)
    data.setdefault("surfaces", {}).setdefault(surface, {}).update(
        {
            "mode": "browser",
            "updatedAt": utc_now_iso(),
            "loginUrl": target_url,
            "storageStateFile": state_fname,
            "completedVia": completed_via,
            "detectedRole": role_check.get("detectedRole", ""),
            "roleMismatch": bool(role_check.get("roleMismatch")),
            "roleWarning": role_check.get("roleWarning", ""),
        }
    )
    _save_auth_secrets(project_dir, data)
    stale_disc = _check_stale_discovery(project_dir, cfg)

    return {
        "status": "warning" if role_check.get("roleMismatch") else "ok",
        "surface": surface,
        "mode": "browser",
        "completedVia": completed_via,
        "detectedRole": role_check.get("detectedRole", ""),
        "roleMismatch": bool(role_check.get("roleMismatch")),
        "roleWarning": role_check.get("roleWarning", ""),
        "staleDiscoveryRequiresRefresh": stale_disc,
        "finalUrl": final_url,
        "cookiesSaved": cookies_count,
        "storageStatePath": str(state_path),
    }


def get_auth_status(project_dir: Path) -> dict[str, Any]:
    """Report masked authentication readiness across `user` and `dashboard` surfaces."""
    cfg = load_config(project_dir)
    sec_surfaces = load_auth_secrets(project_dir).get("surfaces", {})
    report: dict[str, Any] = {}
    for surf in ("user", "dashboard"):
        sfname = state_filename_for_surface(cfg, surf)
        spath = project_dir / sfname
        smeta = sec_surfaces.get(surf, {})
        report[surf] = {
            "active": has_active_auth(project_dir, cfg, surface=surf),
            "mode": smeta.get("mode") or ("storage_state" if spath.exists() else "none"),
            "detectedRole": smeta.get("detectedRole", ""),
            "roleMismatch": bool(smeta.get("roleMismatch", False)),
            "roleWarning": smeta.get("roleWarning", ""),
            "storageStateExists": spath.exists(),
            "storageStateFile": sfname,
            "configuredHeaders": {k: _mask_secret(str(v)) for k, v in (smeta.get("headers") or {}).items()},
            "configuredCookies": [c.get("name") for c in (smeta.get("cookies") or [])],
            "configuredLocalStorageKeys": sorted((smeta.get("localStorage") or {}).keys()),
            "maskedUser": smeta.get("maskedUser", ""),
        }
    report["staleDiscoveryRequiresRefresh"] = _check_stale_discovery(project_dir, cfg)
    return report
