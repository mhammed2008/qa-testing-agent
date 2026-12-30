"""Playwright functional E2E, visual baseline diff, continuous dynamic page expansion, and reusable script generator."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urljoin, urlparse

from qa_agent.core.auth import build_authenticated_context_kwargs, prepare_authenticated_context
from qa_agent.core.browser_hud import (
    clean_screenshot,
    install_live_hud,
    launch_qa_browser,
    resolve_visual_mode,
    spotlight_locator,
    update_live_hud,
)
from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.core.project import create_run_dir, load_config, slugify
from qa_agent.core.surfaces import is_dashboard_url, route_template_key
from qa_agent.engines.copy_spelling import analyze_text_blocks
from qa_agent.engines.web_discovery import MODAL_EXTRACTION_JS, SAFE_MODAL_TRIGGER_RE, SKIP_EXTENSIONS, UI_EXTRACTION_JS


class _AutoStepRoleOrVisibilitySkip(Exception):
    """Raised when an auto-synthesized control is hidden/absent for the active session role or inside a closed modal."""

CAPTCHA_SELECTORS: tuple[tuple[str, str], ...] = (
    ("reCAPTCHA", ".g-recaptcha, iframe[src*='recaptcha']"),
    ("hCaptcha", ".h-captcha, iframe[src*='hcaptcha']"),
    ("Cloudflare Turnstile", ".cf-turnstile, iframe[src*='challenges.cloudflare.com']"),
    ("Altcha", "altcha-widget"),
)


def interpolate_vars(value: Any, variables: dict[str, str] | None = None) -> str:
    """Expand ${ENV_VAR} and {{runtime_var}} placeholders safely."""
    s = str(value if value is not None else "")
    s = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: os.environ.get(m.group(1), ""), s)
    if variables:
        s = re.sub(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", lambda m: str(variables.get(m.group(1), m.group(0))), s)
    return s


GENERIC_SUBMIT_SELECTORS: frozenset[str] = frozenset(
    {
        "button[type='submit']",
        'button[type="submit"]',
        "form button[type='submit']",
        'form button[type="submit"]',
        "input[type='submit']",
        'input[type="submit"]',
    }
)

SAFE_SCOPED_SUBMIT_CSS = (
    "[role='dialog'] button[type='submit']:visible, "
    "[aria-modal='true'] button[type='submit']:visible, "
    "dialog[open] button[type='submit']:visible, "
    "main form:not([action*='logout' i]):not([action*='signout' i]) button[type='submit']:visible, "
    "main button[type='submit']:visible, "
    "form:not(header form):not(nav form):not([action*='logout' i]):not([action*='signout' i]) button[type='submit']:visible"
)

LOGOUT_TEXT_RE = re.compile(r"\b(?:log\s*out|sign\s*out)\b|تسجيل\s*الخروج|خروج", re.IGNORECASE)


def resolve_locator(page: Any, target: dict[str, Any] | str, variables: dict[str, str] | None = None) -> Any:
    """Resolve Playwright semantic or CSS locators with runtime variable interpolation and safe submit scoping."""
    if isinstance(target, str):
        target = {"by": "css", "value": target}
    by = target.get("by", "css")
    val = interpolate_vars(target.get("value", ""), variables)
    if by == "role":
        return page.get_by_role(target.get("role", "button"), name=val)
    if by == "label":
        return page.get_by_label(val)
    if by == "placeholder":
        return page.get_by_placeholder(val)
    if by == "text":
        return page.get_by_text(val)
    if by == "testid":
        return page.get_by_test_id(val)
    if val.strip().lower() in GENERIC_SUBMIT_SELECTORS or target.get("scope") == "main_or_dialog":
        return page.locator(SAFE_SCOPED_SUBMIT_CSS)
    return page.locator(val)


def detect_captcha(page: Any) -> str | None:
    """Passively detect CAPTCHA widgets without interacting with them."""
    for provider, selector in CAPTCHA_SELECTORS:
        try:
            if page.locator(selector).count() > 0:
                return provider
        except Exception:
            pass
    return None


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _compare_visual_baseline(
    base_path: Path,
    cur_path: Path,
    *,
    tolerance: float = 0.01,
    diff_out_path: Path | None = None,
) -> tuple[bool, float]:
    """Compare two PNG screenshots using fast Pillow LUT histograms and emit a red highlight diff PNG on drift."""
    if _file_sha256(base_path) == _file_sha256(cur_path):
        return True, 0.0
    try:
        from PIL import Image, ImageChops

        with Image.open(base_path).convert("RGB") as im1, Image.open(cur_path).convert("RGB") as im2:
            if im1.size != im2.size:
                if diff_out_path is not None:
                    im2.save(diff_out_path)
                return False, 1.0
            total_pixels = im1.size[0] * im1.size[1]
            if total_pixels == 0:
                return True, 0.0

            diff = ImageChops.difference(im1, im2)
            # Fast C-level per-channel threshold (> 8 ignores minor subpixel anti-aliasing noise)
            r, g, b = diff.split()
            lut = [0] * 9 + [255] * 247
            mask = ImageChops.lighter(ImageChops.lighter(r.point(lut), g.point(lut)), b.point(lut))
            hist = mask.histogram()
            changed = hist[255]
            ratio = changed / total_pixels
            matched = ratio <= tolerance
            if not matched and diff_out_path is not None:
                # Blend dimmed current screenshot with bright red highlight over drifted pixels
                dimmed = im2.point(lambda p: int(p * 0.45))
                red_overlay = Image.new("RGB", im2.size, (255, 30, 66))
                highlighted = Image.composite(red_overlay, dimmed, mask)
                highlighted.save(diff_out_path)
            return matched, ratio
    except Exception:
        return False, 1.0


def _normalize_same_origin(raw_url: str, origin_netloc: str) -> str | None:
    if not raw_url or raw_url.startswith(("javascript:", "mailto:", "tel:", "#")):
        return None
    clean = urldefrag(raw_url)[0].rstrip("/") or raw_url
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or parsed.netloc != origin_netloc:
        return None
    if any(parsed.path.lower().endswith(ext) for ext in SKIP_EXTENSIONS):
        return None
    return clean


def _harvest_page_links(page: Any, origin_netloc: str) -> list[str]:
    """Collect current page URL and all visible same-origin anchor URLs for continuous dynamic expansion."""
    found: list[str] = []
    cur = _normalize_same_origin(page.url, origin_netloc)
    if cur:
        found.append(cur)
    try:
        hrefs = page.evaluate(
            "() => Array.from(document.querySelectorAll('a[href]')).slice(0, 80).map(a => a.href)"
        )
        for h in hrefs or []:
            norm = _normalize_same_origin(str(h), origin_netloc)
            if norm and norm not in found:
                found.append(norm)
    except Exception:
        pass
    return found


def _resolve_step_url(base_url: str, raw: str) -> str:
    """Resolve absolute, root-relative ('/path'), and base-relative ('subpath') URLs cleanly."""
    if raw.startswith(("http://", "https://")):
        return raw
    base_clean = base_url.rstrip("/")
    if raw in ("", "/"):
        return base_clean or base_url
    if raw.startswith("/"):
        parsed = urlparse(base_clean)
        return f"{parsed.scheme}://{parsed.netloc}{raw}"
    return urljoin(base_clean + "/", raw)


def execute_web_step(
    page: Any,
    context: Any,
    step: dict[str, Any],
    *,
    base_url: str,
    project_dir: Path,
    run_dir: Path,
    sid: str,
    headed: bool = False,
    captcha_mode: str = "passive-verify",
    variables: dict[str, str] | None = None,
    visual_hud: bool = False,
    hud_title: str = "",
) -> dict[str, Any]:
    """Execute one functional or complex-dashboard Playwright step (shared by web_runner and cross_surface)."""
    vars_map = variables if variables is not None else {}
    action = step.get("action")
    out: dict[str, Any] = {"targetUrl": None, "evidence": "", "blockedReason": ""}
    title_lbl = hud_title or f"QA-Agent Live • [{sid}]"

    if action == "goto":
        raw = interpolate_vars(step["url"], vars_map)
        url = _resolve_step_url(base_url, raw)
        out["targetUrl"] = url
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"▶ Navigating to {url}")
        resp = page.goto(url, wait_until="domcontentloaded", timeout=step.get("timeoutMs", 15000))
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"✓ Loaded {url}")
        if step.get("waitForNetworkIdle"):
            try:
                page.wait_for_load_state("networkidle", timeout=3000)
            except Exception:
                pass
        if step.get("expectStatus") is not None and resp:
            exp_st = step["expectStatus"]
            allowed_st = [int(x) for x in exp_st] if isinstance(exp_st, (list, tuple)) else [int(exp_st)]
            if resp.status not in allowed_st:
                raise AssertionError(f"Expected HTTP {allowed_st}, got {resp.status} at {url}")
        elif resp and resp.status >= 500:
            raise AssertionError(f"Server error HTTP {resp.status} at {url}")
    elif action == "reload":
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step="▶ Reloading page")
        page.reload(wait_until="domcontentloaded", timeout=step.get("timeoutMs", 15000))
    elif action == "set_var":
        vars_map[str(step["name"])] = interpolate_vars(step.get("value", ""), vars_map)
    elif action == "extract_text":
        loc = resolve_locator(page, step["target"], vars_map).first
        spotlight_locator(loc, enabled=visual_hud, color="#38bdf8", hold_ms=160)
        extracted = (loc.inner_text(timeout=step.get("timeoutMs", 8000)) or "").strip()
        if step.get("pattern"):
            m_ex = re.search(str(step["pattern"]), extracted)
            if m_ex:
                extracted = m_ex.group(1) if m_ex.lastindex else m_ex.group(0)
        vars_map[str(step["name"])] = extracted
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"✓ Captured {step['name']} = '{extracted[:40]}'")
    elif action == "fill":
        val = interpolate_vars(step.get("value", ""), vars_map)
        raw_tgt = step.get("target", {})
        t_desc = raw_tgt.get("value", "input") if isinstance(raw_tgt, dict) else str(raw_tgt)
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"▶ Filling '{t_desc}' = '{val[:40]}'")
        loc = resolve_locator(page, raw_tgt, vars_map).first
        if sid.startswith("AUTO-"):
            try:
                loc.wait_for(state="visible", timeout=1800)
            except Exception as exc:
                raise _AutoStepRoleOrVisibilitySkip(
                    f"Skipped auto-discovered input '{t_desc}' — not visible for active session role on {page.url} (role-gated or closed modal)."
                ) from exc
        spotlight_locator(loc, enabled=visual_hud, color="#22c55e", hold_ms=180)
        loc.fill(val, timeout=step.get("timeoutMs", 10000))
    elif action == "click":
        raw_tgt = step.get("target", {})
        t_desc = interpolate_vars(raw_tgt.get("value", "control") if isinstance(raw_tgt, dict) else str(raw_tgt), vars_map)
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"▶ Clicking '{t_desc}'")
        loc = resolve_locator(page, raw_tgt, vars_map).first
        if sid.startswith("AUTO-"):
            try:
                loc.wait_for(state="visible", timeout=1800)
            except Exception as exc:
                raise _AutoStepRoleOrVisibilitySkip(
                    f"Skipped auto-discovered control '{t_desc}' — not visible for active session role on {page.url} (role-gated or closed modal)."
                ) from exc
        if step.get("acceptDialog"):
            page.once("dialog", lambda dlg: dlg.accept())
        spotlight_locator(loc, enabled=visual_hud, color="#22c55e", hold_ms=200)
        loc.click(timeout=step.get("timeoutMs", 10000))
        page.wait_for_timeout(int(step.get("waitAfterMs", 200)))
    elif action == "submit_form":
        btn_hint = interpolate_vars(step.get("value") or step.get("contains") or "", vars_map).strip()
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"▶ Submitting active form ({btn_hint or 'main/dialog'})")
        candidates = page.locator(SAFE_SCOPED_SUBMIT_CSS)
        chosen_btn = None
        cnt = candidates.count()
        for cidx in range(min(cnt, 10)):
            cand = candidates.nth(cidx)
            try:
                if not cand.is_visible():
                    continue
                btxt = (cand.inner_text(timeout=1000) or cand.get_attribute("value") or cand.get_attribute("aria-label") or "").strip()
                if LOGOUT_TEXT_RE.search(btxt):
                    continue
                if btn_hint and btn_hint.lower() not in btxt.lower():
                    continue
                chosen_btn = cand
                break
            except Exception:
                continue
        if chosen_btn is None and btn_hint:
            chosen_btn = page.locator("[role='dialog'], dialog[open], main, body").get_by_role("button", name=btn_hint).first
        if chosen_btn is None:
            raise AssertionError("No visible non-logout submit button found inside active dialog or <main> form.")
        if step.get("acceptDialog"):
            page.once("dialog", lambda dlg: dlg.accept())
        spotlight_locator(chosen_btn, enabled=visual_hud, color="#22c55e", hold_ms=200)
        chosen_btn.click(timeout=step.get("timeoutMs", 10000))
        page.wait_for_timeout(int(step.get("waitAfterMs", 350)))
    elif action == "click_row_action":
        row_needle = interpolate_vars(step.get("rowContains") or step.get("contains") or "", vars_map).strip()
        act_label = interpolate_vars(step.get("actionText") or step.get("value") or "", vars_map).strip()
        update_live_hud(
            page,
            enabled=visual_hud,
            title=title_lbl,
            step=f"▶ Table Row '{row_needle[:32]}' -> Click '{act_label or 'action'}'",
        )
        row_loc = page.locator("table tr, [role='row']").filter(has_text=row_needle).first
        row_loc.wait_for(state="visible", timeout=step.get("timeoutMs", 8000))
        if act_label:
            act_loc = row_loc.locator(
                f"button:has-text({json.dumps(act_label)}), a:has-text({json.dumps(act_label)}), "
                f"[aria-label*={json.dumps(act_label)} i], [title*={json.dumps(act_label)} i]"
            ).first
        else:
            act_loc = row_loc.locator("button, a[href], [role='button']").first
        auto_confirm = step.get("acceptDialog")
        if auto_confirm is None:
            auto_confirm = bool(re.search(r"delete|remove|cancel|destroy|حذف|إزالة|إلغاء", act_label, re.IGNORECASE))
        if auto_confirm:
            page.once("dialog", lambda dlg: dlg.accept())
        spotlight_locator(act_loc, enabled=visual_hud, color="#f59e0b", hold_ms=200)
        act_loc.click(timeout=step.get("timeoutMs", 8000))
        page.wait_for_timeout(int(step.get("waitAfterMs", 350)))
    elif action == "click_tab":
        tab_name = interpolate_vars(step.get("value", ""), vars_map)
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"▶ Switching SPA Tab -> '{tab_name}'")
        tab_loc = page.get_by_role("tab", name=tab_name).first
        spotlight_locator(tab_loc, enabled=visual_hud, color="#a855f7", hold_ms=200)
        tab_loc.click(timeout=step.get("timeoutMs", 8000))
        page.wait_for_timeout(250)
    elif action == "select":
        val = interpolate_vars(step.get("value", ""), vars_map)
        loc = resolve_locator(page, step["target"], vars_map).first
        spotlight_locator(loc, enabled=visual_hud, color="#22c55e", hold_ms=160)
        loc.select_option(val)
    elif action == "select_custom":
        opt_text = interpolate_vars(step.get("option") or step.get("value", ""), vars_map)
        t_desc = step.get("target", {}).get("value", "dropdown")
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"▶ Selecting '{opt_text}' from '{t_desc}'")
        trig = resolve_locator(page, step["target"], vars_map).first
        spotlight_locator(trig, enabled=visual_hud, color="#22c55e", hold_ms=160)
        trig.click(timeout=step.get("timeoutMs", 8000))
        page.wait_for_timeout(150)
        opt_loc = page.get_by_role("option", name=opt_text)
        if opt_loc.count() > 0:
            spotlight_locator(opt_loc.first, enabled=visual_hud, color="#22c55e", hold_ms=140)
            opt_loc.first.click(timeout=5000)
        else:
            page.get_by_text(opt_text, exact=False).first.click(timeout=5000)
        page.wait_for_timeout(150)
    elif action == "toggle_switch":
        t_desc = step.get("target", {}).get("value", "switch")
        loc = resolve_locator(page, step["target"], vars_map).first
        desired = step.get("checked")
        aria_val = loc.get_attribute("aria-checked")
        cur_checked = (aria_val == "true") if aria_val is not None else bool(loc.is_checked())
        if desired is None or bool(desired) != cur_checked:
            update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"▶ Toggling switch '{t_desc}' -> {desired}")
            spotlight_locator(loc, enabled=visual_hud, color="#f59e0b", hold_ms=200)
            loc.click(timeout=step.get("timeoutMs", 8000))
            page.wait_for_timeout(200)
    elif action == "press":
        page.keyboard.press(str(step.get("key", "Enter")))
    elif action == "wait":
        page.wait_for_timeout(int(step.get("ms", 400)))
    elif action == "wait_for_toast":
        expected_toast = interpolate_vars(step.get("contains", ""), vars_map).lower()
        deadline = time.monotonic() + (int(step.get("timeoutMs", 6000)) / 1000.0)
        matched_toast = False
        while time.monotonic() < deadline:
            toast_els = page.locator('[role="status"], [role="alert"], .toast, [data-sonner-toast]')
            if toast_els.count() > 0:
                combined_t = " ".join(toast_els.all_inner_texts()).lower()
                if not expected_toast or expected_toast in combined_t:
                    matched_toast = True
                    break
            if expected_toast and expected_toast in (page.locator("body").inner_text() or "").lower():
                matched_toast = True
                break
            page.wait_for_timeout(200)
        if not matched_toast:
            raise AssertionError(f"Expected toast/notification containing '{expected_toast}' did not appear.")
    elif action == "assert_no_skeleton":
        stuck = page.evaluate(
            "() => Array.from(document.querySelectorAll('[aria-busy=\"true\"], [role=\"progressbar\"], .skeleton')).filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; }).length"
        )
        if stuck > 0:
            raise AssertionError(f"Dashboard still shows {stuck} unresolved loading skeleton/spinner element(s).")
    elif action == "assert_visible":
        loc = resolve_locator(page, step["target"], vars_map).first
        loc.wait_for(state="visible", timeout=step.get("timeoutMs", 8000))
    elif action == "assert_hidden":
        loc = resolve_locator(page, step["target"], vars_map).first
        loc.wait_for(state="hidden", timeout=step.get("timeoutMs", 8000))
    elif action == "assert_text":
        text = interpolate_vars(step.get("contains", ""), vars_map)
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"✓ Verifying text present: '{text[:45]}'")
        body = page.locator("body").inner_text()
        if text.lower() not in body.lower():
            raise AssertionError(f"Expected text '{text}' not found on page.")
    elif action == "assert_not_text":
        text = interpolate_vars(step.get("contains", ""), vars_map)
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"✓ Verifying text absent: '{text[:45]}'")
        body = page.locator("body").inner_text()
        if text.lower() in body.lower():
            raise AssertionError(f"Forbidden/removed text '{text}' is still visible on page.")
    elif action == "assert_table_row":
        needle = interpolate_vars(step.get("contains", ""), vars_map).lower()
        should_exist = bool(step.get("present", True))
        update_live_hud(page, enabled=visual_hud, title=title_lbl, step=f"✓ Checking table row '{needle[:40]}' (present={should_exist})")
        rows_text = page.evaluate(
            "() => Array.from(document.querySelectorAll('table tr, [role=\"row\"]')).map(r => (r.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase())"
        )
        found_row = any(needle in r for r in (rows_text or []))
        if should_exist and not found_row:
            raise AssertionError(f"Expected table/grid row containing '{needle}' was not found.")
        if not should_exist and found_row:
            raise AssertionError(f"Expected table/grid row containing '{needle}' to be absent, but it is still present.")
    elif action == "assert_url":
        expected_part = interpolate_vars(step.get("contains", ""), vars_map)
        if expected_part not in page.url:
            raise AssertionError(f"Expected URL containing '{expected_part}', got '{page.url}'.")
    elif action == "save_auth_state":
        fname = str(step.get("filename", "auth-dashboard.json"))
        context.storage_state(path=str(project_dir / fname))
    elif action == "visual_baseline":
        stem = str(step.get("name", sid))
        snap_name = f"{stem}.png"
        cur_path = run_dir / "screenshots" / "functional" / snap_name
        diff_path = run_dir / "screenshots" / "functional" / f"{stem}-diff.png"
        base_path = project_dir / "baselines" / snap_name
        tolerance = float(step.get("tolerance", 0.01))
        clean_screenshot(page, path=cur_path, full_page=bool(step.get("fullPage", True)))
        out["evidence"] = str(cur_path.relative_to(run_dir))
        if not base_path.exists():
            base_path.write_bytes(cur_path.read_bytes())
        else:
            matched, diff_ratio = _compare_visual_baseline(
                base_path,
                cur_path,
                tolerance=tolerance,
                diff_out_path=diff_path,
            )
            if not matched:
                if diff_path.exists():
                    out["evidence"] = str(diff_path.relative_to(run_dir))
                raise AssertionError(
                    f"Visual screenshot drift detected vs baseline ({base_path.name}, diff={diff_ratio:.2%}, max={tolerance:.2%})."
                )
    elif action == "captcha_verify_presence":
        provider = detect_captcha(page)
        if not provider:
            raise AssertionError("Expected CAPTCHA widget to render, but none detected.")
    elif action == "captcha_hitl_gate":
        provider = detect_captcha(page)
        if provider:
            if headed and captcha_mode == "hitl-pause":
                try:
                    input(f"\n[HITL CAPTCHA Gate] Complete {provider} in browser, then press ENTER... ")
                except EOFError:
                    out["blockedReason"] = f"Blocked by {provider} (non-interactive stdin; never bypassed)."
            else:
                out["blockedReason"] = f"Blocked by {provider} (non-headed mode; never bypassed)."
    else:
        raise ValueError(f"Unsupported web step action: {action}")

    return out
def _run_one_scenario(
    page: Any,
    context: Any,
    scenario: dict[str, Any],
    *,
    base_url: str,
    origin_netloc: str,
    project_dir: Path,
    run_dir: Path,
    headed: bool,
    captcha_mode: str,
    discovered_collector: set[str],
) -> Finding:
    sid = str(scenario.get("id", "WEB-001"))
    title = str(scenario.get("title", sid))
    severity = str(scenario.get("severity", "HIGH"))
    expected = str(scenario.get("expected", "All steps and assertions pass without runtime errors."))
    start = time.monotonic()

    console_errors: list[str] = []
    page_errors: list[str] = []
    server_errors: list[str] = []
    asset_server_errors: list[str] = []

    def on_console(msg: Any) -> None:
        if msg.type == "error":
            console_errors.append(msg.text[:160])

    def on_pageerror(err: Any) -> None:
        page_errors.append(str(err)[:160])

    def on_response(res: Any) -> None:
        if res.status >= 500:
            entry = f"{res.status} {res.request.method} {res.url[:120]}"
            if res.request.resource_type in ("document", "xhr", "fetch"):
                server_errors.append(entry)
            else:
                asset_server_errors.append(entry)

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    page.on("response", on_response)

    status = "PASS"
    actual = "All assertions passed."
    evidence = ""
    target_url = base_url
    runtime_vars: dict[str, str] = {"RUN_TOKEN": f"QA-{int(time.time() * 1000) % 1000000}"}
    runtime_vars.update({str(k): str(v) for k, v in (scenario.get("vars") or {}).items()})

    try:
        context.tracing.start(screenshots=True, snapshots=True, sources=False)
        for step in scenario.get("steps", []):
            action = step.get("action")
            step_res = execute_web_step(
                page,
                context,
                step,
                base_url=base_url,
                project_dir=project_dir,
                run_dir=run_dir,
                sid=sid,
                headed=headed,
                captcha_mode=captcha_mode,
                variables=runtime_vars,
                visual_hud=headed,
                hud_title=f"QA-Agent Live • [{sid}] {title[:36]}",
            )
            if step_res.get("targetUrl"):
                target_url = step_res["targetUrl"]
            if step_res.get("evidence"):
                evidence = step_res["evidence"]
            if step_res.get("blockedReason"):
                status = "BLOCKED"
                actual = step_res["blockedReason"]
                break

            # Continuously harvest any newly revealed same-origin links/routes after navigation or clicks
            if action in ("goto", "click", "click_tab", "press", "wait"):
                for u in _harvest_page_links(page, origin_netloc):
                    discovered_collector.add(u)

        if status == "PASS" and (page_errors or server_errors):
            raise AssertionError(
                f"Runtime/Server errors observed: pageErrors={page_errors[:2]} serverErrors={server_errors[:2]}"
            )
    except _AutoStepRoleOrVisibilitySkip as skip_exc:
        status = "SKIPPED"
        severity = "INFO"
        actual = str(skip_exc)
    except Exception as exc:
        status = "FAIL"
        actual = str(exc)[:300]
        shot = run_dir / "screenshots" / "functional" / f"{sid}.png"
        try:
            clean_screenshot(page, path=shot, full_page=True)
            evidence = str(shot.relative_to(run_dir))
        except Exception:
            pass
    finally:
        trace_path = run_dir / "traces" / f"{sid}.zip"
        try:
            if status == "FAIL":
                context.tracing.stop(path=str(trace_path))
                if not evidence:
                    evidence = str(trace_path.relative_to(run_dir))
            else:
                context.tracing.stop()
        except Exception:
            pass
        page.remove_listener("console", on_console)
        page.remove_listener("pageerror", on_pageerror)
        page.remove_listener("response", on_response)

    return Finding(
        id=sid,
        domain="web",
        engine="web_runner",
        title=title,
        severity=severity,
        status=status,
        target=target_url,
        expected=expected,
        actual=actual,
        evidence=evidence,
        duration_ms=int((time.monotonic() - start) * 1000),
        meta={"consoleErrors": console_errors[:5], "serverErrors": server_errors[:5], "assetServerErrors": asset_server_errors[:5]},
    )


def _auto_smoke_scenarios(project_dir: Path, base_url: str) -> list[dict[str, Any]]:
    disc_index = project_dir / "discovery" / "discovery-index.json"
    urls: list[str] = []
    if disc_index.exists():
        data = json.loads(disc_index.read_text(encoding="utf-8"))
        urls = [p["url"] for p in data.get("pages", [])[:15] if p.get("url")]
    if not urls and base_url:
        urls = [base_url]
    return [
        {
            "id": f"SMOKE-{idx:03d}",
            "title": f"Smoke load route {url}",
            "severity": "HIGH",
            "expected": "Route loads with HTTP < 500 and zero uncaught page errors.",
            "steps": [{"action": "goto", "url": url}],
        }
        for idx, url in enumerate(urls, start=1)
    ]


def run_web_suite(
    project_dir: Path,
    *,
    run_dir: Path | None = None,
    headed: bool = False,
    headless: bool = False,
    slow_mo_ms: int | None = None,
    dynamic_expand: bool = True,
    max_dynamic_pages: int = 20,
    run_copy_on_dynamic: bool = True,
    scenarios_override_file: Path | None = None,
    append_results: bool = False,
) -> dict[str, Any]:
    """Execute planned scenarios AND dynamically probe new pages, modals & interactive logic uncovered mid-run."""
    cfg = load_config(project_dir)
    is_headed, eff_slow = resolve_visual_mode(cfg, headed_flag=headed, headless_flag=headless, slow_mo_override=slow_mo_ms)
    base_url = cfg.get("baseUrl", "").strip()
    out_dir = run_dir or create_run_dir(project_dir)
    if not base_url:
        payload = make_engine_payload(engine="web_runner", domain="web", target="", findings=[])
        (out_dir / "web-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    origin_netloc = urlparse(base_url).netloc
    disc_index_path = project_dir / "discovery" / "discovery-index.json"
    disc_data: dict[str, Any] = {}
    known_urls: set[str] = set()
    known_form_sigs: set[str] = set()
    if disc_index_path.exists():
        disc_data = json.loads(disc_index_path.read_text(encoding="utf-8"))
        for pg in disc_data.get("pages", []):
            norm = _normalize_same_origin(pg.get("url", ""), origin_netloc)
            if norm:
                known_urls.add(norm)
            srel = pg.get("snapshot", "")
            if srel and (project_dir / srel).exists():
                try:
                    psnap = json.loads((project_dir / srel).read_text(encoding="utf-8"))
                    for fm in psnap.get("forms", []):
                        fsig = "|".join(
                            (fl.get("testid") or fl.get("name") or fl.get("id") or fl.get("label") or fl.get("placeholder") or "").lower()
                            for fl in fm.get("fields", [])[:6]
                        )
                        if fsig:
                            known_form_sigs.add(fsig)
                except Exception:
                    pass
    base_norm = _normalize_same_origin(base_url, origin_netloc)
    if base_norm:
        known_urls.add(base_norm)

    scenarios_file = scenarios_override_file or (project_dir / "plans" / "scenarios.json")
    scenarios: list[dict[str, Any]] = []
    if scenarios_file.exists():
        raw = json.loads(scenarios_file.read_text(encoding="utf-8"))
        scenarios = raw.get("scenarios", []) if isinstance(raw, dict) else raw
    if not scenarios:
        scenarios = _auto_smoke_scenarios(project_dir, base_url)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is required. Install with: pip install -e .[web] && playwright install chromium") from exc

    captcha_mode = cfg.get("captcha", {}).get("mode", "passive-verify")
    findings: list[dict[str, Any]] = []
    if append_results and (out_dir / "web-results.json").exists():
        try:
            findings.extend(json.loads((out_dir / "web-results.json").read_text(encoding="utf-8")).get("findings", []))
        except Exception:
            pass
    discovered_during_run: set[str] = set()
    newly_tested_urls: list[str] = []
    dynamic_logic_pages: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = launch_qa_browser(p, cfg, headed=is_headed, slow_mo_ms=eff_slow)
        ctx_kwargs = build_authenticated_context_kwargs(project_dir, cfg, surface="user", viewport={"width": 1440, "height": 900})
        context = browser.new_context(**ctx_kwargs)
        prepare_authenticated_context(context, project_dir, cfg, surface="user")
        install_live_hud(context, enabled=is_headed, surface_label="USER WEB E2E", accent_color="#22c55e")
        page = context.new_page()

        # Phase 1: Execute all planned scenarios while harvesting any newly uncovered pages
        for sc in scenarios:
            res = _run_one_scenario(
                page,
                context,
                sc,
                base_url=base_url,
                origin_netloc=origin_netloc,
                project_dir=project_dir,
                run_dir=out_dir,
                headed=is_headed,
                captcha_mode=captcha_mode,
                discovered_collector=discovered_during_run,
            )
            findings.append(res.to_dict())

        # Phase 2: Continuous Dynamic Page Expansion — test newly uncovered routes without wandering into Dashboard or cloning N product/category pages!
        if dynamic_expand:
            dashboard_url = str(cfg.get("dashboardUrl") or "").strip()
            distinct_dash = bool(dashboard_url and dashboard_url.rstrip("/") != base_url.rstrip("/"))
            dyn_siblings: dict[str, int] = {}
            tested_templates: set[str] = set()
            for ku in sorted(known_urls):
                tk = route_template_key(ku, sibling_parent_counts=dyn_siblings)
                if any(tok in tk for tok in (":slug", ":param", ":id")):
                    tested_templates.add(tk)

            frontier: deque[str] = deque(sorted(u for u in discovered_during_run if u not in known_urls))
            snaps_dir = project_dir / "discovery" / "ui-snapshots"
            snaps_dir.mkdir(parents=True, exist_ok=True)
            dyn_idx = 0

            while frontier and len(newly_tested_urls) < max_dynamic_pages:
                new_url = frontier.popleft()
                if new_url in known_urls:
                    continue
                known_urls.add(new_url)
                if distinct_dash and is_dashboard_url(new_url, base_url, dashboard_url):
                    continue
                new_tk = route_template_key(new_url, sibling_parent_counts=dyn_siblings)
                if any(tok in new_tk for tok in (":slug", ":param", ":id")):
                    if new_tk in tested_templates:
                        continue
                    tested_templates.add(new_tk)
                newly_tested_urls.append(new_url)
                dyn_idx += 1

                dyn_scenario = {
                    "id": f"DYN-WEB-{dyn_idx:03d}",
                    "title": f"[Dynamically Discovered] Load & verify newly found route {urlparse(new_url).path or '/'}",
                    "severity": "HIGH",
                    "expected": "Newly discovered page loads with HTTP < 500 and zero runtime JS errors.",
                    "steps": [{"action": "goto", "url": new_url}],
                }
                sub_links: set[str] = set()
                res = _run_one_scenario(
                    page,
                    context,
                    dyn_scenario,
                    base_url=base_url,
                    origin_netloc=origin_netloc,
                    project_dir=project_dir,
                    run_dir=out_dir,
                    headed=is_headed,
                    captcha_mode=captcha_mode,
                    discovered_collector=sub_links,
                )
                findings.append(res.to_dict())

                # Snapshot newly discovered page, probe new interactive logic (tabs/modals/inputs) & emit Wave-2 AI delta brief!
                try:
                    snap = page.evaluate(UI_EXTRACTION_JS)
                    parsed_u = urlparse(new_url)
                    path_u = parsed_u.path or "/"

                    # 1. Probe SPA tabs on newly uncovered page
                    new_tabs = [tb.get("text") for tb in (snap.get("tabs") or [])[:3] if tb.get("text") and not tb.get("selected")]
                    if new_tabs:
                        tab_steps: list[dict[str, Any]] = [{"action": "goto", "url": new_url}]
                        for tb_txt in new_tabs:
                            tab_steps.append({"action": "click_tab", "value": tb_txt})
                            tab_steps.append({"action": "assert_no_skeleton"})
                        tab_res = _run_one_scenario(
                            page,
                            context,
                            {
                                "id": f"DYN-LOGIC-TAB-{dyn_idx:03d}",
                                "title": f"[Dynamic Logic] Switch SPA tabs ({', '.join(new_tabs[:2])}) on newly uncovered {path_u}",
                                "severity": "HIGH",
                                "expected": "All SPA tabs on newly discovered page switch cleanly with zero stuck skeletons or 5xx.",
                                "steps": tab_steps,
                            },
                            base_url=base_url,
                            origin_netloc=origin_netloc,
                            project_dir=project_dir,
                            run_dir=out_dir,
                            headed=is_headed,
                            captcha_mode=captcha_mode,
                            discovered_collector=sub_links,
                        )
                        findings.append(tab_res.to_dict())

                    # 2. Probe safe non-destructive modal dialog triggers if inline forms are absent
                    dyn_modals: list[dict[str, Any]] = []
                    page_forms_raw = [fm for fm in (snap.get("forms") or []) if not fm.get("inGlobalChrome")]
                    if len(page_forms_raw) == 0 and res.status == "PASS":
                        for mbtn in [
                            b for b in (snap.get("buttons") or [])
                            if not b.get("inGlobalChrome") and b.get("text") and SAFE_MODAL_TRIGGER_RE.search(b["text"])
                        ][:1]:
                            try:
                                page.get_by_role("button", name=mbtn["text"]).first.click(timeout=1800)
                                page.wait_for_timeout(200)
                                minfo = page.evaluate(MODAL_EXTRACTION_JS)
                                if minfo:
                                    minfo["triggerButton"] = mbtn["text"]
                                    dyn_modals.append(minfo)
                                page.keyboard.press("Escape")
                            except Exception:
                                pass
                    if dyn_modals:
                        snap["discoveredModals"] = dyn_modals

                    # 3. Active safe input-binding & validation check on brand-new forms uncovered on this page!
                    from qa_agent.engines.auto_planner import _locator_for_field, _sample_value_for_field

                    untested_page_forms: list[dict[str, Any]] = []
                    for fm in page_forms_raw[:2]:
                        flds = [
                            fl for fl in fm.get("fields", [])
                            if fl.get("tag") in ("input", "textarea")
                            and fl.get("type") not in ("checkbox", "radio", "file", "submit", "button")
                            and (fl.get("testid") or fl.get("label") or fl.get("placeholder") or fl.get("name") or fl.get("id"))
                        ]
                        fsig = "|".join(
                            (fl.get("testid") or fl.get("name") or fl.get("id") or fl.get("label") or fl.get("placeholder") or "").lower()
                            for fl in flds[:6]
                        )
                        if flds and fsig not in known_form_sigs:
                            known_form_sigs.add(fsig)
                            untested_page_forms.append({"submitText": fm.get("submitText", ""), "fields": flds})

                    for f_ord, ufm in enumerate(untested_page_forms, start=1):
                        fill_steps = [{"action": "goto", "url": new_url}]
                        for fl in ufm["fields"][:5]:
                            fill_steps.append({"action": "fill", "target": _locator_for_field(fl), "value": _sample_value_for_field(fl)})
                        f_res = _run_one_scenario(
                            page,
                            context,
                            {
                                "id": f"DYN-LOGIC-FORM-{dyn_idx:03d}-{f_ord}",
                                "title": f"[Dynamic Logic] Interactive input reactivity on newly uncovered form at {path_u}",
                                "severity": "HIGH",
                                "expected": "Newly uncovered form inputs accept synthetic data without runtime JS or 5xx errors.",
                                "steps": fill_steps,
                            },
                            base_url=base_url,
                            origin_netloc=origin_netloc,
                            project_dir=project_dir,
                            run_dir=out_dir,
                            headed=is_headed,
                            captcha_mode=captcha_mode,
                            discovered_collector=sub_links,
                        )
                        findings.append(f_res.to_dict())

                    if untested_page_forms or dyn_modals or new_tabs:
                        dynamic_logic_pages.append(
                            {
                                "url": new_url,
                                "path": path_u,
                                "title": snap.get("title", ""),
                                "newForms": untested_page_forms,
                                "newModals": dyn_modals,
                                "newTabs": new_tabs,
                            }
                        )

                    url_hash = hashlib.sha1(new_url.encode("utf-8")).hexdigest()[:6]
                    slug = f"{slugify(path_u or f'dyn-{dyn_idx}')}-{url_hash}"
                    snap_file = snaps_dir / f"{slug}.json"
                    snap_payload = {
                        "url": new_url,
                        "path": path_u,
                        "dynamicallyDiscovered": True,
                        **snap,
                    }
                    snap_file.write_text(json.dumps(snap_payload, indent=2), encoding="utf-8")
                    if disc_data:
                        disc_data.setdefault("pages", []).append(
                            {
                                "url": new_url,
                                "path": path_u,
                                "status": 200 if res.status == "PASS" else 500,
                                "title": snap.get("title", ""),
                                "forms": len(snap.get("forms", [])),
                                "modals": len(dyn_modals),
                                "buttons": len(snap.get("buttons", [])),
                                "captchas": snap.get("captchas", []),
                                "consoleErrors": len(res.meta.get("consoleErrors", [])),
                                "dynamicallyDiscovered": True,
                                "snapshot": str(snap_file.relative_to(project_dir)),
                            }
                        )
                    if run_copy_on_dynamic and snap.get("visibleText"):
                        copy_hits = analyze_text_blocks(
                            [snap["visibleText"]],
                            target=new_url,
                            domain="uiux",
                            lang=str(snap.get("lang") or "en"),
                            idx_start=dyn_idx * 100,
                            id_prefix="DYN-COPY",
                        )
                        findings.extend(c.to_dict() for c in copy_hits)
                except Exception:
                    pass

                # Queue deeper links revealed on the newly discovered page too!
                for deeper in sorted(sub_links):
                    if deeper not in known_urls:
                        frontier.append(deeper)

            if disc_data and newly_tested_urls:
                disc_data["pagesCount"] = len(disc_data.get("pages", []))
                disc_index_path.write_text(json.dumps(disc_data, indent=2), encoding="utf-8")

        browser.close()

    dyn_brief_path = ""
    if dynamic_logic_pages:
        dyn_md_lines = [
            "# Wave-2 Dynamic Pages & Newly Uncovered Logic Brief",
            f"- **Newly Uncovered Pages With Interactive Logic**: `{len(dynamic_logic_pages)}`",
            f"- **Optional AI Wave-2 Micro-Pass Command**: `qa-agent web --project \"{project_dir}\" --run-dir \"{out_dir}\" --scenarios-file \"{out_dir / 'wave2-scenarios.json'}\" --append-results --no-dynamic-expand`",
            "",
        ]
        for dlp in dynamic_logic_pages:
            dyn_md_lines.append(f"## `{dlp['path']}` (`{dlp['url']}`)")
            for nf in dlp.get("newForms", []):
                f_summary = ", ".join(
                    f"{fl.get('type','text')}:{fl.get('label') or fl.get('placeholder') or fl.get('name')}" for fl in nf.get("fields", [])[:6]
                )
                dyn_md_lines.append(f"- **Form** (`submit='{nf.get('submitText','')}'`): `{f_summary}`")
            for nm in dlp.get("newModals", []):
                m_summary = ", ".join(
                    f"{fl.get('type','text')}:{fl.get('label') or fl.get('placeholder') or fl.get('name')}" for fl in nm.get("fields", [])[:6]
                )
                dyn_md_lines.append(f"- **Modal** (click `'{nm.get('triggerButton')}'`): `{m_summary}`")
            if dlp.get("newTabs"):
                dyn_md_lines.append(f"- **SPA Tabs**: `{', '.join(dlp['newTabs'])}`")
            dyn_md_lines.append("")
        dyn_file = out_dir / "dynamic-wave-brief.md"
        dyn_file.write_text("\n".join(dyn_md_lines) + "\n", encoding="utf-8")
        dyn_brief_path = str(dyn_file)

    payload = make_engine_payload(
        engine="web_runner",
        domain="web",
        target=base_url,
        findings=findings,
        extra={
            "dynamicallyDiscoveredUrls": newly_tested_urls,
            "dynamicLogicPagesCount": len(dynamic_logic_pages),
            "dynamicWaveBriefPath": dyn_brief_path,
        },
    )
    (out_dir / "web-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def generate_reusable_scripts(project_dir: Path) -> list[str]:
    """Write zero-token reusable project scripts delegating cleanly to qa-agent CLI."""
    scripts_dir = project_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {
        "run_all.py": (
            '#!/usr/bin/env python3\n'
            '"""Zero-token full regression runner for this isolated QA project."""\n'
            'import subprocess, sys\n'
            'from pathlib import Path\n\n'
            'PROJECT_DIR = Path(__file__).resolve().parent.parent\n'
            'cmd = [sys.executable, "-m", "qa_agent", "run", "--project", str(PROJECT_DIR), *sys.argv[1:]]\n'
            'raise SystemExit(subprocess.call(cmd))\n'
        ),
        "run_web.py": (
            '#!/usr/bin/env python3\n'
            '"""Zero-token Playwright functional QA runner for this project."""\n'
            'import subprocess, sys\n'
            'from pathlib import Path\n\n'
            'PROJECT_DIR = Path(__file__).resolve().parent.parent\n'
            'cmd = [sys.executable, "-m", "qa_agent", "web", "--project", str(PROJECT_DIR), *sys.argv[1:]]\n'
            'raise SystemExit(subprocess.call(cmd))\n'
        ),
        "run_uiux.py": (
            '#!/usr/bin/env python3\n'
            '"""Zero-token multi-viewport UI/UX & WCAG audit runner for this project."""\n'
            'import subprocess, sys\n'
            'from pathlib import Path\n\n'
            'PROJECT_DIR = Path(__file__).resolve().parent.parent\n'
            'cmd = [sys.executable, "-m", "qa_agent", "uiux", "--project", str(PROJECT_DIR), *sys.argv[1:]]\n'
            'raise SystemExit(subprocess.call(cmd))\n'
        ),
    }
    created: list[str] = []
    for fname, body in files.items():
        path = scripts_dir / fname
        path.write_text(body, encoding="utf-8")
        created.append(str(path))
    return created
