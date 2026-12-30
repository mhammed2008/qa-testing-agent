"""Live Visual Watch Mode: Visible Google Chrome launcher, On-Screen QA Telemetry HUD,
Interactive Element Spotlight Ring, Clean Screenshot Guard, and Real-Time stderr Step Logger.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

LIVE_HUD_INIT_JS = r"""
(() => {
  const ensureHud = () => {
    if (!document.documentElement) return null;
    let hud = document.getElementById('__qa_live_hud');
    if (!hud && document.body) {
      hud = document.createElement('div');
      hud.id = '__qa_live_hud';
      Object.assign(hud.style, {
        position: 'fixed',
        bottom: '14px',
        left: '14px',
        zIndex: '2147483646',
        maxWidth: '520px',
        background: 'rgba(15, 23, 42, 0.93)',
        color: '#f8fafc',
        padding: '9px 13px',
        borderRadius: '10px',
        borderLeft: '4px solid ' + (window.__qaHudAccent || '#22c55e'),
        boxShadow: '0 8px 24px rgba(0, 0, 0, 0.35)',
        font: '500 12px/1.45 system-ui, -apple-system, Segoe UI, sans-serif',
        pointerEvents: 'none',
        backdropFilter: 'blur(6px)',
        transition: 'opacity 0.12s ease'
      });
      const titleEl = document.createElement('div');
      titleEl.id = '__qa_live_hud_title';
      Object.assign(titleEl.style, { fontWeight: '700', color: '#38bdf8', marginBottom: '2px' });
      titleEl.textContent = window.__qaHudTitle || 'QA-Agent Live Watch Mode';

      const stepEl = document.createElement('div');
      stepEl.id = '__qa_live_hud_step';
      Object.assign(stepEl.style, { color: '#e2e8f0', wordBreak: 'break-word' });
      stepEl.textContent = window.__qaHudStep || 'Initializing browser surface...';

      hud.appendChild(titleEl);
      hud.appendChild(stepEl);
      document.body.appendChild(hud);
    }
    return hud;
  };

  window.__qaSetHud = (title, step, accent) => {
    if (title) window.__qaHudTitle = title;
    if (step) window.__qaHudStep = step;
    if (accent) window.__qaHudAccent = accent;
    const hud = ensureHud();
    if (!hud) return;
    if (accent) hud.style.borderLeftColor = accent;
    const t = document.getElementById('__qa_live_hud_title');
    const s = document.getElementById('__qa_live_hud_step');
    if (t && window.__qaHudTitle) t.textContent = window.__qaHudTitle;
    if (s && window.__qaHudStep) s.textContent = window.__qaHudStep;
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', ensureHud);
  } else {
    ensureHud();
  }
  setInterval(ensureHud, 700);
})();
"""


def live_log(message: str) -> None:
    """Emit a real-time `[LIVE QA]` telemetry line to stderr without polluting JSON stdout."""
    ts = time.strftime("%H:%M:%S")
    try:
        print(f"[LIVE QA {ts}] {message}", file=sys.stderr, flush=True)
    except Exception:
        pass


def resolve_visual_mode(
    cfg: dict[str, Any],
    *,
    headed_flag: bool = False,
    headless_flag: bool = False,
    slow_mo_override: int | None = None,
) -> tuple[bool, int]:
    """Determine (is_headed, slow_mo_ms).

    Defaults to VISIBLE Live Watch Mode (`True, 350ms`) for real user/agent runs so the user
    can watch Google Chrome in real time, while defaulting to fast headless (`False, 0ms`)
    when `--headless` is passed, `QA_HEADLESS=1` is set, or inside automated `pytest` suites.
    """
    exec_cfg = cfg.get("execution", {})
    default_slow = int(exec_cfg.get("slowMoMs", 350))

    if headless_flag or os.environ.get("QA_HEADLESS") == "1":
        return False, 0
    if headed_flag:
        return True, (slow_mo_override if slow_mo_override is not None else default_slow)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False, 0

    visual_default = bool(exec_cfg.get("visualMode", True))
    if visual_default:
        return True, (slow_mo_override if slow_mo_override is not None else default_slow)
    return False, 0


def launch_qa_browser(
    playwright: Any,
    cfg: dict[str, Any],
    *,
    headed: bool,
    slow_mo_ms: int = 0,
) -> Any:
    """Launch visible Google Chrome (preferred when headed) or Playwright Chromium fallback.

    Automatically throttles Chrome GPU driver contention on Windows (`--disable-gpu`) whenever an Android APK
    is active in the same project so Chrome and `emulator.exe` never clash over host Vulkan/DirectX drivers.
    """
    channel_pref = str(cfg.get("execution", {}).get("browserChannel", "chrome")).strip().lower()
    effective_slow = slow_mo_ms if headed else 0
    extra_args: list[str] = []
    if cfg.get("apkPath") and os.name == "nt":
        extra_args.extend(["--disable-gpu", "--disable-dev-shm-usage"])

    if headed and channel_pref in ("chrome", "msedge"):
        try:
            live_log(f"Launching visible {channel_pref.title()} browser (slow_mo={effective_slow}ms)...")
            return playwright.chromium.launch(
                channel=channel_pref,
                headless=False,
                slow_mo=effective_slow,
                args=extra_args,
            )
        except Exception:
            pass

    if headed:
        live_log(f"Launching visible Chromium browser (slow_mo={effective_slow}ms)...")
    return playwright.chromium.launch(headless=not headed, slow_mo=effective_slow, args=extra_args)


def install_live_hud(
    context: Any,
    *,
    enabled: bool = True,
    surface_label: str = "USER VIEW",
    accent_color: str = "#22c55e",
) -> None:
    """Attach the floating non-interactive Live QA HUD overlay to a BrowserContext."""
    if not enabled:
        return
    init_vars = (
        f"window.__qaHudTitle = {json.dumps(f'QA-Agent Live • {surface_label}')}; "
        f"window.__qaHudAccent = {json.dumps(accent_color)}; "
        f"window.__qaHudStep = 'Ready — starting automated checks...';"
    )
    try:
        context.add_init_script(init_vars + "\n" + LIVE_HUD_INIT_JS)
    except Exception:
        pass


def update_live_hud(
    page: Any,
    *,
    enabled: bool = True,
    title: str = "",
    step: str = "",
    accent: str = "",
) -> None:
    """Update the on-screen HUD text inside the visible browser window."""
    if step:
        live_log(f"{title + ' | ' if title else ''}{step}")
    if not enabled:
        return
    try:
        page.evaluate(
            "([t, s, a]) => { if (window.__qaSetHud) window.__qaSetHud(t, s, a); }",
            [title, step, accent],
        )
    except Exception:
        pass


def spotlight_locator(locator: Any, *, enabled: bool = True, color: str = "#22c55e", hold_ms: int = 220) -> None:
    """Scroll target element into view and flash a visible spotlight border before acting on it."""
    if not enabled:
        return
    try:
        locator.evaluate(
            """(el, color) => {
                if (!el || !el.style) return;
                try { el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' }); } catch (e) {}
                const prevOutline = el.style.outline;
                const prevOffset = el.style.outlineOffset;
                const prevShadow = el.style.boxShadow;
                el.setAttribute('data-qa-spotlight', '1');
                el.style.outline = '3px solid ' + color;
                el.style.outlineOffset = '2px';
                el.style.boxShadow = '0 0 14px ' + color;
                setTimeout(() => {
                  if (el && el.style) {
                    el.style.outline = prevOutline;
                    el.style.outlineOffset = prevOffset;
                    el.style.boxShadow = prevShadow;
                    el.removeAttribute('data-qa-spotlight');
                  }
                }, 650);
            }""",
            color,
        )
        if hold_ms > 0:
            time.sleep(hold_ms / 1000.0)
    except Exception:
        pass


def clean_screenshot(page: Any, *, path: str | Path, full_page: bool = True) -> None:
    """Temporarily hide the Live QA HUD & spotlight rings, capture a clean PNG, and restore HUD."""
    try:
        page.evaluate(
            """() => {
                const hud = document.getElementById('__qa_live_hud');
                if (hud) hud.style.display = 'none';
                document.querySelectorAll('[data-qa-spotlight]').forEach(el => {
                  el.style.outline = '';
                  el.style.boxShadow = '';
                });
            }"""
        )
    except Exception:
        pass
    try:
        page.screenshot(path=str(path), full_page=full_page)
    finally:
        try:
            page.evaluate(
                """() => {
                    const hud = document.getElementById('__qa_live_hud');
                    if (hud) hud.style.display = '';
                }"""
            )
        except Exception:
            pass
