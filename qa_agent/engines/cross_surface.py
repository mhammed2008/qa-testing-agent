"""Cross-Surface Dashboard -> User View (Website + Android Mobile App) Propagation & Rollback Engine.

Executes multi-surface E2E workflows (`plans/cross-surface-scenarios.json`) where an operator/admin
makes a change in a complex Dashboard (isolated admin BrowserContext) and `qa-agent` verifies live
state propagation in the end-user Website (isolated customer BrowserContext) AND/OR the end-user
Android Mobile App (live Emulator via `adb` + `uiautomator`), then runs `cleanupDashboardSteps` rollback.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from qa_agent.core.auth import build_authenticated_context_kwargs, prepare_authenticated_context
from qa_agent.core.browser_hud import clean_screenshot, install_live_hud, launch_qa_browser, live_log, resolve_visual_mode
from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.core.project import create_run_dir, load_config
from qa_agent.engines.android_apk import (
    _adb,
    _bring_app_to_foreground,
    _capture_screen_xml,
    _capture_screenshot,
    _dismiss_system_dialogs,
    _get_display_metrics,
    _wake_and_prepare_device,
    ensure_android_device,
    focus_emulator_window,
    inspect_apk,
    parse_uiautomator_xml,
)
from qa_agent.engines.web_runner import _resolve_step_url, execute_web_step, interpolate_vars


class MobileSurfaceAdapter:
    """Live Android Emulator controller for verifying Dashboard changes inside the user Mobile App."""

    def __init__(
        self,
        *,
        serial: str,
        package_name: str,
        launch_activity: str = "",
        screen_w: int = 1080,
        screen_h: int = 2400,
        density: int = 420,
    ) -> None:
        self.serial = serial
        self.package_name = package_name
        self.launch_activity = launch_activity
        self.screen_w = screen_w
        self.screen_h = screen_h
        self.density = density

    @classmethod
    def from_config(cls, cfg: dict[str, Any], *, allow_physical: bool = False) -> MobileSurfaceAdapter:
        apk_path = cfg.get("apkPath")
        pkg = ""
        act = ""
        if apk_path and Path(apk_path).exists():
            meta = inspect_apk(Path(apk_path))
            pkg = meta.get("packageName", "")
            act = meta.get("launchableActivity", "")
        mob_cfg = cfg.get("platforms", {}).get("android", {})
        pkg = mob_cfg.get("packageName") or pkg
        if not pkg:
            raise ValueError("Cannot verify user mobile app: no apkPath or platforms.android.packageName configured.")

        serial = ensure_android_device(
            avd_name=mob_cfg.get("avd"),
            allow_physical=allow_physical,
            gpu_mode=str(mob_cfg.get("gpuMode") or "swiftshader_indirect"),
        )
        _wake_and_prepare_device(serial)
        if apk_path and Path(apk_path).exists():
            _adb(serial, "install", "-r", "-g", str(Path(apk_path).resolve()), timeout=90)
        # Enable visible touch dots on Android Emulator screen so the user sees every tap & swipe live
        _adb(serial, "shell", "settings", "put", "system", "show_touches", "1")
        _dismiss_system_dialogs(serial, pkg)
        _bring_app_to_foreground(serial, pkg, act)
        focus_emulator_window()
        w, h, dens = _get_display_metrics(serial)
        return cls(serial=serial, package_name=pkg, launch_activity=act, screen_w=w, screen_h=h, density=dens)

    def dump_parsed(self) -> dict[str, Any]:
        _dismiss_system_dialogs(self.serial, self.package_name)
        xml_text = _capture_screen_xml(self.serial)
        return parse_uiautomator_xml(
            xml_text,
            screen_width=self.screen_w,
            screen_height=self.screen_h,
            density=self.density,
            target_package=self.package_name,
        )

    def relaunch(self) -> None:
        focus_emulator_window()
        _dismiss_system_dialogs(self.serial, self.package_name)
        _adb(self.serial, "shell", "am", "force-stop", self.package_name)
        time.sleep(0.4)
        if self.launch_activity:
            comp = f"{self.package_name}/{self.launch_activity}" if "/" not in self.launch_activity else self.launch_activity
            _adb(self.serial, "shell", "am", "start", "-W", "-n", comp)
        else:
            _adb(self.serial, "shell", "monkey", "-p", self.package_name, "-c", "android.intent.category.LAUNCHER", "1")
        focus_emulator_window()
        time.sleep(2.5)

    def pull_to_refresh(self) -> None:
        cx = self.screen_w // 2
        _adb(self.serial, "shell", "input", "swipe", str(cx), str(int(self.screen_h * 0.28)), str(cx), str(int(self.screen_h * 0.76)), "350")
        time.sleep(1.2)

    def scroll_down(self) -> None:
        cx = self.screen_w // 2
        _adb(self.serial, "shell", "input", "swipe", str(cx), str(int(self.screen_h * 0.75)), str(cx), str(int(self.screen_h * 0.25)), "350")
        time.sleep(1.0)

    def tap_matching(self, needle: str, *, by: str = "text") -> None:
        parsed = self.dump_parsed()
        low = needle.lower()
        for w in parsed.get("clickables", []):
            hay = w.get("resourceId", "").lower() if by == "id" else f"{w.get('text', '')} {w.get('contentDesc', '')} {w.get('label', '')}".lower()
            if low in hay:
                _adb(self.serial, "shell", "input", "tap", str(w["cx"]), str(w["cy"]))
                time.sleep(1.0)
                return
        raise AssertionError(f"Mobile clickable matching {by}='{needle}' not found on current screen.")

    def fill_input(self, target_hint: str, value: str) -> None:
        parsed = self.dump_parsed()
        low = target_hint.lower()
        chosen = None
        for inp in parsed.get("inputs", []):
            hay = f"{inp.get('label', '')} {inp.get('resourceId', '')} {inp.get('contentDesc', '')}".lower()
            if not low or low in hay:
                chosen = inp
                break
        if chosen is None and parsed.get("inputs"):
            chosen = parsed["inputs"][0]
        if chosen is None:
            raise AssertionError(f"No EditText input matching '{target_hint}' found on mobile screen.")
        _adb(self.serial, "shell", "input", "tap", str(chosen["cx"]), str(chosen["cy"]))
        time.sleep(0.3)
        safe_val = value.replace(" ", "%s")
        _adb(self.serial, "shell", "input", "text", safe_val)
        time.sleep(0.3)
        _adb(self.serial, "shell", "input", "keyevent", "111")
        time.sleep(0.4)

    def screenshot(self, out_path: Path) -> bool:
        return _capture_screenshot(self.serial, out_path)


def execute_mobile_verification_steps(
    adapter: Any,
    steps: list[dict[str, Any]],
    *,
    variables: dict[str, str],
    propagation_timeout_ms: int = 8000,
) -> None:
    """Execute Android user-view navigation, pull-to-refresh, and eventual-consistency text assertions."""
    for step in steps:
        action = step.get("action")
        if action == "relaunch_app":
            adapter.relaunch()
        elif action == "pull_to_refresh":
            adapter.pull_to_refresh()
        elif action == "scroll_down":
            adapter.scroll_down()
        elif action == "wait":
            time.sleep(int(step.get("ms", 500)) / 1000.0)
        elif action == "tap_text":
            adapter.tap_matching(interpolate_vars(step.get("value", ""), variables), by="text")
        elif action == "tap_id":
            adapter.tap_matching(interpolate_vars(step.get("value", ""), variables), by="id")
        elif action == "fill_input":
            adapter.fill_input(
                interpolate_vars(step.get("target", ""), variables),
                interpolate_vars(step.get("value", ""), variables),
            )
        elif action in ("assert_text_present", "assert_text_absent"):
            needle = interpolate_vars(step.get("contains", ""), variables).lower()
            want_present = action == "assert_text_present"
            refresh_on_retry = bool(step.get("pullToRefreshOnRetry", True))
            timeout_s = max(0.5, int(step.get("timeoutMs", propagation_timeout_ms)) / 1000.0)
            deadline = time.monotonic() + timeout_s
            attempt = 0
            last_texts: list[str] = []
            while True:
                attempt += 1
                parsed = adapter.dump_parsed()
                last_texts = [str(t) for t in parsed.get("visibleTexts", [])]
                joined = "\n".join(last_texts).lower()
                has_it = needle in joined
                if (want_present and has_it) or (not want_present and not has_it):
                    break
                if time.monotonic() >= deadline:
                    if want_present:
                        raise AssertionError(
                            f"Dashboard change '{needle}' did NOT appear in Mobile App user view within {timeout_s:.1f}s. "
                            f"Visible mobile texts: {last_texts[:8]}"
                        )
                    raise AssertionError(
                        f"Removed/disabled Dashboard value '{needle}' is STILL visible in Mobile App user view after {timeout_s:.1f}s."
                    )
                if refresh_on_retry:
                    adapter.pull_to_refresh()
                else:
                    time.sleep(0.6)
        else:
            raise ValueError(f"Unsupported mobile verification action: {action}")


def _perform_isolated_role_login(
    role_page: Any,
    login_cfg: dict[str, Any],
    *,
    base_url: str,
    variables: dict[str, str],
) -> None:
    """Authenticate a newly provisioned restricted Staff/Role user inside a fresh zero-cookie BrowserContext."""
    login_raw = interpolate_vars(login_cfg.get("url") or "/login", variables)
    login_url = _resolve_step_url(base_url, login_raw)
    username = interpolate_vars(login_cfg.get("username", ""), variables)
    password = interpolate_vars(login_cfg.get("password", ""), variables)

    role_page.goto(login_url, wait_until="domcontentloaded", timeout=15000)
    try:
        role_page.wait_for_load_state("networkidle", timeout=2500)
    except Exception:
        role_page.wait_for_timeout(250)

    # Auto-switch OTP default login tabs to Email & Password tab when needed
    if role_page.locator("input[type='password']:visible").count() == 0:
        email_tab = role_page.locator(
            "button:has-text('Email'), [role='tab']:has-text('Email'), a:has-text('Email'), "
            "button:has-text('Password'), [role='tab']:has-text('Password'), "
            "button:has-text('البريد'), [role='tab']:has-text('البريد'), a:has-text('البريد'), "
            "button:has-text('كلمة المرور'), [role='tab']:has-text('كلمة المرور')"
        )
        try:
            if email_tab.count() > 0 and email_tab.first.is_visible():
                email_tab.first.click(timeout=3000)
                role_page.wait_for_timeout(250)
        except Exception:
            pass

    user_sel = str(login_cfg.get("usernameSelector") or "")
    pass_sel = str(login_cfg.get("passwordSelector") or "")
    sub_sel = str(login_cfg.get("submitSelector") or "")

    user_loc = (
        role_page.locator(user_sel).first
        if user_sel
        else role_page.locator(
            "input[type='email']:visible, input[autocomplete='username']:visible, "
            "input[name*='email' i]:visible, input[name*='user' i]:visible, input[type='text']:visible"
        ).first
    )
    user_loc.wait_for(state="visible", timeout=10000)
    user_loc.fill(username)

    pass_loc = (
        role_page.locator(pass_sel).first
        if pass_sel
        else role_page.locator("input[type='password']:visible, input[type='password']").first
    )
    pass_loc.wait_for(state="visible", timeout=10000)
    pass_loc.fill(password)

    if sub_sel:
        role_page.locator(sub_sel).first.click(timeout=10000)
    else:
        sub_loc = role_page.locator(
            "main button[type='submit']:visible, form:not(header form):not(nav form) button[type='submit']:visible, "
            "button:has-text('Sign in'):visible, button:has-text('Login'):visible, button:has-text('تسجيل الدخول'):visible"
        )
        if sub_loc.count() > 0:
            sub_loc.first.click(timeout=10000)
        else:
            pass_loc.press("Enter")

    try:
        role_page.wait_for_load_state("networkidle", timeout=4000)
    except Exception:
        role_page.wait_for_timeout(600)


def _verify_user_web_with_polling(
    user_page: Any,
    user_context: Any,
    steps: list[dict[str, Any]],
    *,
    user_base_url: str,
    project_dir: Path,
    run_dir: Path,
    sid: str,
    headed: bool,
    captcha_mode: str,
    variables: dict[str, str],
    propagation_timeout_ms: int,
) -> str:
    """Run User Web verification steps with eventual-consistency polling/reload so async propagation settles cleanly."""
    deadline = time.monotonic() + max(0.5, propagation_timeout_ms / 1000.0)
    last_err: Exception | None = None
    target_url = user_base_url
    while True:
        try:
            for st in steps:
                res = execute_web_step(
                    user_page,
                    user_context,
                    st,
                    base_url=user_base_url,
                    project_dir=project_dir,
                    run_dir=run_dir,
                    sid=sid,
                    headed=headed,
                    captcha_mode=captcha_mode,
                    variables=variables,
                    visual_hud=headed,
                    hud_title=f"QA-Agent Live • USER WEB [{sid}]",
                )
                if res.get("targetUrl"):
                    target_url = res["targetUrl"]
            return target_url
        except Exception as exc:
            last_err = exc
            if time.monotonic() >= deadline:
                raise AssertionError(f"User Web view failed to reflect Dashboard state: {last_err}") from exc
            time.sleep(0.6)
            # If the sequence doesn't start with goto, reload current user page before retrying assertion
            if not steps or steps[0].get("action") != "goto":
                try:
                    user_page.reload(wait_until="domcontentloaded", timeout=10000)
                except Exception:
                    pass


def run_cross_surface_suite(
    project_dir: Path,
    *,
    run_dir: Path | None = None,
    headed: bool = False,
    headless: bool = False,
    slow_mo_ms: int | None = None,
    allow_physical_mobile: bool = False,
    mobile_adapter_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Execute Dashboard -> User View (Website & Mobile App) propagation scenarios with isolated sessions & rollback."""
    cfg = load_config(project_dir)
    is_headed, eff_slow = resolve_visual_mode(cfg, headed_flag=headed, headless_flag=headless, slow_mo_override=slow_mo_ms)
    dashboard_url = str(cfg.get("dashboardUrl") or cfg.get("baseUrl") or "").strip()
    user_base_url = str(cfg.get("baseUrl") or dashboard_url).strip()
    out_dir = run_dir or create_run_dir(project_dir)
    shot_dir = out_dir / "screenshots" / "cross-surface"
    shot_dir.mkdir(parents=True, exist_ok=True)

    plan_file = project_dir / "plans" / "cross-surface-scenarios.json"
    scenarios: list[dict[str, Any]] = []
    if plan_file.exists():
        raw = json.loads(plan_file.read_text(encoding="utf-8"))
        scenarios = raw.get("scenarios", []) if isinstance(raw, dict) else raw

    if not scenarios or not dashboard_url:
        payload = make_engine_payload(
            engine="cross_surface",
            domain="web",
            target=dashboard_url,
            findings=[],
        )
        (out_dir / "cross-surface-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is required. Install with: pip install -e .[web] && playwright install chromium") from exc

    dash_cfg = cfg.get("platforms", {}).get("dashboard", {})
    default_poll_ms = int(dash_cfg.get("propagationTimeoutMs", 8000))
    rollback_enabled = bool(dash_cfg.get("rollbackAfterTest", True))
    captcha_mode = cfg.get("captcha", {}).get("mode", "passive-verify")

    findings: list[dict[str, Any]] = []
    mobile_adapter: Any = None

    with sync_playwright() as p:
        browser = launch_qa_browser(p, cfg, headed=is_headed, slow_mo_ms=eff_slow)

        # Strictly isolated BrowserContexts: Admin/Dashboard session NEVER shares cookies/tokens/storage with Customer session!
        dash_ctx_kwargs = build_authenticated_context_kwargs(
            project_dir, cfg, surface="dashboard", viewport={"width": 1440, "height": 900}
        )
        dash_context = browser.new_context(**dash_ctx_kwargs)
        prepare_authenticated_context(dash_context, project_dir, cfg, surface="dashboard")
        install_live_hud(dash_context, enabled=is_headed, surface_label="ADMIN DASHBOARD", accent_color="#a855f7")
        dash_page = dash_context.new_page()

        user_ctx_kwargs = build_authenticated_context_kwargs(
            project_dir, cfg, surface="user", viewport={"width": 1280, "height": 860}
        )
        user_context = browser.new_context(**user_ctx_kwargs)
        prepare_authenticated_context(user_context, project_dir, cfg, surface="user")
        install_live_hud(user_context, enabled=is_headed, surface_label="CUSTOMER USER VIEW", accent_color="#22c55e")
        user_page = user_context.new_page()

        for idx, sc in enumerate(scenarios, start=1):
            sid = str(sc.get("id", f"XSURF-{idx:03d}"))
            title = str(sc.get("title", sid))
            severity = str(sc.get("severity", "CRITICAL"))
            poll_ms = int(sc.get("propagationTimeoutMs", default_poll_ms))
            runtime_vars: dict[str, str] = {
                "RUN_TOKEN": f"QASYNC-{int(time.time() * 1000) % 1000000}-{idx}",
            }
            runtime_vars.update({str(k): str(v) for k, v in (sc.get("vars") or {}).items()})

            dash_steps = sc.get("dashboardSteps") or []
            pre_user_steps = sc.get("preUserWebSteps") or []
            verify_role_block = sc.get("verifyRoleWeb")
            verify_web_steps = sc.get("verifyUserWeb") or []
            verify_mob_steps = sc.get("verifyUserMobile") or []
            cleanup_steps = sc.get("cleanupDashboardSteps") or []

            start = time.monotonic()
            dash_errors: list[str] = []
            dash_asset_errors: list[str] = []

            def on_dash_resp(res: Any) -> None:
                if res.status >= 500:
                    entry = f"{res.status} {res.request.method} {res.url[:100]}"
                    if res.request.resource_type in ("document", "xhr", "fetch"):
                        dash_errors.append(entry)
                    else:
                        dash_asset_errors.append(entry)

            dash_page.on("response", on_dash_resp)
            dash_shot_rel = f"screenshots/cross-surface/{sid}-1-dashboard.png"
            cleanup_ok = True
            dash_mutation_ok = False

            try:
                # Stage A: Optional pre-mutation user baseline check/capture
                for pst in pre_user_steps:
                    execute_web_step(
                        user_page,
                        user_context,
                        pst,
                        base_url=user_base_url,
                        project_dir=project_dir,
                        run_dir=out_dir,
                        sid=sid,
                        headed=is_headed,
                        captcha_mode=captcha_mode,
                        variables=runtime_vars,
                        visual_hud=is_headed,
                        hud_title=f"QA-Agent Live • USER BASELINE [{sid}]",
                    )

                # Stage B: Execute Admin/Merchant Dashboard Mutation
                for dst in dash_steps:
                    step_out = execute_web_step(
                        dash_page,
                        dash_context,
                        dst,
                        base_url=dashboard_url,
                        project_dir=project_dir,
                        run_dir=out_dir,
                        sid=sid,
                        headed=is_headed,
                        captcha_mode=captcha_mode,
                        variables=runtime_vars,
                        visual_hud=is_headed,
                        hud_title=f"QA-Agent Live • ADMIN DASHBOARD [{sid}]",
                    )
                    if step_out.get("blockedReason"):
                        findings.append(
                            Finding(
                                id=sid,
                                domain="web",
                                engine="cross_surface",
                                title=title,
                                severity=severity,
                                status="BLOCKED",
                                target=dashboard_url,
                                actual=step_out["blockedReason"],
                                duration_ms=int((time.monotonic() - start) * 1000),
                            ).to_dict()
                        )
                        break
                else:
                    if dash_errors:
                        raise AssertionError(f"Dashboard HTTP 5xx during mutation: {dash_errors[:2]}")
                    clean_screenshot(dash_page, path=out_dir / dash_shot_rel, full_page=True)
                    dash_mutation_ok = True

                # Stage B2: Dynamic RBAC Role Provisioning & Isolated Multi-Role Login Verification
                if dash_mutation_ok and verify_role_block:
                    role_start = time.monotonic()
                    role_shot_rel = f"screenshots/cross-surface/{sid}-role-rbac.png"
                    role_cfg = verify_role_block if isinstance(verify_role_block, dict) else {"steps": verify_role_block}
                    role_label = interpolate_vars(str(role_cfg.get("roleName") or "Provisioned Staff Role"), runtime_vars)
                    role_steps = role_cfg.get("steps") or []
                    role_ctx = browser.new_context(viewport={"width": 1366, "height": 860})
                    install_live_hud(role_ctx, enabled=is_headed, surface_label=f"RBAC ROLE • {role_label[:28]}", accent_color="#06b6d4")
                    role_page = role_ctx.new_page()
                    try:
                        if isinstance(role_cfg.get("login"), dict):
                            _perform_isolated_role_login(
                                role_page,
                                role_cfg["login"],
                                base_url=user_base_url or dashboard_url,
                                variables=runtime_vars,
                            )
                        for rst in role_steps:
                            execute_web_step(
                                role_page,
                                role_ctx,
                                rst,
                                base_url=dashboard_url,
                                project_dir=project_dir,
                                run_dir=out_dir,
                                sid=f"{sid}-RBAC",
                                headed=is_headed,
                                captcha_mode=captcha_mode,
                                variables=runtime_vars,
                                visual_hud=is_headed,
                                hud_title=f"QA-Agent Live • RBAC ROLE [{sid}]",
                            )
                        clean_screenshot(role_page, path=out_dir / role_shot_rel, full_page=True)
                        findings.append(
                            Finding(
                                id=f"{sid}-RBAC" if (verify_web_steps or verify_mob_steps) else sid,
                                domain="security",
                                engine="cross_surface",
                                title=f"[Dynamic RBAC Role Matrix] {title}",
                                severity="INFO",
                                status="PASS",
                                target=f"{dashboard_url} (role='{role_label}')",
                                expected=str(sc.get("expected", "Provisioned role enforces allowed (200) and forbidden (403/hidden) boundaries.")),
                                actual=f"Verified live login & permission boundaries for '{role_label}' in {int((time.monotonic() - role_start) * 1000)}ms.",
                                evidence=role_shot_rel,
                                duration_ms=int((time.monotonic() - start) * 1000),
                                meta={"dashboardEvidence": dash_shot_rel, "vars": runtime_vars},
                            ).to_dict()
                        )
                    except Exception as rexc:
                        try:
                            clean_screenshot(role_page, path=out_dir / role_shot_rel, full_page=True)
                        except Exception:
                            pass
                        findings.append(
                            Finding(
                                id=f"{sid}-RBAC" if (verify_web_steps or verify_mob_steps) else sid,
                                domain="security",
                                engine="cross_surface",
                                title=f"[Dynamic RBAC Role Matrix] {title}",
                                severity="CRITICAL",
                                status="FAIL",
                                target=f"{dashboard_url} (role='{role_label}')",
                                expected=str(sc.get("expected", "Provisioned role enforces allowed (200) and forbidden (403/hidden) boundaries.")),
                                actual=str(rexc)[:320],
                                evidence=role_shot_rel,
                                remediation="Verify server-side RBAC middleware, permission assignment, and unauthorized route/action blocking.",
                                duration_ms=int((time.monotonic() - start) * 1000),
                                meta={"dashboardEvidence": dash_shot_rel, "vars": runtime_vars},
                            ).to_dict()
                        )
                    finally:
                        role_ctx.close()

                # Stage C1: Verify propagation in isolated Customer/User Web View
                if dash_mutation_ok and verify_web_steps:
                    web_start = time.monotonic()
                    web_shot_rel = f"screenshots/cross-surface/{sid}-2-user-web.png"
                    try:
                        verified_url = _verify_user_web_with_polling(
                            user_page,
                            user_context,
                            verify_web_steps,
                            user_base_url=user_base_url,
                            project_dir=project_dir,
                            run_dir=out_dir,
                            sid=sid,
                            headed=is_headed,
                            captcha_mode=captcha_mode,
                            variables=runtime_vars,
                            propagation_timeout_ms=poll_ms,
                        )
                        clean_screenshot(user_page, path=out_dir / web_shot_rel, full_page=True)
                        findings.append(
                            Finding(
                                id=f"{sid}-WEB" if verify_mob_steps else sid,
                                domain="web",
                                engine="cross_surface",
                                title=f"[Dashboard -> User Web] {title}",
                                severity="INFO",
                                status="PASS",
                                target=f"{dashboard_url} -> {verified_url}",
                                expected=str(sc.get("expected", "Dashboard mutation propagates accurately to User Web view.")),
                                actual=f"Verified live propagation on User Web in {int((time.monotonic() - web_start) * 1000)}ms.",
                                evidence=web_shot_rel,
                                duration_ms=int((time.monotonic() - start) * 1000),
                                meta={"dashboardEvidence": dash_shot_rel, "vars": runtime_vars, "asset5xx": dash_asset_errors[:5]},
                            ).to_dict()
                        )
                    except Exception as wexc:
                        try:
                            clean_screenshot(user_page, path=out_dir / web_shot_rel, full_page=True)
                        except Exception:
                            pass
                        findings.append(
                            Finding(
                                id=f"{sid}-WEB" if verify_mob_steps else sid,
                                domain="web",
                                engine="cross_surface",
                                title=f"[Dashboard -> User Web] {title}",
                                severity=severity,
                                status="FAIL",
                                target=f"{dashboard_url} -> {user_base_url}",
                                expected=str(sc.get("expected", "Dashboard mutation propagates accurately to User Web view.")),
                                actual=str(wexc)[:320],
                                evidence=web_shot_rel,
                                remediation="Inspect API cache invalidation, webhook/queue consumers, or multi-tenant state sync between Dashboard and User Web.",
                                duration_ms=int((time.monotonic() - start) * 1000),
                                meta={"dashboardEvidence": dash_shot_rel, "vars": runtime_vars, "asset5xx": dash_asset_errors[:5]},
                            ).to_dict()
                        )

                # Stage C2: Verify propagation in Customer/User Android Mobile App View
                if dash_mutation_ok and verify_mob_steps:
                    # Park heavy background Chrome pages on about:blank to free Windows GPU/RAM headroom for Android Emulator
                    try:
                        user_page.goto("about:blank", timeout=3000)
                    except Exception:
                        pass
                    mob_start = time.monotonic()
                    mob_shot_rel = f"screenshots/cross-surface/{sid}-3-user-mobile.png"
                    try:
                        if mobile_adapter is None:
                            if mobile_adapter_factory is not None:
                                mobile_adapter = mobile_adapter_factory()
                            else:
                                mobile_adapter = MobileSurfaceAdapter.from_config(cfg, allow_physical=allow_physical_mobile)
                        execute_mobile_verification_steps(
                            mobile_adapter,
                            verify_mob_steps,
                            variables=runtime_vars,
                            propagation_timeout_ms=poll_ms,
                        )
                        mobile_adapter.screenshot(out_dir / mob_shot_rel)
                        findings.append(
                            Finding(
                                id=f"{sid}-MOBILE" if verify_web_steps else sid,
                                domain="mobile",
                                engine="cross_surface",
                                title=f"[Dashboard -> Mobile App] {title}",
                                severity="INFO",
                                status="PASS",
                                target=f"{dashboard_url} -> android:{getattr(mobile_adapter, 'package_name', 'app')}",
                                expected=str(sc.get("expected", "Dashboard mutation propagates accurately to User Mobile App.")),
                                actual=f"Verified live propagation on Android Mobile App in {int((time.monotonic() - mob_start) * 1000)}ms.",
                                evidence=mob_shot_rel,
                                duration_ms=int((time.monotonic() - start) * 1000),
                                meta={"dashboardEvidence": dash_shot_rel, "vars": runtime_vars, "asset5xx": dash_asset_errors[:5]},
                            ).to_dict()
                        )
                    except Exception as mexc:
                        if mobile_adapter is not None:
                            try:
                                mobile_adapter.screenshot(out_dir / mob_shot_rel)
                            except Exception:
                                pass
                        findings.append(
                            Finding(
                                id=f"{sid}-MOBILE" if verify_web_steps else sid,
                                domain="mobile",
                                engine="cross_surface",
                                title=f"[Dashboard -> Mobile App] {title}",
                                severity=severity,
                                status="FAIL",
                                target=f"{dashboard_url} -> android",
                                expected=str(sc.get("expected", "Dashboard mutation propagates accurately to User Mobile App.")),
                                actual=str(mexc)[:320],
                                evidence=mob_shot_rel if (out_dir / mob_shot_rel).exists() else dash_shot_rel,
                                remediation="Check mobile API payload caching, GraphQL/REST sync, or pull-to-refresh state refresh in Android app.",
                                duration_ms=int((time.monotonic() - start) * 1000),
                                meta={"dashboardEvidence": dash_shot_rel, "vars": runtime_vars, "asset5xx": dash_asset_errors[:5]},
                            ).to_dict()
                        )

                # Dashboard-only complex control-plane scenario (no user-surface or role-matrix block attached)
                if dash_mutation_ok and not verify_web_steps and not verify_mob_steps and not verify_role_block:
                    findings.append(
                        Finding(
                            id=sid,
                            domain="web",
                            engine="cross_surface",
                            title=f"[Dashboard Control Plane] {title}",
                            severity="INFO",
                            status="PASS",
                            target=dashboard_url,
                            expected=str(sc.get("expected", "Dashboard workflow completes cleanly without 5xx or stuck loaders.")),
                            actual="Dashboard control-plane steps succeeded.",
                            evidence=dash_shot_rel,
                            duration_ms=int((time.monotonic() - start) * 1000),
                            meta={"vars": runtime_vars},
                        ).to_dict()
                    )

            except Exception as dexc:
                try:
                    dash_page.screenshot(path=str(out_dir / dash_shot_rel), full_page=True)
                except Exception:
                    pass
                findings.append(
                    Finding(
                        id=sid,
                        domain="web",
                        engine="cross_surface",
                        title=f"[Dashboard Mutation Failed] {title}",
                        severity=severity,
                        status="FAIL",
                        target=dashboard_url,
                        expected="Dashboard step executes cleanly before checking user view.",
                        actual=str(dexc)[:320],
                        evidence=dash_shot_rel if (out_dir / dash_shot_rel).exists() else "",
                        duration_ms=int((time.monotonic() - start) * 1000),
                    ).to_dict()
                )
            finally:
                dash_page.remove_listener("response", on_dash_resp)
                # Stage D: Automatic Rollback / Cleanup in Dashboard Context
                if rollback_enabled and cleanup_steps:
                    try:
                        for cst in cleanup_steps:
                            execute_web_step(
                                dash_page,
                                dash_context,
                                cst,
                                base_url=dashboard_url,
                                project_dir=project_dir,
                                run_dir=out_dir,
                                sid=f"{sid}-cleanup",
                                headed=is_headed,
                                captcha_mode=captcha_mode,
                                variables=runtime_vars,
                                visual_hud=is_headed,
                                hud_title=f"QA-Agent Live • ROLLBACK [{sid}]",
                            )
                    except Exception:
                        cleanup_ok = False
                if not cleanup_ok and findings:
                    findings[-1].setdefault("meta", {})["cleanupRollbackFailed"] = True

        dash_context.close()
        user_context.close()
        browser.close()

    payload = make_engine_payload(
        engine="cross_surface",
        domain="web",
        target=f"{dashboard_url} -> {user_base_url}",
        findings=findings,
        extra={
            "dashboardUrl": dashboard_url,
            "userBaseUrl": user_base_url,
            "scenariosExecuted": len(scenarios),
        },
    )
    (out_dir / "cross-surface-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
