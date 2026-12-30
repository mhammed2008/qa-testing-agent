"""Token-efficient web site & local codebase discovery engine using Playwright."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlparse, urlunparse

from qa_agent.core.auth import (
    _save_auth_secrets,
    build_authenticated_context_kwargs,
    compute_auth_fingerprint,
    has_active_auth,
    interactive_browser_login,
    load_auth_secrets,
    prepare_authenticated_context,
    verify_surface_session_role,
)
from qa_agent.core.browser_hud import install_live_hud, launch_qa_browser, resolve_visual_mode, update_live_hud
from qa_agent.core.models import utc_now_iso
from qa_agent.core.project import load_config, slugify
from qa_agent.core.surfaces import is_dashboard_url, is_locale_segment, route_template_key
from qa_agent.engines.code_intelligence import analyze_repositories

SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".css", ".js",
    ".mjs", ".woff", ".woff2", ".ttf", ".eot", ".pdf", ".zip", ".mp4", ".mp3",
    ".csv", ".xlsx", ".xls", ".xml", ".gz", ".tar",
}

UI_EXTRACTION_JS = r"""
() => {
  const clean = (s, max = 90) => (s || '').replace(/\s+/g, ' ').trim().slice(0, max);
  const visible = (el) => {
    if (!el) return false;
    if (el.id === '__qa_live_hud' || (el.closest && el.closest('#__qa_live_hud'))) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const inChrome = (el) => Boolean(
    el && el.closest && el.closest('header, nav, footer, [role="banner"], [role="navigation"], [role="contentinfo"]')
  );
  const labelFor = (el) => {
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) return clean(lbl.innerText);
    }
    const parentLabel = el.closest('label');
    if (parentLabel) return clean(parentLabel.innerText);
    return '';
  };
  const headings = Array.from(document.querySelectorAll('h1, h2, h3'))
    .filter(visible)
    .slice(0, 25)
    .map(h => ({ tag: h.tagName.toLowerCase(), text: clean(h.innerText, 100) }))
    .filter(h => h.text);
  const landmarks = Array.from(document.querySelectorAll('header, nav, main, footer, aside, [role="main"], [role="navigation"]'))
    .map(el => el.getAttribute('role') || el.tagName.toLowerCase());
  const navLinks = Array.from(document.querySelectorAll('a[href]'))
    .filter(visible)
    .slice(0, 80)
    .map(a => ({
      text: clean(a.innerText || a.getAttribute('aria-label'), 60),
      href: a.href || a.getAttribute('href'),
    }))
    .filter(a => a.href && !a.href.startsWith('javascript:') && !a.href.startsWith('mailto:') && !a.href.startsWith('tel:'));
  const forms = Array.from(document.querySelectorAll('form'))
    .filter(visible)
    .slice(0, 15)
    .map((form, idx) => {
      const fields = Array.from(form.querySelectorAll('input, select, textarea'))
        .filter(f => f.type !== 'hidden' && visible(f))
        .slice(0, 25)
        .map(f => ({
          tag: f.tagName.toLowerCase(),
          type: f.type || 'text',
          name: f.name || '',
          id: f.id || '',
          label: labelFor(f),
          placeholder: clean(f.placeholder || '', 90),
          required: !!f.required,
          testid: f.getAttribute('data-testid') || '',
          inGlobalChrome: inChrome(f),
        }));
      const submitBtn = form.querySelector('button[type="submit"], input[type="submit"], button:not([type])');
      return {
        index: idx,
        action: form.getAttribute('action') || '',
        method: (form.getAttribute('method') || 'GET').toUpperCase(),
        submitText: (submitBtn && visible(submitBtn)) ? clean(submitBtn.innerText || submitBtn.value || submitBtn.getAttribute('aria-label'), 50) : '',
        inGlobalChrome: inChrome(form),
        fields,
      };
    });
  const standaloneInputs = Array.from(document.querySelectorAll('input, select, textarea, [role="textbox"]'))
    .filter(f => visible(f) && !f.closest('form') && f.type !== 'hidden' && f.type !== 'submit' && f.type !== 'button')
    .slice(0, 25)
    .map(f => ({
      tag: f.tagName.toLowerCase(),
      type: f.type || 'text',
      name: f.name || '',
      id: f.id || '',
      label: labelFor(f),
      placeholder: clean(f.placeholder || '', 90),
      required: !!f.required,
      testid: f.getAttribute('data-testid') || '',
      inGlobalChrome: inChrome(f),
    }));
  const buttons = Array.from(document.querySelectorAll('button, [role="button"], input[type="submit"]'))
    .filter(visible)
    .slice(0, 40)
    .map(b => ({
      text: clean(b.innerText || b.value || b.getAttribute('aria-label'), 60),
      type: b.getAttribute('type') || 'button',
      testid: b.getAttribute('data-testid') || '',
      inGlobalChrome: inChrome(b),
    }))
    .filter(b => b.text || b.testid);
  const tables = Array.from(document.querySelectorAll('table, [role="table"], [role="grid"]'))
    .filter(visible)
    .slice(0, 10)
    .map((tbl, idx) => {
      const headers = Array.from(tbl.querySelectorAll('th, [role="columnheader"]'))
        .map(h => clean(h.innerText, 40))
        .filter(Boolean)
        .slice(0, 15);
      const rows = tbl.querySelectorAll('tbody tr, [role="row"]').length;
      const rowActions = Array.from(tbl.querySelectorAll('button, a[href], [role="button"]'))
        .map(a => clean(a.innerText || a.getAttribute('aria-label'), 30))
        .filter(Boolean)
        .slice(0, 10);
      return { index: idx, headers, rowCount: rows, rowActions: [...new Set(rowActions)] };
    });
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'))
    .filter(visible)
    .slice(0, 15)
    .map(t => ({
      text: clean(t.innerText || t.getAttribute('aria-label'), 50),
      selected: t.getAttribute('aria-selected') === 'true',
      testid: t.getAttribute('data-testid') || '',
    }))
    .filter(t => t.text || t.testid);
  const switches = Array.from(document.querySelectorAll('[role="switch"], input[type="checkbox"]'))
    .filter(visible)
    .slice(0, 20)
    .map(sw => ({
      label: labelFor(sw) || clean(sw.getAttribute('aria-label') || sw.name || sw.id, 60),
      checked: sw.getAttribute('aria-checked') === 'true' || !!sw.checked,
      role: sw.getAttribute('role') || 'checkbox',
      id: sw.id || '',
      testid: sw.getAttribute('data-testid') || '',
    }));
  const customSelects = Array.from(document.querySelectorAll('[role="combobox"], [aria-haspopup="listbox"]'))
    .filter(visible)
    .slice(0, 15)
    .map(cs => ({
      label: labelFor(cs) || clean(cs.innerText || cs.getAttribute('aria-label'), 60),
      id: cs.id || '',
      testid: cs.getAttribute('data-testid') || '',
    }));
  const stuckLoaders = Array.from(document.querySelectorAll('[aria-busy="true"], [role="progressbar"], .skeleton, .animate-pulse'))
    .filter(visible).length;
  const chartsCount = Array.from(document.querySelectorAll('canvas, svg.recharts-surface, [data-chart]'))
    .filter(visible).length;
  const captchaSelectors = [
    ['reCAPTCHA', '.g-recaptcha, iframe[src*="recaptcha"]'],
    ['hCaptcha', '.h-captcha, iframe[src*="hcaptcha"]'],
    ['Cloudflare Turnstile', '.cf-turnstile, iframe[src*="challenges.cloudflare.com"]'],
    ['Altcha', 'altcha-widget'],
  ];
  const captchas = [];
  for (const [provider, sel] of captchaSelectors) {
    if (document.querySelector(sel)) captchas.push(provider);
  }
  const hudEl = document.getElementById('__qa_live_hud');
  if (hudEl) hudEl.style.display = 'none';
  const bodyVisibleText = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ').trim().slice(0, 12000);
  const identityCues = [];
  const cueEls = Array.from(document.querySelectorAll(
    'header a, header button, nav a, nav button, [class*="user" i], [class*="account" i], [class*="profile" i], [class*="admin" i], [data-testid*="user" i]'
  )).filter(visible).slice(0, 40);
  for (const el of cueEls) {
    const txt = clean(el.innerText || el.getAttribute('aria-label'), 55);
    if (!txt || txt.length < 2) continue;
    const href = (el.getAttribute && el.getAttribute('href')) || '';
    if (
      /login|sign\s*in|logout|sign\s*out|admin|dashboard|account|profile|orders|تسجيل|دخول|خروج|حساب|لوحة|إدارة|طلباتي/i.test(txt + ' ' + href)
      || (el.closest('header, nav') && el.tagName === 'BUTTON' && txt.length >= 4 && txt.length <= 35)
    ) {
      if (!identityCues.includes(txt)) identityCues.push(txt);
    }
    if (identityCues.length >= 10) break;
  }
  if (hudEl) hudEl.style.display = '';
  return {
    title: clean(document.title, 120),
    lang: document.documentElement.getAttribute('lang') || '',
    dir: document.documentElement.getAttribute('dir') || 'ltr',
    visibleText: bodyVisibleText,
    identityCues,
    headings,
    landmarks: [...new Set(landmarks)],
    navLinks,
    forms,
    standaloneInputs,
    buttons,
    tables,
    tabs,
    switches,
    customSelects,
    stuckLoaders,
    chartsCount,
    captchas,
  };
}
"""


def _extract_readme_overview(repo_path: Path) -> dict[str, Any]:
    """Extract concise product title and summary bullets/paragraphs from README.md."""
    for name in ("README.md", "readme.md", "README.rst"):
        p = repo_path / name
        if not p.exists():
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        title = ""
        summary_lines: list[str] = []
        headings: list[str] = []
        in_code = False
        for raw in lines[:120]:
            ln = raw.strip()
            if ln.startswith("```"):
                in_code = not in_code
                continue
            if in_code or not ln:
                continue
            if ln.startswith("# ") and not title:
                title = ln.lstrip("# ").strip()
            elif ln.startswith("## "):
                headings.append(ln.lstrip("# ").strip())
            elif not ln.startswith(("#", "!", "[!", "|", "---")) and len(summary_lines) < 4:
                summary_lines.append(ln[:220])
        return {
            "readmePath": name,
            "title": title,
            "summary": " ".join(summary_lines)[:500],
            "sections": headings[:12],
        }
    return {}


def scan_repository(repo_path: Path) -> dict[str, Any]:
    """Inspect a local repository for stack, architecture, models, controllers, auth, tests, and untested modules."""
    if not repo_path.exists():
        return {"exists": False, "path": str(repo_path)}

    frameworks: list[str] = []
    stacks: list[str] = []
    openapi_files: list[str] = []
    route_files: list[str] = []
    model_files: list[str] = []
    controller_files: list[str] = []
    test_files: list[str] = []
    auth_signals: set[str] = set()

    skip_parts = {"node_modules", ".git", "vendor", "__pycache__", ".venv", "venv", "qa-projects", ".pytest_cache", "build", "dist"}

    if (repo_path / "pyproject.toml").exists() or (repo_path / "pytest.ini").exists() or (repo_path / "requirements.txt").exists():
        stacks.append("python")
        if (repo_path / "tests").exists() or list(repo_path.glob("test_*.py")):
            frameworks.append("pytest")

    pkg_json = repo_path / "package.json"
    if pkg_json.exists():
        stacks.append("node")
        try:
            pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
            all_deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            for fw in ("vitest", "jest", "@playwright/test", "cypress"):
                if fw in all_deps:
                    frameworks.append(fw)
            for st in ("next", "react", "vue", "nuxt", "@angular/core", "express", "fastify", "@nestjs/core"):
                if st in all_deps:
                    stacks.append(st)
            for auth_dep in ("next-auth", "@auth/core", "jsonwebtoken", "passport", "firebase-admin", "@supabase/supabase-js", "@clerk/nextjs"):
                if auth_dep in all_deps:
                    auth_signals.add(auth_dep)
        except Exception:
            pass

    composer_json = repo_path / "composer.json"
    if composer_json.exists():
        stacks.append("php")
        if (repo_path / "artisan").exists():
            stacks.append("laravel")
        try:
            comp = json.loads(composer_json.read_text(encoding="utf-8"))
            deps = {**comp.get("require", {}), **comp.get("require-dev", {})}
            if "pestphp/pest" in deps:
                frameworks.append("pest")
            if "phpunit/phpunit" in deps:
                frameworks.append("phpunit")
            for auth_dep in ("laravel/sanctum", "laravel/passport", "spatie/laravel-permission", "tymon/jwt-auth"):
                if auth_dep in deps:
                    auth_signals.add(auth_dep)
        except Exception:
            pass

    if (repo_path / "pubspec.yaml").exists():
        stacks.append("flutter/dart")
        frameworks.append("flutter-test")

    for pattern in ("*openapi*.json", "*openapi*.yaml", "*openapi*.yml", "*swagger*.json", "*swagger*.yaml"):
        for hit in repo_path.rglob(pattern):
            if not (skip_parts & set(hit.parts)):
                openapi_files.append(str(hit.relative_to(repo_path)))
                if len(openapi_files) >= 10:
                    break

    route_hints = ("routes", "app/routes", "src/pages", "src/app", "pages", "lib/screens", "lib/pages")
    for hint in route_hints:
        candidate = repo_path / hint
        if candidate.exists() and candidate.is_dir():
            for f in candidate.rglob("*"):
                if f.is_file() and not (skip_parts & set(f.parts)) and len(route_files) < 40:
                    route_files.append(str(f.relative_to(repo_path)))

    model_hints = ("models", "app/Models", "src/models", "prisma", "lib/models", "entities", "schemas")
    for hint in model_hints:
        candidate = repo_path / hint
        if candidate.exists() and candidate.is_dir():
            for f in candidate.rglob("*"):
                if f.is_file() and not (skip_parts & set(f.parts)) and len(model_files) < 30:
                    model_files.append(str(f.relative_to(repo_path)))

    ctrl_hints = ("controllers", "app/Http/Controllers", "src/controllers", "api", "routers", "services", "qa_agent/engines", "lib/services")
    for hint in ctrl_hints:
        candidate = repo_path / hint
        if candidate.exists() and candidate.is_dir():
            for f in candidate.rglob("*"):
                if f.is_file() and f.suffix in (".py", ".ts", ".tsx", ".js", ".php", ".dart") and f.name != "__init__.py" and not (skip_parts & set(f.parts)) and len(controller_files) < 40:
                    controller_files.append(str(f.relative_to(repo_path)))

    for test_root in ("tests", "test", "__tests__", "spec"):
        candidate = repo_path / test_root
        if candidate.exists() and candidate.is_dir():
            for f in candidate.rglob("*"):
                if f.is_file() and not (skip_parts & set(f.parts)) and len(test_files) < 80:
                    test_files.append(str(f.relative_to(repo_path)))

    # Identify source modules/controllers that lack an obvious matching test file name
    test_blob = " ".join(Path(tf).stem.lower() for tf in test_files)
    untested_modules: list[str] = []
    for src_rel in controller_files:
        stem = Path(src_rel).stem.lower()
        for suffix in ("controller", "service", "router", "handler"):
            if stem.endswith(suffix) and len(stem) > len(suffix) + 2:
                stem = stem[: -len(suffix)].rstrip("_-")
        if stem and len(stem) >= 3 and stem not in test_blob:
            untested_modules.append(src_rel)

    for rel_list in (route_files, controller_files, model_files):
        for rel in rel_list:
            low = rel.lower()
            if any(tok in low for tok in ("auth", "login", "permission", "role", "rbac", "policy", "guard")):
                auth_signals.add(f"file:{rel}")

    return {
        "exists": True,
        "path": str(repo_path),
        "readme": _extract_readme_overview(repo_path),
        "stacks": sorted(set(stacks)),
        "testFrameworks": sorted(set(frameworks)),
        "openapiFiles": openapi_files,
        "routeFiles": route_files,
        "modelFiles": model_files,
        "controllerFiles": controller_files,
        "testFiles": test_files,
        "untestedModules": untested_modules[:25],
        "authSignals": sorted(auth_signals)[:15],
    }


def _normalize_crawl_url(raw_url: str) -> str:
    """Strip fragments and common tracking query parameters for stable crawl deduplication."""
    clean = urldefrag(raw_url)[0]
    parsed = urlparse(clean)
    if parsed.query:
        kept = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid", "mc_cid", "mc_eid")
        ]
        clean = urlunparse(parsed._replace(query=urlencode(kept)))
    return clean.rstrip("/") or clean


MODAL_EXTRACTION_JS = r"""
() => {
  const clean = (s, max = 90) => (s || '').replace(/\s+/g, ' ').trim().slice(0, max);
  const visible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const labelFor = (el) => {
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) return clean(lbl.innerText);
    }
    const parentLabel = el.closest('label');
    if (parentLabel) return clean(parentLabel.innerText);
    return '';
  };
  const dialogs = Array.from(document.querySelectorAll(
    '[role="dialog"], [aria-modal="true"], dialog[open], .modal.show, .modal[style*="block"], [class*="drawer" i], [class*="modal-content" i]'
  )).filter(visible);
  if (!dialogs.length) return null;
  const dlg = dialogs[dialogs.length - 1];
  const headingEl = dlg.querySelector('h1, h2, h3, h4, [class*="title" i]');
  const fields = Array.from(dlg.querySelectorAll('input, select, textarea'))
    .filter(f => f.type !== 'hidden' && f.type !== 'submit' && f.type !== 'button' && visible(f))
    .slice(0, 20)
    .map(f => ({
      tag: f.tagName.toLowerCase(),
      type: f.type || 'text',
      name: f.name || '',
      id: f.id || '',
      label: labelFor(f),
      placeholder: clean(f.placeholder || '', 80),
      required: !!f.required,
      testid: f.getAttribute('data-testid') || '',
    }));
  const submitBtn = Array.from(dlg.querySelectorAll('button[type="submit"], input[type="submit"], button'))
    .filter(visible)
    .find(b => !/close|cancel|إلغاء|إغلاق|×/i.test(clean(b.innerText || b.getAttribute('aria-label'), 40)));
  const switches = Array.from(dlg.querySelectorAll('[role="switch"], input[type="checkbox"]'))
    .filter(visible)
    .slice(0, 8)
    .map(sw => labelFor(sw) || clean(sw.name || sw.id, 40))
    .filter(Boolean);
  if (!fields.length && !switches.length) return null;
  return {
    title: headingEl ? clean(headingEl.innerText, 80) : '',
    submitText: submitBtn ? clean(submitBtn.innerText || submitBtn.value || submitBtn.getAttribute('aria-label'), 50) : '',
    fields,
    switches,
  };
}
"""

SAFE_MODAL_TRIGGER_RE = re.compile(
    r"^(?:\+\s*)?(?:add|new|create|insert|compose|إضافة|اضافة|جديد|إنشاء|انشاء)\b",
    re.IGNORECASE,
)
MODAL_CART_EXCLUDE_RE = re.compile(
    r"\b(?:to\s+cart|to\s+bag|to\s+basket|to\s+wishlist|to\s+favorites?|cart|basket|wishlist|order|buy|checkout)\b|سلة|السلة|المفضلة|شراء|طلب",
    re.IGNORECASE,
)


def _fetch_sitemap_urls(start_url: str, timeout: float = 3.0, max_urls: int = 120) -> list[str]:
    """Fetch `<origin>/sitemap.xml` (if available) to seed unlinked static pages without burning tokens."""
    parsed = urlparse(start_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return []
    sitemap_url = f"{parsed.scheme}://{parsed.netloc}/sitemap.xml"
    found: list[str] = []

    def _read_xml(u: str) -> str:
        req = urllib.request.Request(u, headers={"User-Agent": "qa-agent/2.3"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return ""
            return resp.read(250_000).decode("utf-8", errors="replace")

    try:
        xml_txt = _read_xml(sitemap_url)
        if not xml_txt or "<loc>" not in xml_txt.lower():
            return []
        locs = [m.group(1).strip() for m in re.finditer(r"<loc>\s*([^<\s]+)\s*</loc>", xml_txt, re.IGNORECASE)]
        if "<sitemapindex" in xml_txt.lower() and locs:
            child_xml = _read_xml(locs[0])
            locs = [m.group(1).strip() for m in re.finditer(r"<loc>\s*([^<\s]+)\s*</loc>", child_xml, re.IGNORECASE)]
        for loc in locs[:max_urls]:
            lp = urlparse(loc)
            if lp.netloc.lower() == parsed.netloc.lower():
                found.append(_normalize_crawl_url(loc))
    except Exception:
        return []
    return found


def _url_crawl_priority(
    url: str,
    depth: int,
    *,
    priority_paths: set[str],
    sibling_counts: dict[str, int],
) -> tuple[int, int]:
    """Rank frontier URLs so git-changed & clean functional routes always run before parameterized clones & query noise."""
    if depth == 0:
        return (0, 0)
    parsed = urlparse(url)
    clean_p = (parsed.path.rstrip("/") or "/").lower()
    if any(clean_p == pp or clean_p.endswith(pp) for pp in priority_paths if pp != "/"):
        return (0, depth)
    tk = route_template_key(url, sibling_parent_counts=dict(sibling_counts))
    is_param = any(tok in tk for tok in (":slug", ":param", ":id"))
    if parsed.query:
        return (3, depth)
    if is_param:
        return (2, depth)
    return (1, depth)


def capture_auth_state(project_dir: Path, base_url: str, *, state_filename: str = "auth-state.json") -> Path:
    """Open a headed Chromium browser with a floating `[Save QA Session & Continue]` button (no terminal stdin needed)."""
    surface = "dashboard" if "dashboard" in state_filename else "user"
    res = interactive_browser_login(project_dir, surface=surface, login_url=base_url)
    return Path(res["storageStatePath"])


def detect_questions_and_approvals(
    *,
    cfg: dict[str, Any],
    project_dir: Path,
    pages_discovered: list[dict[str, Any]],
    snapshots: list[dict[str, Any]],
    api_endpoints: set[str],
    captchas_detected: list[dict[str, Any]],
    repo_info: dict[str, Any] | None,
    apk_info: dict[str, Any] | None,
    dashboard_pages: list[dict[str, Any]] | None = None,
    dashboard_snapshots: list[dict[str, Any]] | None = None,
    domain_intel: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Surface structured openQuestions and approvalsNeeded so the AI agent never guesses silently."""
    open_questions: list[dict[str, Any]] = []
    approvals_needed: list[dict[str, Any]] = []

    env_name = str(cfg.get("environment", "staging")).lower()
    user_auth_active = has_active_auth(project_dir, cfg, surface="user")
    dash_auth_active = has_active_auth(project_dir, cfg, surface="dashboard")

    login_targets: list[str] = []
    write_form_targets: list[str] = []
    payment_or_email_targets: list[str] = []
    admin_or_role_targets: list[str] = []

    for snap in snapshots:
        url = str(snap.get("url") or snap.get("path") or "")
        path_low = str(snap.get("path") or "").lower()
        status = int(snap.get("status") or 0)
        if status in (401, 403) or any(tok in path_low for tok in ("/login", "/signin", "/sign-in", "/auth")):
            login_targets.append(url)
        if any(tok in path_low for tok in ("/admin", "/dashboard", "/account", "/billing", "/settings", "/workspace")):
            admin_or_role_targets.append(url)

        for form in snap.get("forms", []):
            fields = form.get("fields", [])
            sub_low = str(form.get("submitText") or "").lower()
            method = str(form.get("method") or "GET").upper()
            field_types = {str(f.get("type", "")).lower() for f in fields}
            field_names = " ".join(f"{f.get('name', '')} {f.get('label', '')}".lower() for f in fields)

            if "password" in field_types or "login" in sub_low or "sign in" in sub_low:
                login_targets.append(url)
            if method in ("POST", "PUT", "PATCH", "DELETE") or fields:
                write_form_targets.append(f"{url} ({form.get('submitText') or method})")
            if any(w in sub_low or w in field_names for w in ("pay", "card", "checkout", "purchase", "order", "contact", "message", "subscribe", "newsletter", "invite")):
                payment_or_email_targets.append(f"{url} ({form.get('submitText') or 'form'})")

    # 1. Approvals needed for side-effect / write / payment / email forms on non-local environments
    if write_form_targets and env_name != "local":
        approvals_needed.append(
            {
                "id": "APPROVAL-WRITES",
                "category": "write_forms",
                "question": f"Approve submitting synthetic form data on '{env_name}' ({len(write_form_targets)} form(s) found), or restrict to read-only & empty-required validation?",
                "reason": f"Environment is '{env_name}'; submitting forms may create database records or trigger emails/webhooks.",
                "options": [
                    "(Recommended) Read-only & safe client-side validation only (do not submit POST writes)",
                    "Approve synthetic form submissions on staging using qa.synthetic+test@example.com",
                ],
                "affectedTargets": write_form_targets[:8],
            }
        )

    if payment_or_email_targets:
        approvals_needed.append(
            {
                "id": "APPROVAL-SIDE-EFFECTS",
                "category": "payment_or_email",
                "question": "Checkout, contact, or email-triggering forms were detected. How should these flows be tested?",
                "reason": "Submitting payment, order, or contact forms can trigger real charges, tickets, or external emails.",
                "options": [
                    "(Recommended) Fill fields without final submit (zero external emails/orders)",
                    "Use provided sandbox/test-card credentials and approve full submission",
                    "Skip payment and contact forms completely",
                ],
                "affectedTargets": sorted(set(payment_or_email_targets))[:8],
            }
        )

    # 2. Approvals for sensitive Android APK permissions
    if apk_info and apk_info.get("packageName"):
        risky_perms = [
            p for p in apk_info.get("permissions", [])
            if any(k in p for k in ("CALL_PHONE", "SEND_SMS", "CAMERA", "RECORD_AUDIO", "ACCESS_FINE_LOCATION", "READ_CONTACTS", "BILLING"))
        ]
        if risky_perms:
            approvals_needed.append(
                {
                    "id": "APPROVAL-APK-PERMS",
                    "category": "mobile_permissions",
                    "question": f"APK '{apk_info['packageName']}' declares {len(risky_perms)} sensitive permission(s). Approve auto-granting (`adb install -g`) on the Android Emulator?",
                    "reason": f"Detected permissions: {', '.join(risky_perms[:5])}",
                    "options": [
                        "(Recommended) Approve auto-granting permissions on local Android Emulator only",
                        "Install without `-g` so runtime permission dialogs are tested manually/visually",
                    ],
                    "affectedTargets": risky_perms[:8],
                }
            )

    # 3. Open questions for authentication & test accounts (3 modes: sign-in yourself, token, or credentials)
    has_repo_auth = bool(repo_info and repo_info.get("authSignals"))
    if (login_targets or admin_or_role_targets or has_repo_auth) and not user_auth_active:
        open_questions.append(
            {
                "id": "QUESTION-AUTH",
                "category": "auth_credentials",
                "question": "Authentication/protected routes were detected and no user auth is configured yet. How would you like to authenticate?",
                "reason": "Testing protected pages, user flows, and API boundaries requires a live sign-in, token/cookie, or test credentials.",
                "options": [
                    "(Recommended) Sign in myself in a live browser window (`qa-agent auth --surface user --mode browser`)",
                    "Provide a Bearer Token, Session Cookie, or Auth Header (`qa-agent auth --surface user --mode token`)",
                    "Provide Test Login Data — Username/Email & Password (`qa-agent auth --surface user --mode credentials`)",
                    "Test public/unauthenticated pages and login-form validation only",
                ],
                "affectedTargets": sorted(set(login_targets + admin_or_role_targets))[:6] or (repo_info.get("authSignals", [])[:6] if repo_info else []),
            }
        )

    # 4. Open questions for RBAC / multi-role AuthZ boundaries
    mutating_or_api = [ep for ep in api_endpoints if any(tok in ep.lower() for tok in ("/api/", "/v1/", "/v2/", "/graphql", "/admin", "/user"))]
    if admin_or_role_targets or has_repo_auth or mutating_or_api:
        open_questions.append(
            {
                "id": "QUESTION-ROLES",
                "category": "user_roles",
                "question": "Which user roles or tenant boundaries should be included in the API & UI authorization (RBAC/IDOR) test matrix?",
                "reason": "Role/protected routes or API endpoints were detected during discovery.",
                "options": [
                    "(Recommended) Anonymous vs. authenticated standard user boundary checks",
                    "Multi-role matrix (Anonymous, User A vs. User B IDOR, and Admin)",
                    "Skip role/RBAC matrix for this run",
                ],
                "affectedTargets": (sorted(set(admin_or_role_targets))[:4] + sorted(mutating_or_api)[:4]),
            }
        )

    # 5. Open questions for CAPTCHA handling
    if captchas_detected:
        providers = sorted({c["provider"] for c in captchas_detected})
        open_questions.append(
            {
                "id": "QUESTION-CAPTCHA",
                "category": "captcha_handling",
                "question": f"CAPTCHA gate(s) detected ({', '.join(providers)}). Which compliant handling mode should the test plan use?",
                "reason": "CAPTCHAs are never bypassed; choose passive verification, staging test keys, or headed HITL pause.",
                "options": [
                    "(Recommended) Passive presence verification only (mark gated submit steps BLOCKED)",
                    "Headed Human-in-the-Loop pause (`--headed` + `hitl-pause` so I solve it live)",
                    "Staging test-key / bypass token is configured on this environment",
                ],
                "affectedTargets": [c["url"] for c in captchas_detected[:6]],
            }
        )

    # 6. Open questions for untested codebase modules / priority focus
    if repo_info and repo_info.get("untestedModules"):
        untested = repo_info["untestedModules"]
        open_questions.append(
            {
                "id": "QUESTION-CODE-GAPS",
                "category": "untested_modules",
                "question": f"Found {len(untested)} source module(s)/controller(s) without obvious matching test files. Include unit/integration gap focus in the QA roadmap?",
                "reason": f"Examples: {', '.join(untested[:4])}",
                "options": [
                    "(Recommended) Run existing test suite and highlight untested modules in the QA roadmap",
                    "Focus only on black-box Web/API/UIUX testing (skip codebase test suite)",
                ],
                "affectedTargets": untested[:10],
            }
        )

    # 7. Dashboard & Cross-Surface Mutation -> User View Verification Questions & Approvals
    dashboard_url = str(cfg.get("dashboardUrl") or "").strip()
    dash_snaps = dashboard_snapshots or []
    dash_auth_file = project_dir / cfg.get("auth", {}).get("dashboardStorageStatePath", "auth-dashboard.json")
    if dashboard_url:
        user_surfaces: list[str] = []
        if cfg.get("baseUrl"):
            user_surfaces.append(f"User Website ({cfg['baseUrl']})")
        if (apk_info and apk_info.get("packageName")) or cfg.get("apkPath"):
            user_surfaces.append(f"Android Mobile App ({(apk_info or {}).get('packageName') or cfg.get('apkPath')})")

        dash_mutators = sum(len(s.get("forms", [])) + len(s.get("switches", [])) + len(s.get("standaloneInputs", [])) for s in dash_snaps)
        if user_surfaces:
            approvals_needed.append(
                {
                    "id": "APPROVAL-DASHBOARD-SYNC",
                    "category": "cross_surface_mutations",
                    "question": (
                        f"Dashboard ({dashboard_url}) + {', '.join(user_surfaces)} configured. "
                        f"Approve deep functional testing: (1) full Customer E2E Order completion (offline/sandbox payment + Admin cancel/rollback), "
                        f"(2) full Admin CRUD (`Create -> Read -> Edit -> Verify -> Delete`) across entities ({dash_mutators} controls), and "
                        "(3) temporary restricted Role + Staff User creation (`{{RUN_TOKEN}}`-tagged) to verify live RBAC login permissions before automatic teardown?"
                    ),
                    "reason": "Professional functional QA requires testing real end-to-end transactions, full Admin CRUD lifecycles, and live multi-role permission enforcement with deterministic rollback.",
                    "options": [
                        "(Recommended) Approve full tagged (`{{RUN_TOKEN}}`) CRUD, E2E Order (offline/sandbox payment) & temporary Staff Role matrix with mandatory automatic delete/cancel rollback",
                        "Approve Admin CRUD & temporary Staff Role matrix with rollback, but stop right before final Customer Order submission",
                        "Read-only dashboard & storefront audit only (do not create or mutate any records)",
                    ],
                    "affectedTargets": [dashboard_url, *user_surfaces],
                }
            )

        if not dash_auth_active:
            open_questions.append(
                {
                    "id": "QUESTION-DASHBOARD-AUTH",
                    "category": "dashboard_auth",
                    "question": f"Dashboard ({dashboard_url}) has no active admin/operator auth configured yet. How would you like to authenticate into the Dashboard?",
                    "reason": "Testing complex dashboard tables, tabs, settings, and cross-surface mutations requires admin/operator auth separate from the end-user view.",
                    "options": [
                        "(Recommended) Sign in myself in a live browser window (`qa-agent auth --surface dashboard --mode browser`)",
                        "Provide a Dashboard Bearer Token, Cookie, or Auth Header (`qa-agent auth --surface dashboard --mode token`)",
                        "Provide Dashboard Login Data — Email/Username & Password (`qa-agent auth --surface dashboard --mode credentials`)",
                        "Test unauthenticated dashboard login/redirect screen only",
                    ],
                    "affectedTargets": [dashboard_url],
                }
            )

        if user_surfaces:
            composite_entities = [
                g["entity"]
                for g in (domain_intel or {}).get("crossSurfaceEntityGuidance", [])
                if g.get("suitability") == "composite_requires_children"
            ]
            precond_note = (
                f" Note: Codebase analysis found non-empty child visibility preconditions on {', '.join(composite_entities)} "
                "(empty records without active child items will NOT appear to customers!)."
                if composite_entities
                else ""
            )
            open_questions.append(
                {
                    "id": "QUESTION-CROSS-SURFACE-FLOWS",
                    "category": "cross_surface_flows",
                    "question": "Which Dashboard -> User View propagation flows should be prioritized in the Cross-Surface test suite?" + precond_note,
                    "reason": "Aligns dashboard mutations with real domain visibility preconditions on website and/or mobile app." + precond_note,
                    "options": [
                        "(Recommended) Self-contained entities (banners/announcements/pages/toggles) OR existing populated records edit+revert",
                        "Full composite creation (e.g. create parent + active child item together, verify on web/mobile, then roll back both)",
                        "User/account status or permission changes reflected in the customer session",
                    ],
                    "affectedTargets": [dashboard_url, *user_surfaces],
                }
            )

    return open_questions, approvals_needed


def _crawl_web_surface(
    *,
    start_url: str,
    snapshots_dir: Path,
    project_dir: Path,
    cfg: dict[str, Any],
    surface: str,
    page_limit: int,
    depth_limit: int,
    timeout_ms: int,
    same_origin_only: bool,
    explore_tabs: bool,
    api_endpoints: set[str],
    captchas_detected: list[dict[str, Any]],
    console_errors_total: list[dict[str, str]],
    is_headed: bool = False,
    slow_mo_ms: int = 0,
    seed_paths: list[str] | None = None,
    priority_paths: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Crawl a web surface with hybrid code/sitemap seeding, priority frontier, dropdown reveal, and safe modal probing."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is required. Install with: pip install -e .[web] && playwright install chromium") from exc

    snapshots_dir.mkdir(parents=True, exist_ok=True)
    pages_out: list[dict[str, Any]] = []
    snaps_out: list[dict[str, Any]] = []
    redirected_gates: list[dict[str, str]] = []
    origin = urlparse(start_url)
    base_url_cfg = str(cfg.get("baseUrl") or "").strip()
    dash_url_cfg = str(cfg.get("dashboardUrl") or "").strip()
    distinct_surfaces = bool(base_url_cfg and dash_url_cfg and base_url_cfg.rstrip("/") != dash_url_cfg.rstrip("/"))
    max_per_template = int(cfg.get("discovery", {}).get("maxPagesPerTemplate", 2))
    probe_modals = bool(cfg.get("discovery", {}).get("probeModals", True))
    prio_set = {p.lower().rstrip("/") or "/" for p in (priority_paths or set())}

    visited: set[str] = set()
    queued_set: set[str] = {_normalize_crawl_url(start_url)}
    path_query_counts: dict[str, int] = {}
    sibling_counts: dict[str, int] = {}
    template_counts: dict[str, int] = {}
    frontier: list[tuple[str, int]] = [(_normalize_crawl_url(start_url), 0)]
    seeds_injected = False

    surf_label = "DISCOVERY • DASHBOARD" if surface == "dashboard" else "DISCOVERY • USER SITE"
    surf_accent = "#a855f7" if surface == "dashboard" else "#38bdf8"

    with sync_playwright() as p:
        browser = launch_qa_browser(p, cfg, headed=is_headed, slow_mo_ms=min(slow_mo_ms, 180))
        ctx_kwargs = build_authenticated_context_kwargs(project_dir, cfg, surface=surface, viewport={"width": 1440, "height": 900})
        context = browser.new_context(**ctx_kwargs)
        prepare_authenticated_context(context, project_dir, cfg, surface=surface)
        install_live_hud(context, enabled=is_headed, surface_label=surf_label, accent_color=surf_accent)
        page = context.new_page()

        def on_request(req: Any) -> None:
            if req.resource_type in ("xhr", "fetch"):
                parsed = urlparse(req.url)
                api_endpoints.add(f"{req.method} {parsed.path}")

        page.on("request", on_request)

        while frontier and len(visited) < page_limit:
            frontier.sort(
                key=lambda item: _url_crawl_priority(
                    item[0], item[1], priority_paths=prio_set, sibling_counts=sibling_counts
                )
            )
            raw_url, depth = frontier.pop(0)
            clean_url = _normalize_crawl_url(raw_url)
            if clean_url in visited:
                continue
            parsed = urlparse(clean_url)
            if same_origin_only and parsed.netloc != origin.netloc:
                continue
            low_path = parsed.path.lower()
            if any(low_path.endswith(ext) for ext in SKIP_EXTENSIONS) or any(
                seg in low_path for seg in ("/export/csv", "/export/excel", "/export/xlsx", "/download/")
            ):
                continue

            # Enforce strict boundary between Admin Dashboard surface and Customer/User Storefront surface
            if distinct_surfaces and depth > 0:
                url_is_dash = is_dashboard_url(clean_url, base_url_cfg, dash_url_cfg)
                if surface == "dashboard" and not url_is_dash:
                    continue
                if surface == "user" and url_is_dash:
                    continue

            # Cap crawling of identical parameterized route templates (e.g. max 2 `/ar/product/*` and 2 `/ar/category/*`)
            tmpl_key = route_template_key(clean_url, sibling_parent_counts=sibling_counts)
            is_param_tmpl = any(tok in tmpl_key for tok in (":slug", ":param", ":id"))
            if is_param_tmpl and depth > 0:
                if template_counts.get(tmpl_key, 0) >= max_per_template:
                    continue
                template_counts[tmpl_key] = template_counts.get(tmpl_key, 0) + 1

            if parsed.query:
                pcount = path_query_counts.get(parsed.path, 0)
                if pcount >= 2:
                    continue
                path_query_counts[parsed.path] = pcount + 1

            visited.add(clean_url)
            page_errors: list[str] = []

            def on_console(msg: Any) -> None:
                if msg.type == "error":
                    page_errors.append(msg.text[:160])

            page.on("console", on_console)
            status_code = 0
            snapshot: dict[str, Any] = {}
            tab_panels_discovered: list[dict[str, Any]] = []
            effective_url = clean_url
            try:
                update_live_hud(
                    page,
                    enabled=is_headed,
                    title=f"QA-Agent Live • {surf_label}",
                    step=f"Crawling [{len(visited)}/{page_limit}] {clean_url}",
                )
                resp = page.goto(clean_url, wait_until="domcontentloaded", timeout=timeout_ms)
                status_code = resp.status if resp else 0
                try:
                    page.wait_for_load_state("networkidle", timeout=min(2500, timeout_ms))
                except Exception:
                    page.wait_for_timeout(200)
                if page.url and page.url.startswith(("http://", "https://")):
                    effective_url = _normalize_crawl_url(page.url)
                    if depth == 0:
                        origin = urlparse(effective_url)
                        visited.add(effective_url)
                    elif effective_url != clean_url:
                        redirected_gates.append({"requestedUrl": clean_url, "redirectedTo": effective_url})
                        if effective_url in visited:
                            continue
                        visited.add(effective_url)
                update_live_hud(
                    page,
                    enabled=is_headed,
                    title=f"QA-Agent Live • {surf_label}",
                    step=f"Analyzing DOM, forms, tables & APIs on {effective_url}",
                )
                snapshot = page.evaluate(UI_EXTRACTION_JS)
                # Strip inline admin-action forms from Customer/User surface snapshots so admin widgets never leak into user plans
                if distinct_surfaces and surface == "user" and snapshot.get("forms"):
                    snapshot["forms"] = [
                        fm for fm in snapshot["forms"]
                        if not (fm.get("action") and is_dashboard_url(urljoin(effective_url, fm["action"]), base_url_cfg, dash_url_cfg))
                    ]

                # Explore SPA [role="tab"] panels on complex dashboards without leaving the route
                if explore_tabs and snapshot.get("tabs"):
                    for tab_info in snapshot["tabs"][:5]:
                        t_label = tab_info.get("text")
                        if not t_label or tab_info.get("selected"):
                            continue
                        try:
                            update_live_hud(
                                page,
                                enabled=is_headed,
                                title=f"QA-Agent Live • {surf_label}",
                                step=f"Exploring SPA Tab '{t_label}' on {effective_url}",
                            )
                            page.get_by_role("tab", name=t_label).first.click(timeout=3000)
                            page.wait_for_timeout(250)
                            sub_snap = page.evaluate(UI_EXTRACTION_JS)
                            tab_panels_discovered.append(
                                {
                                    "tab": t_label,
                                    "tables": len(sub_snap.get("tables", [])),
                                    "forms": len(sub_snap.get("forms", [])),
                                    "switches": len(sub_snap.get("switches", [])),
                                }
                            )
                            for lnk in sub_snap.get("navLinks", []):
                                if lnk not in snapshot.get("navLinks", []):
                                    snapshot.setdefault("navLinks", []).append(lnk)
                        except Exception:
                            pass

                # Probe header/account dropdown menus on root landing page (`depth == 0`) to reveal hidden routes (e.g. /orders, /addresses)
                if depth == 0:
                    dropdown_triggers = page.locator(
                        "header [aria-haspopup], nav [aria-haspopup], header [aria-expanded='false'], nav [aria-expanded='false']"
                    )
                    trig_count = min(4, dropdown_triggers.count())
                    for tidx in range(trig_count):
                        try:
                            trg = dropdown_triggers.nth(tidx)
                            if not trg.is_visible():
                                continue
                            before_u = page.url
                            trg.click(timeout=1500)
                            page.wait_for_timeout(180)
                            if page.url == before_u:
                                dd_snap = page.evaluate(UI_EXTRACTION_JS)
                                for lnk in dd_snap.get("navLinks", []):
                                    if lnk not in snapshot.get("navLinks", []):
                                        snapshot.setdefault("navLinks", []).append(lnk)
                                page.keyboard.press("Escape")
                                page.wait_for_timeout(100)
                            else:
                                snapshot.setdefault("navLinks", []).append({"text": "dropdown-nav", "href": page.url})
                                page.goto(effective_url, wait_until="domcontentloaded", timeout=timeout_ms)
                        except Exception:
                            pass

                # Safe Non-Destructive Modal / Slide-Over Drawer Probing (`[role="dialog"]`) on pages whose create/add logic opens in a modal
                discovered_modals: list[dict[str, Any]] = []
                non_global_forms = [f for f in snapshot.get("forms", []) if not f.get("inGlobalChrome")]
                if probe_modals and len(non_global_forms) <= 1 and status_code < 400:
                    modal_btns = [
                        b for b in snapshot.get("buttons", [])
                        if not b.get("inGlobalChrome")
                        and b.get("text")
                        and SAFE_MODAL_TRIGGER_RE.search(b["text"])
                        and not MODAL_CART_EXCLUDE_RE.search(b["text"])
                    ][:2]
                    for mbtn in modal_btns:
                        btxt = mbtn["text"]
                        try:
                            update_live_hud(
                                page,
                                enabled=is_headed,
                                title=f"QA-Agent Live • {surf_label}",
                                step=f"Probing dialog trigger '{btxt}' on {effective_url}",
                            )
                            before_u = page.url
                            page.get_by_role("button", name=btxt).first.click(timeout=2000)
                            page.wait_for_timeout(250)
                            if _normalize_crawl_url(page.url) == _normalize_crawl_url(before_u):
                                modal_info = page.evaluate(MODAL_EXTRACTION_JS)
                                if modal_info:
                                    modal_info["triggerButton"] = btxt
                                    discovered_modals.append(modal_info)
                                page.keyboard.press("Escape")
                                page.wait_for_timeout(120)
                            else:
                                snapshot.setdefault("navLinks", []).append({"text": btxt, "href": page.url})
                                page.goto(effective_url, wait_until="domcontentloaded", timeout=timeout_ms)
                        except Exception:
                            pass
                if discovered_modals:
                    snapshot["discoveredModals"] = discovered_modals
            except Exception as exc:
                page_errors.append(f"Navigation error: {str(exc)[:180]}")
            finally:
                page.remove_listener("console", on_console)

            eff_parsed = urlparse(effective_url)
            url_hash = hashlib.sha1(effective_url.encode("utf-8")).hexdigest()[:6]
            slug = f"{slugify(eff_parsed.path or 'home')}-{url_hash}"
            snap_file = snapshots_dir / f"{slug}.json"
            snap_payload = {
                "url": effective_url,
                "path": eff_parsed.path or "/",
                "status": status_code,
                "depth": depth,
                "consoleErrors": page_errors[:10],
                "exploredTabPanels": tab_panels_discovered,
                **snapshot,
            }
            snap_file.write_text(json.dumps(snap_payload, indent=2), encoding="utf-8")
            snaps_out.append(snap_payload)

            for c in snapshot.get("captchas", []):
                captchas_detected.append({"url": effective_url, "provider": c})
            for e in page_errors[:5]:
                console_errors_total.append({"url": effective_url, "error": e})

            pages_out.append(
                {
                    "url": effective_url,
                    "path": eff_parsed.path or "/",
                    "status": status_code,
                    "title": snapshot.get("title", ""),
                    "forms": len(snapshot.get("forms", [])),
                    "modals": len(snapshot.get("discoveredModals", [])),
                    "standaloneInputs": len(snapshot.get("standaloneInputs", [])),
                    "buttons": len(snapshot.get("buttons", [])),
                    "tables": len(snapshot.get("tables", [])),
                    "tabs": len(snapshot.get("tabs", [])),
                    "switches": len(snapshot.get("switches", [])),
                    "customSelects": len(snapshot.get("customSelects", [])),
                    "stuckLoaders": int(snapshot.get("stuckLoaders", 0)),
                    "captchas": snapshot.get("captchas", []),
                    "consoleErrors": len(page_errors),
                    "snapshot": str(snap_file.relative_to(project_dir)),
                }
            )

            # Do not expand storefront links if a dashboard start_url redirected out of dashboard scope (e.g. to /login or /)
            landed_outside_dashboard = bool(
                distinct_surfaces and surface == "dashboard" and not is_dashboard_url(effective_url, base_url_cfg, dash_url_cfg)
            )

            def _enqueue(candidate_url: str, next_depth: int) -> None:
                norm_u = _normalize_crawl_url(candidate_url)
                if norm_u in visited or norm_u in queued_set:
                    return
                if distinct_surfaces:
                    cand_is_dash = is_dashboard_url(norm_u, base_url_cfg, dash_url_cfg)
                    if surface == "dashboard" and not cand_is_dash:
                        return
                    if surface == "user" and cand_is_dash:
                        return
                queued_set.add(norm_u)
                frontier.append((norm_u, next_depth))

            # Inject code-declared static GET routes + sitemap.xml URLs once after landing on depth 0 (resolving active locale prefix if any!)
            if not seeds_injected and not landed_outside_dashboard:
                seeds_injected = True
                eff_segs = [s for s in eff_parsed.path.strip("/").split("/") if s]
                active_locale = eff_segs[0] if (surface == "user" and eff_segs and is_locale_segment(eff_segs[0])) else ""
                origin_root = f"{eff_parsed.scheme}://{eff_parsed.netloc}"
                for sp in seed_paths or []:
                    sp_clean = "/" + sp.lstrip("/")
                    sp_first = sp_clean.strip("/").split("/")[0] if sp_clean != "/" else ""
                    if active_locale and sp_first and not is_locale_segment(sp_first) and not is_dashboard_url(origin_root + sp_clean, base_url_cfg, dash_url_cfg):
                        _enqueue(f"{origin_root}/{active_locale}{sp_clean}", 1)
                    else:
                        _enqueue(f"{origin_root}{sp_clean}", 1)
                if surface == "user":
                    for sm_url in _fetch_sitemap_urls(effective_url):
                        _enqueue(sm_url, 1)

            if depth < depth_limit and not landed_outside_dashboard:
                for link in snapshot.get("navLinks", []):
                    href = link.get("href", "")
                    if not href:
                        continue
                    _enqueue(urljoin(effective_url, href), depth + 1)

        browser.close()
    if redirected_gates and pages_out:
        first_snap_path = project_dir / pages_out[0]["snapshot"]
        if first_snap_path.exists():
            try:
                s0 = json.loads(first_snap_path.read_text(encoding="utf-8"))
                s0["stateGatedRedirects"] = redirected_gates[:15]
                first_snap_path.write_text(json.dumps(s0, indent=2), encoding="utf-8")
            except Exception:
                pass
        if snaps_out:
            snaps_out[0]["stateGatedRedirects"] = redirected_gates[:15]
    return pages_out, snaps_out


def discover_project(
    project_dir: Path,
    *,
    max_pages: int | None = None,
    max_depth: int | None = None,
    repo_path: Path | None = None,
    auth_capture: bool = False,
    dashboard_auth_capture: bool = False,
    headed: bool = False,
    headless: bool = False,
    slow_mo_ms: int | None = None,
) -> dict[str, Any]:
    """Run user-web crawl + complex dashboard crawl + repo scan + APK manifest scan and surface questions/approvals."""
    cfg = load_config(project_dir)
    is_headed, eff_slow = resolve_visual_mode(cfg, headed_flag=headed, headless_flag=headless, slow_mo_override=slow_mo_ms)
    base_url: str = cfg.get("baseUrl", "").strip()
    dashboard_url: str = cfg.get("dashboardUrl", "").strip()
    disc_cfg = cfg.get("discovery", {})
    page_limit = max_pages or int(disc_cfg.get("maxPages", 25))
    depth_limit = max_depth or int(disc_cfg.get("maxDepth", 3))
    timeout_ms = int(disc_cfg.get("timeoutMs", 15000))
    same_origin_only = bool(disc_cfg.get("sameOriginOnly", True))
    explore_tabs = bool(disc_cfg.get("exploreSpaTabs", True))

    discovery_dir = project_dir / "discovery"
    snapshots_dir = discovery_dir / "ui-snapshots"
    dash_snapshots_dir = discovery_dir / "dashboard-snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)

    user_auth_name = cfg.get("auth", {}).get("storageStatePath", "auth-state.json")
    dash_auth_name = cfg.get("auth", {}).get("dashboardStorageStatePath", "auth-dashboard.json")

    if auth_capture and base_url:
        capture_auth_state(project_dir, base_url, state_filename=user_auth_name)
    if dashboard_auth_capture and dashboard_url:
        capture_auth_state(project_dir, dashboard_url, state_filename=dash_auth_name)

    repo_info: dict[str, Any] | None = None
    effective_repo = repo_path or (Path(cfg["repoPath"]) if cfg.get("repoPath") else None)
    if effective_repo:
        repo_info = scan_repository(effective_repo)

    repos_for_intel: list[Path] = []
    if effective_repo and effective_repo.exists():
        repos_for_intel.append(effective_repo)
    if cfg.get("mobileRepoPath") and Path(cfg["mobileRepoPath"]).exists():
        repos_for_intel.append(Path(cfg["mobileRepoPath"]))
    elif cfg.get("apkPath"):
        # Auto-infer mobile Flutter/Android source root if APK sits inside `<mobile_repo>/build/...`
        apk_p = Path(cfg["apkPath"])
        for parent in apk_p.parents:
            if (parent / "pubspec.yaml").exists() or (parent / "app" / "build.gradle").exists() or (parent / "package.json").exists():
                if parent not in repos_for_intel:
                    repos_for_intel.append(parent)
                break

    domain_intel: dict[str, Any] | None = None
    if repos_for_intel:
        domain_intel = analyze_repositories(repos_for_intel, discovery_dir=discovery_dir)

    apk_info: dict[str, Any] | None = None
    if cfg.get("apkPath") and Path(cfg["apkPath"]).exists():
        from qa_agent.engines.android_apk import inspect_apk

        apk_info = inspect_apk(Path(cfg["apkPath"]))

    pages_discovered: list[dict[str, Any]] = []
    collected_snapshots: list[dict[str, Any]] = []
    dashboard_pages: list[dict[str, Any]] = []
    dashboard_snapshots: list[dict[str, Any]] = []
    api_endpoints: set[str] = set()
    captchas_detected: list[dict[str, Any]] = []
    console_errors_total: list[dict[str, str]] = []

    code_seed_paths: list[str] = list(((domain_intel or {}).get("routes") or {}).get("staticWebSeedPaths") or [])
    git_priority_paths: set[str] = set(((domain_intel or {}).get("gitChangeRadar") or {}).get("priorityRoutes") or [])

    surface_roles: dict[str, Any] = {}
    if base_url:
        for old_f in snapshots_dir.glob("*.json"):
            old_f.unlink(missing_ok=True)
        if dashboard_url and has_active_auth(project_dir, cfg, surface="user"):
            u_role = verify_surface_session_role(project_dir, cfg, surface="user")
            surface_roles["user"] = u_role
            sec_data = load_auth_secrets(project_dir)
            sec_data.setdefault("surfaces", {}).setdefault("user", {}).update(
                {
                    "detectedRole": u_role.get("detectedRole", ""),
                    "roleMismatch": bool(u_role.get("roleMismatch", False)),
                    "roleWarning": u_role.get("roleWarning", ""),
                }
            )
            _save_auth_secrets(project_dir, sec_data)
        pages_discovered, collected_snapshots = _crawl_web_surface(
            start_url=base_url,
            snapshots_dir=snapshots_dir,
            project_dir=project_dir,
            cfg=cfg,
            surface="user",
            page_limit=page_limit,
            depth_limit=depth_limit,
            timeout_ms=timeout_ms,
            same_origin_only=same_origin_only,
            explore_tabs=explore_tabs,
            api_endpoints=api_endpoints,
            captchas_detected=captchas_detected,
            console_errors_total=console_errors_total,
            is_headed=is_headed,
            slow_mo_ms=eff_slow,
            seed_paths=code_seed_paths,
            priority_paths=git_priority_paths,
        )

    if dashboard_url:
        if dash_snapshots_dir.exists():
            for old_f in dash_snapshots_dir.glob("*.json"):
                old_f.unlink(missing_ok=True)
        if has_active_auth(project_dir, cfg, surface="dashboard"):
            surface_roles["dashboard"] = verify_surface_session_role(project_dir, cfg, surface="dashboard")
        dashboard_pages, dashboard_snapshots = _crawl_web_surface(
            start_url=dashboard_url,
            snapshots_dir=dash_snapshots_dir,
            project_dir=project_dir,
            cfg=cfg,
            surface="dashboard",
            page_limit=page_limit,
            depth_limit=depth_limit,
            timeout_ms=timeout_ms,
            same_origin_only=same_origin_only,
            explore_tabs=True,
            api_endpoints=api_endpoints,
            captchas_detected=captchas_detected,
            console_errors_total=console_errors_total,
            is_headed=is_headed,
            slow_mo_ms=eff_slow,
            seed_paths=code_seed_paths,
            priority_paths=git_priority_paths,
        )

    open_questions, approvals_needed = detect_questions_and_approvals(
        cfg=cfg,
        project_dir=project_dir,
        pages_discovered=pages_discovered,
        snapshots=collected_snapshots,
        api_endpoints=api_endpoints,
        captchas_detected=captchas_detected,
        repo_info=repo_info,
        apk_info=apk_info,
        dashboard_pages=dashboard_pages,
        dashboard_snapshots=dashboard_snapshots,
        domain_intel=domain_intel,
    )

    # Surface urgent question if Admin and Customer sessions are mixed up across surfaces!
    for surf_name, rinfo in surface_roles.items():
        if rinfo.get("roleMismatch") and rinfo.get("roleWarning"):
            open_questions.insert(
                0,
                {
                    "id": f"QUESTION-AUTH-ROLE-CONFLICT-{surf_name.upper()}",
                    "category": "auth_role_conflict",
                    "question": rinfo["roleWarning"],
                    "reason": "Admin and Customer sessions must remain strictly separated so Admin widgets do not pollute Customer tests and Dashboard routes run with Admin privileges.",
                    "options": [
                        f"(Recommended) Re-authenticate `--surface {surf_name}` with the correct {'Admin' if surf_name == 'dashboard' else 'Customer (non-admin)'} account and re-run `qa-agent discover`",
                        "Clear `auth-state.json` on `--surface user` and test the Storefront as an anonymous Guest",
                    ],
                    "affectedTargets": [dashboard_url if surf_name == "dashboard" else base_url],
                },
            )

    index = {
        "schemaVersion": 3,
        "generatedAt": utc_now_iso(),
        "project": cfg.get("project"),
        "baseUrl": base_url,
        "dashboardUrl": dashboard_url,
        "authFingerprint": compute_auth_fingerprint(project_dir, cfg),
        "surfaceRoles": surface_roles,
        "pagesCount": len(pages_discovered),
        "pages": pages_discovered,
        "dashboardPagesCount": len(dashboard_pages),
        "dashboardPages": dashboard_pages,
        "apiEndpoints": sorted(api_endpoints),
        "captchasDetected": captchas_detected,
        "consoleErrors": console_errors_total[:30],
        "repository": repo_info,
        "domainIntelligence": domain_intel,
        "apk": apk_info,
        "openQuestions": open_questions,
        "approvalsNeeded": approvals_needed,
    }
    (discovery_dir / "discovery-index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")

    # Compact human/agent readable summary (token-efficient entry file)
    lines = [
        f"# Discovery Summary — {cfg.get('project')}",
        "",
        f"- **User Base URL**: `{base_url or 'N/A'}`",
        f"- **Dashboard URL**: `{dashboard_url or 'N/A'}`",
        f"- **User Pages Crawled**: {len(pages_discovered)}",
        f"- **Dashboard Pages Crawled**: {len(dashboard_pages)}",
        f"- **API Endpoints Captured**: {len(api_endpoints)}",
        f"- **CAPTCHAs Detected**: {len(captchas_detected)}",
        f"- **Console Errors Seen**: {len(console_errors_total)}",
        f"- **Approvals Needed Before Run**: {len(approvals_needed)}",
        f"- **Open Clarifying Questions**: {len(open_questions)}",
    ]
    if apk_info and apk_info.get("packageName"):
        lines.extend(
            [
                f"- **Android APK**: `{apk_info['packageName']}` v{apk_info.get('versionName') or '?'} (activity: `{apk_info.get('launchableActivity') or 'auto'}`)",
                f"- **APK Permissions**: {len(apk_info.get('permissions', []))}",
            ]
        )
    if repo_info and repo_info.get("exists"):
        lines.extend(
            [
                f"- **Repo Path**: `{repo_info['path']}`",
                f"- **Detected Stacks**: {', '.join(repo_info['stacks']) or 'unknown'}",
                f"- **Detected Test Frameworks**: {', '.join(repo_info['testFrameworks']) or 'none'}",
                f"- **OpenAPI Specs**: {', '.join(repo_info['openapiFiles']) or 'none'}",
                f"- **Controllers/Modules**: {len(repo_info.get('controllerFiles', []))} ({len(repo_info.get('untestedModules', []))} without matching test file)",
            ]
        )
    if domain_intel:
        lines.extend(
            [
                f"- **Domain Entities & Visibility Rules**: {domain_intel.get('entitiesCount', 0)} entities, {domain_intel.get('visibilityRulesCount', 0)} customer visibility filter(s) (`discovery/domain-intelligence.md`)",
            ]
        )
    if approvals_needed:
        lines.extend(["", "## Approvals Required (Ask User via `ask_question`)", ""])
        for ap in approvals_needed:
            lines.append(f"- **[{ap['id']}]** {ap['question']} *(Reason: {ap['reason']})*")
    if open_questions:
        lines.extend(["", "## Open Clarifying Questions (Ask User via `ask_question`)", ""])
        for oq in open_questions:
            lines.append(f"- **[{oq['id']}]** {oq['question']} *(Reason: {oq['reason']})*")
    if dashboard_pages:
        lines.extend(["", "## Dashboard Pages (Control Plane)", "", "| Path | Status | Title | Tables | Tabs | Forms | Toggles |", "|---|---:|---|---:|---:|---:|---:|"])
        for pg in dashboard_pages:
            lines.append(
                f"| `{pg['path']}` | {pg['status']} | {pg['title'][:40]} | {pg.get('tables', 0)} | {pg.get('tabs', 0)} | {pg['forms']} | {pg.get('switches', 0)} |"
            )
    if pages_discovered:
        lines.extend(["", "## Pages", "", "| Path | Status | Title | Forms | Buttons | Errors |", "|---|---:|---|---:|---:|---:|"])
        for pg in pages_discovered:
            lines.append(
                f"| `{pg['path']}` | {pg['status']} | {pg['title'][:45]} | {pg['forms']} | {pg['buttons']} | {pg['consoleErrors']} |"
            )
    if api_endpoints:
        lines.extend(["", "## Captured XHR/Fetch Endpoints", ""])
        for ep in sorted(api_endpoints)[:40]:
            lines.append(f"- `{ep}`")
    if captchas_detected:
        lines.extend(["", "## CAPTCHA Gates Detected (Controlled Handling Required)", ""])
        for cap in captchas_detected:
            lines.append(f"- `{cap['url']}` — {cap['provider']}")

    (discovery_dir / "discovery-summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        from qa_agent.core.ai_brief import build_ai_architect_brief

        build_ai_architect_brief(project_dir)
        index["aiArchitectBrief"] = "discovery/ai-architect-brief.md"
        (discovery_dir / "discovery-index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    except Exception:
        pass
    return index
