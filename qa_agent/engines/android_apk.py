"""Zero-code black-box Android APK testing engine (auto-emulator, install, crawl, UI/UX, spelling & crash detection)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import deque
from pathlib import Path
from typing import Any

from qa_agent.core.browser_hud import live_log
from qa_agent.core.models import Finding, make_engine_payload, utc_now_iso
from qa_agent.core.project import create_run_dir, load_config, slugify
from qa_agent.engines.copy_spelling import analyze_text_blocks

DESTRUCTIVE_KEYWORDS: tuple[str, ...] = (
    # Universal destructive / account / payment actions (multi-language fallback hints)
    "delete", "remove", "uninstall", "pay", "purchase", "buy now", "place order",
    "confirm payment", "transfer", "send money", "logout", "log out", "sign out",
    "deactivate", "erase", "reset", "factory", "close app", "force stop",
    "eliminar", "borrar", "cerrar sesión", "supprimer", "déconnexion", "löschen", "abmelden",
    "حذف", "إزالة", "تسجيل الخروج", "تسجيل خروج", "خروج", "إلغاء الحساب",
    "ادفع", "تأكيد الطلب", "إتمام الطلب", "شراء الآن",
    # Common external-intent openers (supplemented at runtime by dynamic external-package quarantine)
    "whatsapp", "واتساب", "واتس اب", "واتسآب", "telegram", "تليجرام",
    "facebook", "instagram", "tiktok", "twitter", "snapchat", "linkedin", "youtube",
    "call ", "dial", "tel:", "mailto:", "اتصال", "اتصل بنا", "share", "مشاركة", "rate app", "تقييم التطبيق",
)

# Android AOSP resource-ids for OS-level ANR, crash, and runtime permission dialogs (100% language-independent)
AOSP_WAIT_IDS: tuple[str, ...] = ("android:id/aerr_wait",)
AOSP_CLOSE_IDS: tuple[str, ...] = ("android:id/aerr_close", "android:id/aerr_restart")
AOSP_PERMISSION_ALLOW_IDS: tuple[str, ...] = (
    "com.android.permissioncontroller:id/permission_allow_foreground_only_button",
    "com.android.permissioncontroller:id/permission_allow_one_time_button",
    "com.android.permissioncontroller:id/permission_allow_button",
    "com.android.packageinstaller:id/permission_allow_button",
)

ANR_OR_CRASH_MARKERS: tuple[str, ...] = (
    "isn't responding",
    "keeps stopping",
    "لا يستجيب",
    "توقف التطبيق",
)

NAV_TAB_INDEX_RE = re.compile(r"\b\d+\s*(?:of|/|\sمن\s)\s*\d+\b", re.IGNORECASE)

BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def _android_sdk_root() -> Path:
    env_sdk = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
    if env_sdk and Path(env_sdk).exists():
        return Path(env_sdk)
    return Path.home() / "AppData" / "Local" / "Android" / "Sdk"


def find_adb() -> str:
    found = shutil.which("adb")
    if found:
        return found
    candidate = _android_sdk_root() / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
    if candidate.exists():
        return str(candidate)
    raise FileNotFoundError("adb executable not found in PATH or ANDROID_SDK_ROOT.")


def find_emulator() -> str | None:
    found = shutil.which("emulator")
    if found:
        return found
    candidate = _android_sdk_root() / "emulator" / ("emulator.exe" if os.name == "nt" else "emulator")
    return str(candidate) if candidate.exists() else None


def find_aapt2() -> str | None:
    found = shutil.which("aapt2")
    if found:
        return found
    bt_dir = _android_sdk_root() / "build-tools"
    if bt_dir.exists():
        exe = "aapt2.exe" if os.name == "nt" else "aapt2"
        versions = sorted(bt_dir.iterdir(), key=lambda p: p.name, reverse=True)
        for v in versions:
            cand = v / exe
            if cand.exists():
                return str(cand)
    return None


def inspect_apk(apk_path: Path) -> dict[str, Any]:
    """Extract package name, version, launcher activity, and permissions from an APK without source code."""
    apk = apk_path.resolve()
    if not apk.exists():
        raise FileNotFoundError(f"APK file not found: {apk}")

    info: dict[str, Any] = {
        "apkPath": str(apk),
        "sizeBytes": apk.stat().st_size,
        "packageName": "",
        "versionName": "",
        "versionCode": "",
        "appLabel": "",
        "launchableActivity": "",
        "minSdk": "",
        "targetSdk": "",
        "permissions": [],
    }

    aapt2 = find_aapt2()
    if aapt2:
        proc = subprocess.run([aapt2, "dump", "badging", str(apk)], capture_output=True, text=True, check=False)
        out = proc.stdout or ""
        m_pkg = re.search(r"package:\s+name='([^']+)'(?:\s+versionCode='([^']*)')?(?:\s+versionName='([^']*)')?", out)
        if m_pkg:
            info["packageName"] = m_pkg.group(1)
            info["versionCode"] = m_pkg.group(2) or ""
            info["versionName"] = m_pkg.group(3) or ""
        m_act = re.search(r"launchable-activity:\s+name='([^']+)'", out)
        if m_act:
            info["launchableActivity"] = m_act.group(1)
        m_lbl = re.search(r"application-label:'([^']+)'", out)
        if m_lbl:
            info["appLabel"] = m_lbl.group(1)
        m_min = re.search(r"sdkVersion:'([^']+)'", out)
        if m_min:
            info["minSdk"] = m_min.group(1)
        m_tgt = re.search(r"targetSdkVersion:'([^']+)'", out)
        if m_tgt:
            info["targetSdk"] = m_tgt.group(1)
        info["permissions"] = re.findall(r"uses-permission:\s+name='([^']+)'", out)

    if not info["packageName"]:
        # Fallback using androguard if installed
        try:
            from androguard.core.apk import APK  # type: ignore

            parsed = APK(str(apk))
            info["packageName"] = parsed.get_package() or ""
            info["versionName"] = str(parsed.get_androidversion_name() or "")
            info["versionCode"] = str(parsed.get_androidversion_code() or "")
            info["appLabel"] = str(parsed.get_app_name() or "")
            info["launchableActivity"] = parsed.get_main_activity() or ""
            info["permissions"] = list(parsed.get_permissions() or [])
        except Exception:
            if not zipfile.is_zipfile(apk):
                raise ValueError(f"File is not a valid APK archive: {apk}")

    return info


def _ensure_adb_server_healthy() -> str:
    """Ensure ADB daemon is running and reconnect any half-dead/offline emulator sockets before automation."""
    adb = find_adb()
    try:
        subprocess.run([adb, "start-server"], capture_output=True, text=True, timeout=12, check=False)
        proc = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=10, check=False)
        out = proc.stdout or ""
        if proc.returncode != 0 or "\toffline" in out:
            subprocess.run([adb, "reconnect", "offline"], capture_output=True, text=True, timeout=8, check=False)
            time.sleep(1.0)
            proc2 = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=10, check=False)
            if proc2.returncode != 0:
                subprocess.run([adb, "kill-server"], capture_output=True, text=True, timeout=8, check=False)
                subprocess.run([adb, "start-server"], capture_output=True, text=True, timeout=12, check=False)
    except Exception:
        pass
    return adb


def list_connected_devices() -> list[str]:
    adb = _ensure_adb_server_healthy()
    proc = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=10, check=False)
    serials: list[str] = []
    for line in (proc.stdout or "").splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def list_avds() -> list[str]:
    emu = find_emulator()
    if not emu:
        return []
    proc = subprocess.run([emu, "-list-avds"], capture_output=True, text=True, timeout=10, check=False)
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


def build_emulator_launch_cmd(
    emu_path: str,
    avd_name: str,
    *,
    gpu_mode: str = "swiftshader_indirect",
) -> list[str]:
    """Build crash-resistant Windows/Linux/macOS Android Emulator CLI flags.

    Prevents the top Windows emulator crash loops:
      - `-no-snapshot-load -no-snapshot-save`: bypasses corrupted Quick-Boot memory snapshots
      - `-feature -Vulkan -gpu swiftshader_indirect`: avoids Windows Intel/AMD/Nvidia Vulkan/gfxstream driver crashes
      - `-no-boot-anim -no-audio`: prevents boot-animation thread freezes & Windows missing audio-endpoint exceptions
    """
    eff_gpu = (gpu_mode or "swiftshader_indirect").strip()
    return [
        emu_path,
        "-avd",
        avd_name,
        "-no-snapshot-load",
        "-no-snapshot-save",
        "-no-boot-anim",
        "-no-audio",
        "-feature",
        "-Vulkan",
        "-gpu",
        eff_gpu,
    ]


def _is_emulator_responsive(adb: str, serial: str) -> bool:
    """Verify emulator has completed OS + Package Manager boot and responds to shell commands without hanging."""
    try:
        boot = subprocess.run(
            [adb, "-s", serial, "shell", "getprop", "sys.boot_completed"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if boot.stdout.strip() != "1":
            return False
        pm = subprocess.run(
            [adb, "-s", serial, "shell", "pm", "path", "android"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return "package:" in (pm.stdout or "")
    except Exception:
        return False


def ensure_android_device(
    *,
    avd_name: str | None = None,
    boot_timeout_sec: int = 150,
    allow_physical: bool = False,
    gpu_mode: str = "swiftshader_indirect",
) -> str:
    """Return a healthy adb device serial (emulators only by default), cold-booting with crash-proof GPU flags & auto-retry."""
    adb = _ensure_adb_server_healthy()
    devices = list_connected_devices()
    emulators = [d for d in devices if d.startswith("emulator-")]
    for em_ser in emulators:
        if _is_emulator_responsive(adb, em_ser):
            # Clear any hung stale uiautomator process from prior runs
            subprocess.run([adb, "-s", em_ser, "shell", "pkill", "-f", "uiautomator"], capture_output=True, timeout=5, check=False)
            return em_ser
        # Frozen/unresponsive existing emulator -> shut it down cleanly so fresh cold boot succeeds
        live_log(f"Android [{em_ser}] ⚠ Existing emulator is unresponsive; killing stale instance before clean cold boot...")
        subprocess.run([adb, "-s", em_ser, "emu", "kill"], capture_output=True, timeout=8, check=False)
        time.sleep(2.0)

    if allow_physical:
        phys = [d for d in devices if not d.startswith("emulator-")]
        if phys:
            return phys[0]

    emu = find_emulator()
    avds = list_avds()
    if not emu or not avds:
        if devices and not allow_physical:
            raise RuntimeError(
                f"Refusing to run automated APK taps on physical device(s) {devices} without --allow-physical; "
                "no emulator running and no AVDs available to boot."
            )
        raise RuntimeError("No running Android emulator found and no AVDs available to boot.")

    chosen_avd = avd_name if (avd_name and avd_name in avds) else avds[0]
    gpu_attempts: list[str] = []
    for candidate_gpu in (gpu_mode or "swiftshader_indirect", "swiftshader_indirect", "angle_indirect"):
        if candidate_gpu not in gpu_attempts:
            gpu_attempts.append(candidate_gpu)

    per_attempt_timeout = max(45, boot_timeout_sec // min(2, len(gpu_attempts)))
    for attempt_idx, g_mode in enumerate(gpu_attempts[:2], start=1):
        cmd = build_emulator_launch_cmd(emu, chosen_avd, gpu_mode=g_mode)
        live_log(f"Booting Android Emulator '{chosen_avd}' (attempt {attempt_idx}, gpu={g_mode}, Vulkan=off, cold-boot)...")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.DETACHED_PROCESS if os.name == "nt" else 0,
        )

        deadline = time.monotonic() + per_attempt_timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                live_log(f"Android Emulator '{chosen_avd}' exited early (code={proc.returncode}) with -gpu {g_mode}; retrying fallback...")
                break
            cur_emulators = [d for d in list_connected_devices() if d.startswith("emulator-")]
            if cur_emulators:
                serial = cur_emulators[0]
                if _is_emulator_responsive(adb, serial):
                    subprocess.run([adb, "-s", serial, "shell", "pkill", "-f", "uiautomator"], capture_output=True, timeout=5, check=False)
                    time.sleep(1.5)
                    return serial
            time.sleep(2.0)

        # Clean up half-booted attempt before fallback retry
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
        _ensure_adb_server_healthy()

    raise TimeoutError(f"Android emulator '{chosen_avd}' did not finish booting cleanly within {boot_timeout_sec}s.")


def _adb(serial: str, *args: str, timeout: int = 25) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [find_adb(), "-s", serial, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args=[serial, *args], returncode=124, stdout="", stderr="adb command timed out")


def focus_emulator_window() -> bool:
    """Bring a running Android Emulator window to the Windows foreground so the user watches mobile testing live."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        matched_hwnd: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            if "android emulator" in title or title.startswith("emulator-"):
                matched_hwnd.append(hwnd)
                return False
            return True

        user32.EnumWindows(_enum_cb, 0)
        if not matched_hwnd:
            return False
        hwnd = matched_hwnd[0]
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _wake_and_prepare_device(serial: str) -> None:
    """Wake emulator screen, dismiss lockscreen keyguard, and bring emulator window to front."""
    _adb(serial, "shell", "input", "keyevent", "224")  # KEYCODE_WAKEUP
    _adb(serial, "shell", "wm", "dismiss-keyguard")
    focus_emulator_window()


def _dismiss_system_dialogs(serial: str, target_pkg: str) -> bool:
    """Dismiss Android OS ANR/crash or permission dialogs in ANY OS language using AOSP resource-ids + package checks."""
    xml_text = _capture_screen_xml(serial)
    if not xml_text or "<hierarchy" not in xml_text:
        return False
    low_xml = xml_text.lower()
    has_aosp_id = (
        "android:id/aerr_" in low_xml
        or "permission_allow" in low_xml
        or any(m in low_xml for m in ANR_OR_CRASH_MARKERS)
    )
    if not has_aosp_id:
        return False

    try:
        xml_start = xml_text.find("<?xml")
        if xml_start == -1:
            xml_start = xml_text.find("<hierarchy")
        root = ET.fromstring(xml_text[xml_start:])
    except Exception:
        return False

    dialog_title = ""
    wait_btn: tuple[int, int] | None = None
    close_btn: tuple[int, int] | None = None
    perm_allow_btn: tuple[int, int] | None = None

    for node in root.iter("node"):
        txt = (node.attrib.get("text") or "").strip()
        rid = (node.attrib.get("resource-id") or "").strip().lower()
        node_pkg = (node.attrib.get("package") or "").strip()
        bounds_str = node.attrib.get("bounds", "")
        m = BOUNDS_RE.match(bounds_str)
        if not m:
            continue
        cx = (int(m.group(1)) + int(m.group(3))) // 2
        cy = (int(m.group(2)) + int(m.group(4))) // 2
        t_low = txt.lower()

        if any(pid in rid for pid in AOSP_PERMISSION_ALLOW_IDS):
            perm_allow_btn = (cx, cy)
        elif any(wid in rid for wid in AOSP_WAIT_IDS) or (node_pkg == "android" and t_low in ("wait", "انتظار")):
            wait_btn = (cx, cy)
        elif any(cid in rid for cid in AOSP_CLOSE_IDS) or (node_pkg == "android" and t_low in ("close app", "إغلاق التطبيق")):
            close_btn = (cx, cy)
        elif rid == "android:id/alerttitle" or any(mk in t_low for mk in ANR_OR_CRASH_MARKERS):
            dialog_title = txt

    if perm_allow_btn:
        live_log(f"Android [{serial}] ✓ Auto-allowing runtime permission dialog at {perm_allow_btn}")
        _adb(serial, "shell", "input", "tap", str(perm_allow_btn[0]), str(perm_allow_btn[1]))
        time.sleep(0.8)
        return True

    if not dialog_title and not wait_btn and not close_btn:
        return False

    cur_fg_pkg, _ = _current_activity(serial)
    is_system_or_target = (
        ("system ui" in dialog_title.lower())
        or (target_pkg.lower() in dialog_title.lower())
        or (cur_fg_pkg == target_pkg and not close_btn)
    )
    chosen = wait_btn if (is_system_or_target and wait_btn) else (close_btn or wait_btn)
    if chosen:
        live_log(f"Android [{serial}] ⚠ Dismissing OS dialog '{dialog_title or 'ANR'}' at {chosen}")
        _adb(serial, "shell", "input", "tap", str(chosen[0]), str(chosen[1]))
        time.sleep(1.0)
        # If an unrelated background package (e.g. browser/webview host) caused the ANR, stop that external package
        if cur_fg_pkg and cur_fg_pkg not in (target_pkg, "android", "com.android.systemui"):
            _adb(serial, "shell", "am", "force-stop", cur_fg_pkg)
        elif "chrome" in dialog_title.lower() and target_pkg != "com.android.chrome":
            _adb(serial, "shell", "am", "force-stop", "com.android.chrome")
        return True
    return False


def _bring_app_to_foreground(serial: str, pkg: str, launch_activity: str = "") -> None:
    """Bring target app back to foreground if an external intent (browser/WhatsApp/dialer) stole focus."""
    if launch_activity:
        comp = f"{pkg}/{launch_activity}" if "/" not in launch_activity else launch_activity
        _adb(serial, "shell", "am", "start", "-n", comp)
    else:
        _adb(serial, "shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(1.2)


def _get_display_metrics(serial: str) -> tuple[int, int, int]:
    size_out = _adb(serial, "shell", "wm", "size").stdout
    dens_out = _adb(serial, "shell", "wm", "density").stdout
    m_sz = re.search(r"(\d+)x(\d+)", size_out)
    m_dn = re.search(r"(\d+)", dens_out)
    w = int(m_sz.group(1)) if m_sz else 1080
    h = int(m_sz.group(2)) if m_sz else 2400
    density = int(m_dn.group(1)) if m_dn else 420
    return w, h, density


def _current_activity(serial: str) -> tuple[str, str]:
    out = _adb(serial, "shell", "dumpsys", "activity", "activities").stdout
    m = re.search(r"(?:topResumedActivity|mResumedActivity|ResumedActivity).*?\s+([A-Za-z0-9._]+)/([A-Za-z0-9._$]+)", out)
    if m:
        return m.group(1), m.group(2)
    return "", ""


def _capture_screen_xml(serial: str) -> str:
    """Capture live uiautomator XML hierarchy, auto-clearing hung uiautomator daemons & stale dump files on retry."""
    _adb(serial, "shell", "rm", "-f", "/sdcard/qa_window_dump.xml", timeout=6)
    dump_res = _adb(serial, "shell", "uiautomator", "dump", "/sdcard/qa_window_dump.xml", timeout=15)
    proc = _adb(serial, "shell", "cat", "/sdcard/qa_window_dump.xml", timeout=10)
    xml_out = proc.stdout or ""
    if "<hierarchy" not in xml_out:
        # Stale uiautomator daemon or animation lock -> reset daemon once and retry compressed dump
        _adb(serial, "shell", "pkill", "-f", "uiautomator", timeout=5)
        time.sleep(0.8)
        _adb(serial, "shell", "uiautomator", "dump", "--compressed", "/sdcard/qa_window_dump.xml", timeout=15)
        proc2 = _adb(serial, "shell", "cat", "/sdcard/qa_window_dump.xml", timeout=10)
        xml_out = proc2.stdout or ""
    return xml_out


def _capture_screenshot(serial: str, out_path: Path) -> bool:
    proc = subprocess.run(
        [find_adb(), "-s", serial, "exec-out", "screencap", "-p"],
        capture_output=True,
        timeout=20,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout and proc.stdout.startswith(b"\x89PNG"):
        out_path.write_bytes(proc.stdout)
        return True
    return False


def parse_uiautomator_xml(
    xml_text: str,
    *,
    screen_width: int = 1080,
    screen_height: int = 2400,
    density: int = 420,
    target_package: str = "",
) -> dict[str, Any]:
    """Parse Android uiautomator XML into visible text, interactive controls, fingerprint, and UI/UX defects."""
    if not xml_text or "<hierarchy" not in xml_text:
        return {
            "visibleTexts": [],
            "clickables": [],
            "inputs": [],
            "fingerprint": "empty",
            "uiIssues": [
                {
                    "severity": "HIGH",
                    "domain": "uiux",
                    "title": "Unable to read Android UI hierarchy (blank or protected window)",
                    "actual": "uiautomator dump returned empty XML.",
                    "remediation": "Check for crash/blank view or FLAG_SECURE screenshot restriction.",
                }
            ],
        }

    xml_start = xml_text.find("<?xml")
    if xml_start == -1:
        xml_start = xml_text.find("<hierarchy")
    root = ET.fromstring(xml_text[xml_start:])

    dp_scale = max(density / 160.0, 1.0)
    min_tap_px = int(48 * dp_scale)  # Material Design / WCAG mobile 48dp minimum touch target

    visible_texts: list[str] = []
    clickables: list[dict[str, Any]] = []
    inputs: list[dict[str, Any]] = []
    sig_parts: list[str] = []

    small_targets = 0
    small_rids: list[str] = []
    unnamed_clickables = 0
    unnamed_rids: list[str] = []
    clipped_nodes = 0

    for node in root.iter("node"):
        node_pkg = (node.attrib.get("package") or "").strip()
        # Universal package isolation: exclude ANY OS bar, soft keyboard (Gboard), or external app overlay node!
        if target_package and node_pkg and node_pkg != target_package:
            continue
        bounds_str = node.attrib.get("bounds", "")
        m = BOUNDS_RE.match(bounds_str)
        if not m:
            continue
        x1, y1, x2, y2 = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
        w, h = x2 - x1, y2 - y1
        if w <= 0 or h <= 0:
            continue

        text = re.sub(r"\s+", " ", (node.attrib.get("text") or "")).strip()
        desc = re.sub(r"\s+", " ", (node.attrib.get("content-desc") or "")).strip()
        rid = (node.attrib.get("resource-id") or "").strip()
        cls = (node.attrib.get("class") or "").strip()
        clickable = node.attrib.get("clickable") == "true"
        enabled = node.attrib.get("enabled", "true") == "true"
        is_password = node.attrib.get("password") == "true"

        if text:
            visible_texts.append(text)
        elif desc:
            visible_texts.append(desc)

        if x2 > screen_width + 4 or y2 > screen_height + 4 or x1 < -4 or y1 < -4:
            clipped_nodes += 1

        label = text or desc or (rid.split("/")[-1] if "/" in rid else rid)
        if "EditText" in cls and enabled:
            inputs.append(
                {
                    "label": label,
                    "text": text,
                    "contentDesc": desc,
                    "resourceId": rid,
                    "password": is_password,
                    "cx": (x1 + x2) // 2,
                    "cy": (y1 + y2) // 2,
                }
            )

        if clickable and enabled and "EditText" not in cls:
            if not text and not desc:
                unnamed_clickables += 1
                if rid:
                    unnamed_rids.append(rid)
            if w < min_tap_px or h < min_tap_px:
                small_targets += 1
                if rid:
                    small_rids.append(rid)
            rid_low = rid.lower()
            cls_low = cls.lower()
            is_nav_tab = (
                "tab" in cls_low
                or any(tok in rid_low for tok in ("tab", "bottom_nav", "navigation_bar", "nav_item"))
                or bool(NAV_TAB_INDEX_RE.search(label))
                or "علامة التبويب" in label
                or y1 >= int(screen_height * 0.82)
            )
            clickables.append(
                {
                    "label": label[:70],
                    "text": text[:70],
                    "contentDesc": desc[:70],
                    "resourceId": rid,
                    "class": cls.split(".")[-1],
                    "bounds": [x1, y1, x2, y2],
                    "cx": (x1 + x2) // 2,
                    "cy": (y1 + y2) // 2,
                    "width": w,
                    "height": h,
                    "isNavTab": is_nav_tab,
                }
            )
            sig_parts.append(f"{cls.split('.')[-1]}:{rid}:{label[:28]}")

    # Detect overlapping sibling/unrelated clickable targets
    overlapping = 0
    overlap_sample = ""
    for i in range(min(len(clickables), 60)):
        ax1, ay1, ax2, ay2 = clickables[i]["bounds"]
        a_area = (ax2 - ax1) * (ay2 - ay1)
        for j in range(i + 1, min(len(clickables), 60)):
            bx1, by1, bx2, by2 = clickables[j]["bounds"]
            b_area = (bx2 - bx1) * (by2 - by1)
            # Skip nested containers where one completely encloses the other
            if (ax1 <= bx1 and ay1 <= by1 and ax2 >= bx2 and ay2 >= by2) or (
                bx1 <= ax1 and by1 <= ay1 and bx2 >= ax2 and by2 >= ay2
            ):
                continue
            ix = max(0, min(ax2, bx2) - max(ax1, bx1))
            iy = max(0, min(ay2, by2) - max(ay1, by1))
            inter = ix * iy
            min_area = min(a_area, b_area)
            if min_area > 0 and (inter / min_area) > 0.25:
                overlapping += 1
                if not overlap_sample:
                    overlap_sample = f"'{clickables[i]['label']}' overlaps '{clickables[j]['label']}'"

    ui_issues: list[dict[str, Any]] = []
    if not visible_texts and not clickables:
        ui_issues.append(
            {
                "severity": "CRITICAL",
                "domain": "uiux",
                "title": "Blank mobile screen rendered (0 text and 0 interactive controls)",
                "actual": "Screen hierarchy contained no visible text or clickable views.",
                "remediation": "Check for rendering failure, stuck splash screen, or unhandled exception.",
            }
        )
    if overlapping > 0:
        ui_issues.append(
            {
                "severity": "HIGH",
                "domain": "uiux",
                "title": f"Overlapping mobile controls detected ({overlapping} pair(s))",
                "actual": f"Detected layout overlap: {overlap_sample}",
                "remediation": "Fix ConstraintLayout/Row/Column spacing so interactive controls do not collide.",
                "dedupKey": f"overlap:{overlap_sample}",
            }
        )
    if unnamed_clickables > 0:
        dedup_unnamed = f"unnamed:{','.join(sorted(set(unnamed_rids)))}" if unnamed_rids else ""
        ui_issues.append(
            {
                "severity": "HIGH",
                "domain": "a11y",
                "title": f"{unnamed_clickables} clickable mobile control(s) missing text/contentDescription",
                "actual": f"{unnamed_clickables} clickable widgets have neither text nor content-desc (TalkBack WCAG 4.1.2).",
                "remediation": "Add android:contentDescription or Semantics(label=...) to icon buttons.",
                "dedupKey": dedup_unnamed,
            }
        )
    if small_targets > 0:
        dedup_small = f"small_tap:{','.join(sorted(set(small_rids)))}" if small_rids else ""
        ui_issues.append(
            {
                "severity": "HIGH" if small_targets >= 5 else "WARNING",
                "domain": "uiux",
                "title": f"{small_targets} mobile tap target(s) smaller than 48dp",
                "actual": f"Found {small_targets} clickable widgets smaller than {min_tap_px}px (48dp @ {density}dpi).",
                "remediation": "Increase minWidth/minHeight or touch delegate padding to >= 48dp.",
                "dedupKey": dedup_small,
            }
        )
    if clipped_nodes > 0:
        ui_issues.append(
            {
                "severity": "WARNING",
                "domain": "uiux",
                "title": f"{clipped_nodes} element(s) extend outside screen viewport bounds",
                "actual": f"Bounds exceeded {screen_width}x{screen_height} viewport.",
                "remediation": "Review horizontal overflow, wrap_content constraints, or scroll containers.",
            }
        )

    fp = hashlib.sha1("|".join(sorted(set(sig_parts))[:40]).encode("utf-8")).hexdigest()[:12]
    return {
        "visibleTexts": list(dict.fromkeys(visible_texts)),
        "clickables": clickables,
        "inputs": inputs,
        "fingerprint": fp,
        "uiIssues": ui_issues,
    }


def _is_safe_tap(widget: dict[str, Any]) -> bool:
    label = f"{widget.get('label', '')} {widget.get('text', '')} {widget.get('contentDesc', '')}".lower()
    if not label.strip():
        return False
    return not any(bad in label for bad in DESTRUCTIVE_KEYWORDS)


def _synthetic_android_input_value(inp: dict[str, Any]) -> str:
    """Choose an ADB-safe ASCII synthetic input value (no shell metacharacters) based on EN/AR EditText hints."""
    hint = f"{inp.get('label', '')} {inp.get('resourceId', '')} {inp.get('contentDesc', '')}".lower()
    if inp.get("password") or "pass" in hint or "pin" in hint or "كلمة المرور" in hint or "السر" in hint:
        return "QaTest2026"
    if "email" in hint or "mail" in hint or "بريد" in hint:
        return "qa.test@example.com"
    if "phone" in hint or "tel" in hint or "mobile" in hint or "هاتف" in hint or "جوال" in hint or "رقم" in hint:
        return "15550100199"
    if "num" in hint or "qty" in hint or "amount" in hint or "code" in hint or "otp" in hint or "رمز" in hint:
        return "123456"
    if "search" in hint or "بحث" in hint or "ابحث" in hint:
        return "laptop"
    if "url" in hint or "http" in hint:
        return "https://example.com"
    return "qatest"


def run_android_apk_suite(
    project_dir: Path,
    apk_path: Path,
    *,
    run_dir: Path | None = None,
    max_screens: int = 12,
    avd_name: str | None = None,
    allow_physical: bool = False,
) -> dict[str, Any]:
    """Full zero-code black-box Android APK test: boot emulator, install, explore screens dynamically, audit UI/UX & spelling."""
    out_dir = run_dir or create_run_dir(project_dir)
    mob_shot_dir = out_dir / "screenshots" / "mobile"
    mob_shot_dir.mkdir(parents=True, exist_ok=True)
    mob_disc_dir = project_dir / "discovery" / "mobile-screens"
    mob_disc_dir.mkdir(parents=True, exist_ok=True)

    meta = inspect_apk(apk_path)
    pkg = meta["packageName"]
    if not pkg:
        raise ValueError(f"Could not determine package name from APK: {apk_path}")

    cfg = load_config(project_dir) if (project_dir / "config.json").exists() else {}
    gpu_mode = str(cfg.get("platforms", {}).get("android", {}).get("gpuMode") or "swiftshader_indirect")
    serial = ensure_android_device(avd_name=avd_name, allow_physical=allow_physical, gpu_mode=gpu_mode)
    screen_w, screen_h, density = _get_display_metrics(serial)
    _wake_and_prepare_device(serial)
    live_log(f"Connected to Android Emulator {serial} ({screen_w}x{screen_h} @{density}dpi) — foregrounding emulator & enabling visible touch dots...")
    prev_touches = _adb(serial, "shell", "settings", "get", "system", "show_touches").stdout.strip()
    _adb(serial, "shell", "settings", "put", "system", "show_touches", "1")

    findings: list[dict[str, Any]] = []
    idx = 0

    # Install APK
    inst = _adb(serial, "install", "-r", "-g", str(apk_path.resolve()), timeout=90)
    if inst.returncode != 0 and "Success" not in (inst.stdout + inst.stderr):
        idx += 1
        findings.append(
            Finding(
                id=f"MOB-{idx:03d}",
                domain="mobile",
                engine="android_apk",
                title="APK installation failed on emulator",
                severity="CRITICAL",
                status="FAIL",
                target=str(apk_path.name),
                actual=(inst.stderr or inst.stdout).strip()[:280],
            ).to_dict()
        )
        payload = make_engine_payload(engine="android_apk", domain="mobile", target=pkg, findings=findings, extra=meta)
        (out_dir / "mobile-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    # Clear logcat, dismiss any lingering system ANR popups, launch app & wait for initial UI render
    _adb(serial, "logcat", "-c")
    _dismiss_system_dialogs(serial, pkg)
    launch_act = meta.get("launchableActivity") or ""
    if launch_act:
        comp = f"{pkg}/{launch_act}" if "/" not in launch_act else launch_act
        _adb(serial, "shell", "am", "start", "-W", "-n", comp)
    else:
        _adb(serial, "shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")
    focus_emulator_window()
    time.sleep(3.5)
    _dismiss_system_dialogs(serial, pkg)

    seen_screens: dict[str, dict[str, Any]] = {}
    visual_manifest: list[dict[str, Any]] = []
    tapped_labels: set[tuple[str, str]] = set()
    external_escape_widgets: set[str] = set()  # Dynamically learned widgets that launch external apps
    filled_screens: set[str] = set()
    scrolled_screens: set[str] = set()
    seen_chrome_defects: set[str] = set()
    last_tapped_signature: str = ""

    def inspect_and_audit_current_screen(origin_action: str) -> tuple[str | None, dict[str, Any] | None]:
        nonlocal idx, last_tapped_signature
        _dismiss_system_dialogs(serial, pkg)
        cur_pkg, cur_act = _current_activity(serial)
        if cur_pkg and cur_pkg != pkg:
            # Dynamically quarantine whichever widget caused the app to jump into an external package!
            if last_tapped_signature:
                external_escape_widgets.add(last_tapped_signature)
                live_log(
                    f"Android [{serial}] ↩ Widget '{last_tapped_signature}' opened external package '{cur_pkg}'; "
                    f"quarantining widget globally and returning to '{pkg}'..."
                )
            else:
                live_log(f"Android [{serial}] ↩ Stepped into external package '{cur_pkg}'; returning to '{pkg}'...")
            _adb(serial, "shell", "input", "keyevent", "4")
            time.sleep(1.0)
            _dismiss_system_dialogs(serial, pkg)
            cur_pkg, cur_act = _current_activity(serial)
            if cur_pkg and cur_pkg != pkg:
                _bring_app_to_foreground(serial, pkg, launch_act)
                _dismiss_system_dialogs(serial, pkg)
                cur_pkg, cur_act = _current_activity(serial)
            if cur_pkg and cur_pkg != pkg:
                return None, None

        xml_text = _capture_screen_xml(serial)
        parsed = parse_uiautomator_xml(
            xml_text,
            screen_width=screen_w,
            screen_height=screen_h,
            density=density,
            target_package=pkg,
        )
        screen_key = f"{cur_act or 'unknown'}:{parsed['fingerprint']}"
        if screen_key in seen_screens:
            return screen_key, parsed

        screen_num = len(seen_screens) + 1
        screen_slug = f"screen-{screen_num:02d}-{slugify(cur_act.split('.')[-1] if cur_act else 'view')}"
        shot_rel = f"screenshots/mobile/{screen_slug}.png"
        shot_abs = out_dir / shot_rel
        _capture_screenshot(serial, shot_abs)

        screen_record = {
            "screenId": screen_slug,
            "activity": cur_act,
            "package": cur_pkg or pkg,
            "fingerprint": parsed["fingerprint"],
            "discoveredVia": origin_action,
            "dynamicallyDiscovered": screen_num > 1,
            "visibleTexts": parsed["visibleTexts"],
            "clickablesCount": len(parsed["clickables"]),
            "inputsCount": len(parsed["inputs"]),
            "screenshot": shot_rel,
        }
        seen_screens[screen_key] = screen_record
        (mob_disc_dir / f"{screen_slug}.json").write_text(json.dumps(screen_record, indent=2), encoding="utf-8")

        # UI/UX & Accessibility findings (deduplicating repeated persistent app-bar/bottom-nav chrome across screens)
        screen_defects = 0
        for item in parsed["uiIssues"]:
            dedup_key = str(item.get("dedupKey") or "")
            if dedup_key:
                if dedup_key in seen_chrome_defects:
                    continue
                seen_chrome_defects.add(dedup_key)
            idx += 1
            screen_defects += 1
            findings.append(
                Finding(
                    id=f"MOB-{idx:03d}",
                    domain=item.get("domain", "uiux"),
                    engine="android_apk",
                    title=item["title"],
                    severity=item.get("severity", "WARNING"),
                    status="FAIL",
                    target=f"{cur_act or screen_slug} ({screen_slug})",
                    viewport=f"android {screen_w}x{screen_h} @{density}dpi",
                    actual=item.get("actual", ""),
                    remediation=item.get("remediation", ""),
                    evidence=shot_rel,
                ).to_dict()
            )

        # Copy, spelling, mixed-language leakage & UX information-scent findings (lang="auto" detects RTL/Arabic mobile UIs automatically)
        copy_hits = analyze_text_blocks(
            parsed["visibleTexts"],
            target=f"{cur_act or screen_slug}",
            domain="uiux",
            lang="auto",
            idx_start=idx,
            id_prefix="MOB-COPY",
        )
        for ch in copy_hits:
            ch.evidence = shot_rel
            ch.viewport = f"android {screen_w}x{screen_h}"
            screen_defects += 1
        idx += len(copy_hits)
        findings.extend(c.to_dict() for c in copy_hits)

        if screen_defects == 0:
            idx += 1
            findings.append(
                Finding(
                    id=f"MOB-{idx:03d}",
                    domain="mobile",
                    engine="android_apk",
                    title=f"Screen '{screen_slug}' loaded cleanly (0 UI/UX or spelling defects)",
                    severity="INFO",
                    status="PASS",
                    target=cur_act or screen_slug,
                    viewport=f"android {screen_w}x{screen_h}",
                    actual=f"Discovered via: {origin_action}",
                    evidence=shot_rel,
                ).to_dict()
            )

        visual_manifest.append(
            {
                "screenId": screen_slug,
                "activity": cur_act,
                "screenshotPath": str(shot_abs),
                "defectsCount": screen_defects,
            }
        )
        return screen_key, parsed

    # Live-screen exploration: ALWAYS re-dump and tap ONLY safe widgets verified on the CURRENT screen!
    cur_key, cur_parsed = inspect_and_audit_current_screen("app_launch")
    steps = 0
    max_taps = max_screens * 3
    consecutive_backs = 0

    while len(seen_screens) < max_screens and steps < max_taps:
        if cur_key is None or cur_parsed is None:
            cur_key, cur_parsed = inspect_and_audit_current_screen("recover_after_back")
            if cur_key is None or cur_parsed is None:
                break

        # 1. Fill any EditText inputs on this screen once before tapping form/navigation actions
        if cur_key not in filled_screens and cur_parsed.get("inputs"):
            filled_screens.add(cur_key)
            for inp in cur_parsed["inputs"][:4]:
                val = _synthetic_android_input_value(inp)
                live_log(f"Android [{cur_key}] ▶ Filling EditText '{inp.get('label')}' = '{val}'")
                _adb(serial, "shell", "input", "tap", str(inp["cx"]), str(inp["cy"]))
                time.sleep(0.35)
                _adb(serial, "shell", "input", "text", val)
                time.sleep(0.25)
            # Dismiss soft keyboard via ESCAPE so submit buttons below remain visible
            _adb(serial, "shell", "input", "keyevent", "111")
            time.sleep(0.5)
            cur_key, cur_parsed = inspect_and_audit_current_screen("synthetic_input_fill")
            if cur_key is None or cur_parsed is None:
                continue

        def _widget_sig(w: dict[str, Any]) -> str:
            return f"{w.get('resourceId') or ''}|{w.get('label') or ''}"

        next_widget: dict[str, Any] | None = None
        # Prioritize primary navigation tabs (Flutter / Jetpack Compose / Material BottomNavigationView / TabLayout)
        globally_tapped_nav_tabs = {lbl for (_sk, lbl) in tapped_labels}
        candidates = [w for w in cur_parsed.get("clickables", []) if _widget_sig(w) not in external_escape_widgets]
        nav_tab_candidates = [
            w for w in candidates
            if w.get("isNavTab") and _is_safe_tap(w) and w["label"] not in globally_tapped_nav_tabs
        ]
        regular_candidates = [
            w for w in candidates
            if not w.get("isNavTab") and _is_safe_tap(w) and (cur_key, w["label"]) not in tapped_labels
        ]
        ordered_candidates = [*regular_candidates[:3], *nav_tab_candidates, *regular_candidates[3:]]
        if ordered_candidates:
            next_widget = ordered_candidates[0]

        if next_widget is not None:
            consecutive_backs = 0
            tapped_labels.add((cur_key, next_widget["label"]))
            last_tapped_signature = _widget_sig(next_widget)
            steps += 1
            live_log(f"Android [{cur_key}] ▶ Tapping '{next_widget['label']}' at ({next_widget['cx']}, {next_widget['cy']})")
            _adb(serial, "shell", "input", "tap", str(next_widget["cx"]), str(next_widget["cy"]))
            time.sleep(1.2)
            cur_key, cur_parsed = inspect_and_audit_current_screen(f"tap '{next_widget['label']}'")
            last_tapped_signature = ""
        elif cur_key not in scrolled_screens:
            # 2. Vertical scroll down once per screen to uncover below-the-fold controls
            scrolled_screens.add(cur_key)
            live_log(f"Android [{cur_key}] ▶ Scrolling down to discover below-the-fold controls")
            _adb(
                serial,
                "shell",
                "input",
                "swipe",
                str(screen_w // 2),
                str(int(screen_h * 0.75)),
                str(screen_w // 2),
                str(int(screen_h * 0.25)),
                "350",
            )
            time.sleep(1.0)
            cur_key, cur_parsed = inspect_and_audit_current_screen("scroll_down")
        else:
            # 3. Current screen & scroll view exhausted; press Back to return to parent screen
            consecutive_backs += 1
            if consecutive_backs > 3:
                break
            live_log(f"Android [{cur_key}] ◀ Pressing Back")
            _adb(serial, "shell", "input", "keyevent", "4")
            time.sleep(1.0)
            prev_key = cur_key
            cur_key, cur_parsed = inspect_and_audit_current_screen("press_back")
            if cur_key is None or cur_key == prev_key:
                break

    # Restore previous show_touches setting on emulator
    restore_val = "1" if prev_touches == "1" else "0"
    _adb(serial, "shell", "settings", "put", "system", "show_touches", restore_val)

    # Check logcat for crashes or ANRs during the exploration session
    logcat_out = _adb(serial, "logcat", "-d", "-v", "brief", "*:E").stdout
    crash_lines = [
        ln for ln in logcat_out.splitlines()
        if (
            "FATAL EXCEPTION" in ln
            or f"ANR in {pkg}" in ln
            or (pkg in ln and ("Exception" in ln or "Error:" in ln))
        )
    ]
    if crash_lines:
        idx += 1
        crash_log = out_dir / "logs" / "android-crash.log"
        crash_log.write_text("\n".join(crash_lines[:80]), encoding="utf-8")
        findings.append(
            Finding(
                id=f"MOB-{idx:03d}",
                domain="mobile",
                engine="android_apk",
                title=f"Runtime crash/ANR detected in logcat ({len(crash_lines)} error line(s))",
                severity="CRITICAL",
                status="FAIL",
                target=pkg,
                actual=crash_lines[0][:240],
                evidence=str(crash_log.relative_to(out_dir)),
                remediation="Inspect logs/android-crash.log stack trace and fix uncaught exception.",
            ).to_dict()
        )

    # Save mobile discovery summary & visual manifest
    summary_lines = [
        f"# Mobile APK Discovery Summary — {meta.get('appLabel') or pkg}",
        "",
        f"- **Package**: `{pkg}` (v{meta.get('versionName') or 'unknown'})",
        f"- **Emulator/Device**: `{serial}` ({screen_w}x{screen_h} @{density}dpi)",
        f"- **Screens Discovered & Audited**: {len(seen_screens)} (initial + dynamically discovered)",
        f"- **Crash/ANR Logcat Hits**: {len(crash_lines)}",
        "",
        "| Screen | Activity | Discovered Via | Clickables | Inputs |",
        "|---|---|---|---:|---:|",
    ]
    for rec in seen_screens.values():
        summary_lines.append(
            f"| `{rec['screenId']}` | `{rec['activity']}` | {rec['discoveredVia']} | {rec['clickablesCount']} | {rec['inputsCount']} |"
        )
    (project_dir / "discovery" / "mobile-discovery-summary.md").write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    (out_dir / "mobile-visual-manifest.json").write_text(json.dumps(visual_manifest, indent=2), encoding="utf-8")

    payload = make_engine_payload(
        engine="android_apk",
        domain="mobile",
        target=pkg,
        findings=findings,
        extra={
            "apk": meta,
            "deviceSerial": serial,
            "screensAudited": len(seen_screens),
            "visualManifest": "mobile-visual-manifest.json",
            "generatedAt": utc_now_iso(),
        },
    )
    (out_dir / "mobile-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
