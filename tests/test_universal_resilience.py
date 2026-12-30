"""Universal resilience tests across arbitrary mobile frameworks, OS locales, web stacks, and languages:
1. Language-independent AOSP resource-id ANR & runtime-permission dialog dismissal (works in Japanese, Spanish, Arabic, English)
2. Strict `target_package` isolation excluding Gboard keyboard, notification overlays, and system UI nodes
3. Structural navigation-tab detection across Jetpack Compose, Material BottomNavigationView, TabLayout, and Flutter
4. Multilingual `<html lang="...">` copy/spelling awareness (Spanish, Turkish, English)
5. Framework-standard JS-readable double-submit CSRF cookies (`XSRF-TOKEN`, `csrftoken`, `_csrf`) vs `HttpOnly` session cookies
6. Resilient Cross-Surface mobile sync when background static asset prefetches return 5xx
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from qa_agent.core.project import create_run_dir, init_project
from qa_agent.engines.android_apk import (
    _dismiss_system_dialogs,
    _is_safe_tap,
    parse_uiautomator_xml,
)
from qa_agent.engines.api_security import _check_security_headers
from qa_agent.engines.copy_spelling import analyze_text_blocks
from qa_agent.engines.cross_surface import run_cross_surface_suite


def test_universal_package_isolation_and_cross_framework_nav_tab_detection() -> None:
    # Includes Android system dialog, Gboard soft-keyboard keys, Material BottomNav, and Flutter/Compose tabs
    mixed_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node package="android" text="システム UI は応答していません" resource-id="android:id/alertTitle" class="android.widget.TextView" clickable="false" enabled="true" bounds="[100,1100][1180,1250]" />
      <node package="android" text="待機" resource-id="android:id/aerr_wait" class="android.widget.Button" clickable="true" enabled="true" bounds="[180,1550][1100,1690]" />
      <node package="com.google.android.inputmethod.latin" text="Q" class="android.widget.Button" clickable="true" enabled="true" bounds="[20,1900][120,2040]" />
      <node package="com.acme.shop" text="Catalog" resource-id="com.acme.shop:id/bottom_nav_catalog" class="android.widget.FrameLayout" clickable="true" enabled="true" bounds="[270,2200][540,2380]" />
      <node package="com.acme.shop" text="" content-desc="Orders&#10;Tab 3 of 5" class="android.view.View" clickable="true" enabled="true" bounds="[540,2200][810,2380]" />
      <node package="com.acme.shop" text="Share via WhatsApp" class="android.widget.Button" clickable="true" enabled="true" bounds="[48,1800][420,1940]" />
    </hierarchy>"""

    parsed = parse_uiautomator_xml(
        mixed_xml,
        screen_width=1080,
        screen_height=2400,
        density=420,
        target_package="com.acme.shop",
    )
    # Neither Japanese System UI nodes nor Gboard keyboard key 'Q' leak into app widgets!
    assert "システム UI は応答していません" not in parsed["visibleTexts"]
    labels = [c["label"] for c in parsed["clickables"]]
    assert "待機" not in labels and "Q" not in labels

    # Both Material resource-id bottom_nav and Compose/Flutter "Tab 3 of 5" are recognized structurally as nav tabs
    nav_tabs = [c for c in parsed["clickables"] if c.get("isNavTab")]
    assert len(nav_tabs) == 2

    # External-intent button skipped safely
    ext_btn = [c for c in parsed["clickables"] if "WhatsApp" in c["label"]][0]
    assert _is_safe_tap(ext_btn) is False


def test_aosp_resource_id_dialog_dismissal_is_language_independent() -> None:
    # Japanese OS locale ANR on an external browser package (`org.mozilla.firefox`) — zero English text!
    jp_anr_xml = """<?xml version='1.0' encoding='UTF-8' ?>
    <hierarchy rotation="0">
      <node package="android" text="Firefox は応答していません" resource-id="android:id/alertTitle" bounds="[100,1100][1180,1250]" />
      <node package="android" text="アプリを閉じる" resource-id="android:id/aerr_close" bounds="[200,1400][1000,1520]" />
      <node package="android" text="待機" resource-id="android:id/aerr_wait" bounds="[200,1540][1000,1660]" />
    </hierarchy>"""

    adb_calls: list[tuple[str, ...]] = []

    def fake_adb(serial: str, *args: str, timeout: int = 25):
        adb_calls.append(args)

        class _Proc:
            returncode = 0
            stdout = jp_anr_xml if "cat" in args else ""
            stderr = ""

        return _Proc()

    with (
        patch("qa_agent.engines.android_apk._adb", side_effect=fake_adb),
        patch("qa_agent.engines.android_apk._current_activity", return_value=("org.mozilla.firefox", ".App")),
        patch("time.sleep"),
    ):
        dismissed = _dismiss_system_dialogs("emulator-5554", "com.acme.shop")
        assert dismissed is True
        # Detected via AOSP `android:id/aerr_close` and force-stopped the arbitrary external package `org.mozilla.firefox`!
        assert ("shell", "input", "tap", "600", "1460") in adb_calls
        assert ("shell", "am", "force-stop", "org.mozilla.firefox") in adb_calls


def test_multilingual_copy_audit_does_not_flag_non_english_locales_as_english_typos() -> None:
    # Valid Turkish prose (not in pyspellchecker languages) must NOT be checked against English dictionary,
    # while universal template/placeholder leaks (`{{user_name}}`) ARE still caught!
    tr_clean = ["Sepetinizde ürün bulunmamaktadır. Alışverişe devam edin."]
    assert analyze_text_blocks(tr_clean, target="https://shop.example.tr", lang="tr-TR") == []

    tr_leak = ["Merhaba {{customer_name}}, auth.checkout.submit"]
    leaks = analyze_text_blocks(tr_leak, target="https://shop.example.tr", lang="tr")
    assert len(leaks) == 2

    # Valid Spanish prose with accents ('tecnología', 'técnico') passes under lang="es-ES" without splitting accented words
    es_clean = ["Bienvenido a nuestro sistema de tecnología y soporte técnico."]
    assert analyze_text_blocks(es_clean, target="https://shop.example.es", lang="es-ES") == []


def test_standard_double_submit_csrf_cookies_allowed_without_httponly() -> None:
    res = {
        "status": 200,
        "headers": {
            "x-content-type-options": "nosniff",
            "content-security-policy": "default-src 'self'",
            "x-frame-options": "SAMEORIGIN",
            "strict-transport-security": "max-age=31536000",
        },
        "setCookies": [
            "XSRF-TOKEN=abc; Path=/; Secure; SameSite=Lax",
            "csrftoken=def; Path=/; Secure; SameSite=Lax",
            "app_session=xyz; Path=/; Secure; SameSite=Lax",
        ],
        "text": "{}",
    }
    findings = _check_security_headers("https://app.example.com", res, 0, probe_cors=False)
    titles = [f.title for f in findings]
    assert not any("XSRF-TOKEN" in t or "csrftoken" in t for t in titles)
    sess_hit = [f for f in findings if "app_session" in f.title]
    assert len(sess_hit) == 1 and sess_hit[0].severity == "HIGH"


def test_background_static_asset_5xx_does_not_abort_cross_surface_mobile_sync(
    tmp_path: Path, fixture_server: str
) -> None:
    info = init_project(
        tmp_path,
        name="universal-sync",
        base_url=f"{fixture_server}/store",
        dashboard_url=f"{fixture_server}/admin",
        env="local",
    )
    pdir = Path(info["projectDir"])
    mobile_checked = {"ran": False}

    class _MobileStub:
        package_name = "com.acme.shop"

        def pull_to_refresh(self) -> None:
            mobile_checked["ran"] = True

        def dump_parsed(self) -> dict[str, object]:
            return {"visibleTexts": ["Starter Plan"], "clickables": [], "inputs": []}

        def screenshot(self, out_path: Path) -> bool:
            Image.new("RGB", (100, 180), (10, 20, 40)).save(out_path)
            return True

    cross_plan = {
        "version": 3,
        "scenarios": [
            {
                "id": "XSURF-UNIV-1",
                "title": "Dashboard loads & verifies Mobile App cleanly",
                "severity": "CRITICAL",
                "dashboardSteps": [
                    {"action": "goto", "url": "/admin"},
                    {"action": "assert_text", "contains": "Merchant Control Center"},
                ],
                "verifyUserMobile": [
                    {"action": "pull_to_refresh"},
                    {"action": "assert_text_present", "contains": "Starter Plan"},
                ],
            }
        ],
    }
    (pdir / "plans" / "cross-surface-scenarios.json").write_text(json.dumps(cross_plan, indent=2), encoding="utf-8")
    run_dir = create_run_dir(pdir, "run-univ")
    out = run_cross_surface_suite(pdir, run_dir=run_dir, mobile_adapter_factory=_MobileStub)
    assert mobile_checked["ran"] is True
    assert out["summary"]["statuses"]["PASS"] == 1
