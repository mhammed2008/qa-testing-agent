"""AI Project Understanding, Multi-Phase QA Roadmap, and Black-Box/Codebase Test Plan Synthesizer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from urllib.parse import urlparse

from qa_agent.core.models import utc_now_iso
from qa_agent.core.plan_gate import init_or_refresh_plan_approval
from qa_agent.core.project import load_config
from qa_agent.core.surfaces import route_template_key
from qa_agent.engines.api_security import _load_openapi_get_scenarios

DESTRUCTIVE_SUBMIT_WORDS = (
    "delete", "remove", "pay", "purchase", "order", "transfer", "cancel account",
    "close account", "logout", "log out", "sign out", "unsubscribe", "deactivate",
    "erase", "reset", "revoke", "terminate", "buy", "checkout", "send", "contact",
    "subscribe",
)


def _sample_value_for_field(field: dict[str, Any], *, negative: bool = False) -> str:
    ftype = (field.get("type") or "text").lower()
    name = f"{field.get('name', '')} {field.get('label', '')} {field.get('placeholder', '')}".lower()
    if negative:
        if ftype == "email" or "email" in name:
            return "not-an-email@@@"
        if ftype == "number" or "age" in name or "qty" in name:
            return "-999999"
        if ftype == "url":
            return "ht!tp://bad url"
        return "A" * 260
    if ftype == "email" or "email" in name:
        return "qa.synthetic+test@example.com"
    if ftype == "password":
        return "QaSynthetic!2026"
    if ftype == "tel" or "phone" in name:
        return "+15550100199"
    if ftype == "number":
        return "1"
    if ftype == "url":
        return "https://example.com"
    if "search" in name or "ابحث" in name or ftype == "search":
        return "test"
    return "QA Synthetic Input"


def _locator_for_field(field: dict[str, Any]) -> dict[str, Any]:
    if field.get("testid"):
        return {"by": "testid", "value": field["testid"]}
    if field.get("label"):
        return {"by": "label", "value": field["label"]}
    if field.get("placeholder"):
        return {"by": "placeholder", "value": field["placeholder"]}
    if field.get("name"):
        return {"by": "css", "value": f"[name='{field['name']}']"}
    if field.get("id"):
        return {"by": "css", "value": f"#{field['id']}"}
    return {"by": "css", "value": field.get("tag", "input")}


def _synthesize_api_scenarios(
    cfg: dict[str, Any],
    disc: dict[str, Any],
    project_dir: Path,
) -> dict[str, Any]:
    """Synthesize read-safe API & OWASP checks from baseUrl, captured XHR GET endpoints, and OpenAPI specs."""
    base_url = str(cfg.get("baseUrl") or "").strip()
    api_scenarios: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    if base_url:
        seen_paths.add("/")
        api_scenarios.append(
            {
                "id": "API-HEALTH-001",
                "title": f"Base URL HTTP reachability & OWASP security headers ({base_url})",
                "method": "GET",
                "path": "/",
                "severity": "HIGH",
                "expectStatus": [200, 204, 301, 302],
            }
        )

    # Captured XHR/fetch GET endpoints from web discovery
    xhr_idx = 0
    for ep in disc.get("apiEndpoints", []):
        parts = str(ep).strip().split(None, 1)
        if len(parts) != 2:
            continue
        method, path = parts[0].upper(), parts[1]
        if method != "GET" or path in seen_paths:
            continue
        seen_paths.add(path)
        xhr_idx += 1
        api_scenarios.append(
            {
                "id": f"DISC-API-{xhr_idx:03d}",
                "title": f"Discovered XHR GET {path}",
                "method": "GET",
                "path": path,
                "severity": "HIGH",
                "expectStatus": [200, 204, 304, 401, 403],
            }
        )
        if xhr_idx >= 20:
            break

    # Configured or repo-discovered OpenAPI spec
    spec_candidates: list[Path] = []
    if cfg.get("openapiSpec"):
        spec_candidates.append(Path(cfg["openapiSpec"]))
    repo = disc.get("repository") or {}
    if repo.get("exists") and repo.get("path"):
        for rel in repo.get("openapiFiles", [])[:2]:
            spec_candidates.append(Path(repo["path"]) / rel)

    for sp in spec_candidates:
        for sc in _load_openapi_get_scenarios(sp):
            p = str(sc.get("path") or "")
            if p and p not in seen_paths:
                seen_paths.add(p)
                api_scenarios.append(sc)

    return {
        "version": 3,
        "generatedAt": utc_now_iso(),
        "autoSynthesized": True,
        "roles": {
            "userA": {"Authorization": "Bearer ${QA_USER_A_TOKEN}"},
            "userB": {"Authorization": "Bearer ${QA_USER_B_TOKEN}"},
            "admin": {"Authorization": "Bearer ${QA_ADMIN_TOKEN}"},
        },
        "scenarios": api_scenarios,
    }


def _build_project_understanding_md(
    *,
    cfg: dict[str, Any],
    disc: dict[str, Any],
    pages: list[dict[str, Any]],
    snapshots: list[dict[str, Any]],
    open_questions: list[dict[str, Any]],
    approvals_needed: list[dict[str, Any]],
) -> str:
    """Build plans/project-understanding.md summarizing product purpose, architecture, flows, risks, and unknowns."""
    project_name = cfg.get("project", "qa-project")
    base_url = cfg.get("baseUrl") or "N/A"
    env_name = cfg.get("environment", "staging")
    repo = disc.get("repository") or {}
    apk = disc.get("apk") or {}
    readme = repo.get("readme") or {}

    inferred_titles = [s.get("title") for s in snapshots if s.get("title")]
    headings: list[str] = []
    for s in snapshots[:6]:
        for h in s.get("headings", [])[:4]:
            if h.get("text") and h["text"] not in headings:
                headings.append(h["text"])

    product_headline = (
        readme.get("title")
        or (inferred_titles[0] if inferred_titles else "")
        or apk.get("appLabel")
        or apk.get("packageName")
        or project_name
    )
    product_desc = readme.get("summary") or (
        f"Discovered key sections: {', '.join(headings[:8])}." if headings else "Target initialized for structured QA analysis."
    )

    enabled_platforms = [k for k, v in (cfg.get("platforms") or {}).items() if isinstance(v, dict) and v.get("enabled")]
    total_forms = sum(int(p.get("forms", 0)) for p in pages)
    total_spa_inputs = sum(int(p.get("standaloneInputs", 0)) for p in pages)
    total_buttons = sum(int(p.get("buttons", 0)) for p in pages)
    dash_pages = disc.get("dashboardPages", [])
    dash_tables = sum(int(p.get("tables", 0)) for p in dash_pages) + sum(int(p.get("tables", 0)) for p in pages)
    dash_tabs = sum(int(p.get("tabs", 0)) for p in dash_pages) + sum(int(p.get("tabs", 0)) for p in pages)
    dash_toggles = sum(int(p.get("switches", 0)) for p in dash_pages) + sum(int(p.get("switches", 0)) for p in pages)

    lines = [
        f"# Project Understanding & Risk Profile — {project_name}",
        "",
        f"- **Inferred Product / Target**: **{product_headline}**",
        f"- **Environment**: `{env_name}` | **User Base URL**: `{base_url}` | **Dashboard URL**: `{cfg.get('dashboardUrl') or 'N/A'}`",
        f"- **Active QA Domains**: {', '.join(f'`{p}`' for p in enabled_platforms) or '`none`'}",
        f"- **Analyzed At**: {utc_now_iso()}",
        "",
        "## 1. Product Purpose & Domain Summary",
        product_desc,
        "",
        "## 2. Architecture & Attack/Test Surface",
        f"- **User Web Surface**: {len(pages)} discovered page(s), {total_forms} HTML `<form>`(s), {total_spa_inputs} standalone SPA input(s), {total_buttons} interactive control(s).",
        f"- **Dashboard & Complex Widgets**: {len(dash_pages)} dedicated dashboard page(s), {dash_tables} data table/grid(s), {dash_tabs} SPA tab(s), {dash_toggles} switch/toggle(s).",
        f"- **API Surface**: {len(disc.get('apiEndpoints', []))} captured XHR/fetch endpoint(s)"
        + (f", OpenAPI specs: {', '.join(repo.get('openapiFiles', []))}" if repo.get("openapiFiles") else "")
        + ".",
    ]

    if apk and apk.get("packageName"):
        lines.append(
            f"- **Android Mobile APK**: `{apk['packageName']}` (v{apk.get('versionName') or '?'}, minSdk {apk.get('minSdk') or '?'}, targetSdk {apk.get('targetSdk') or '?'}, {len(apk.get('permissions', []))} permission(s))."
        )
    if repo and repo.get("exists"):
        lines.extend(
            [
                f"- **Codebase Architecture**: Stacks `{', '.join(repo.get('stacks', [])) or 'unknown'}` | Test frameworks `{', '.join(repo.get('testFrameworks', [])) or 'none'}`.",
                f"- **Source Structure**: {len(repo.get('routeFiles', []))} route/page file(s), {len(repo.get('controllerFiles', []))} controller/service/engine module(s), {len(repo.get('modelFiles', []))} data model file(s), {len(repo.get('testFiles', []))} test file(s).",
            ]
        )
        if repo.get("authSignals"):
            lines.append(f"- **Detected Auth / RBAC Signals**: {', '.join(f'`{a}`' for a in repo['authSignals'][:8])}")

    intel = disc.get("domainIntelligence") or {}
    if intel.get("crossSurfaceEntityGuidance"):
        lines.extend(
            [
                "",
                "## 2b. Domain Entity Visibility Preconditions & Business Invariants (Zero-Token Static Analysis)",
                "| Entity | Child Relations | Customer-View Visibility Rule & QA Test Strategy |",
                "|---|---|---|",
            ]
        )
        for g in intel["crossSurfaceEntityGuidance"][:14]:
            rels = ", ".join(g.get("hasMany", [])) or "—"
            lines.append(f"| **`{g['entity']}`** | `{rels}` | {g['qaStrategy']} |")
    if intel.get("propagationAndCacheSignals"):
        lines.extend(
            [
                "",
                "### Cache, Observer, Queue & Service-Worker Boundaries",
                *[f"- `{s}`" for s in intel["propagationAndCacheSignals"][:10]],
            ]
        )

    lines.extend(["", "## 3. Risk Hotspots & Coverage Gaps"])
    risks_added = False
    if disc.get("captchasDetected"):
        risks_added = True
        lines.append(f"- **CAPTCHA / Anti-Bot Gates**: {len(disc['captchasDetected'])} page(s) gated (never bypassed; passive check or HITL required).")
    if disc.get("consoleErrors"):
        risks_added = True
        lines.append(f"- **Baseline Runtime Console Errors**: {len(disc['consoleErrors'])} JS console error(s) already observed during discovery.")
    if repo.get("untestedModules"):
        risks_added = True
        lines.append(
            f"- **Untested Codebase Modules ({len(repo['untestedModules'])})**: "
            + ", ".join(f"`{m}`" for m in repo["untestedModules"][:10])
        )
    if total_forms > 0 and env_name != "local":
        risks_added = True
        lines.append(f"- **Non-Local Form Mutations**: {total_forms} form(s) on `{env_name}` default to safe validation without write submission unless explicitly approved.")
    if not risks_added:
        lines.append("- No critical pre-execution blockers detected during passive discovery.")

    lines.extend(["", "## 4. Approvals Needed & Open Questions (Resolve Before Running)"])
    if not approvals_needed and not open_questions:
        lines.append("- None — scope is unambiguous and safe for read-only/local execution. Ready for user plan approval.")
    else:
        for ap in approvals_needed:
            opts = " / ".join(f"`{o}`" for o in ap.get("options", []))
            lines.append(f"- **[Approval `{ap['id']}`]** {ap['question']}\n  - *Why*: {ap['reason']}\n  - *Choices*: {opts}")
        for oq in open_questions:
            opts = " / ".join(f"`{o}`" for o in oq.get("options", []))
            lines.append(f"- **[Question `{oq['id']}`]** {oq['question']}\n  - *Why*: {oq['reason']}\n  - *Choices*: {opts}")

    return "\n".join(lines) + "\n"


def _synthesize_cross_surface_scenarios(
    *,
    cfg: dict[str, Any],
    disc: dict[str, Any],
    project_dir: Path,
    allow_writes: bool,
) -> dict[str, Any]:
    """Synthesize complex Dashboard control-plane & Dashboard -> User View (Web / Mobile) sync scenarios."""
    dashboard_url = str(cfg.get("dashboardUrl") or "").strip()
    base_url = str(cfg.get("baseUrl") or "").strip()
    has_mobile = bool(cfg.get("apkPath") or (disc.get("apk") or {}).get("packageName"))
    dash_pages = disc.get("dashboardPages", [])
    intel = disc.get("domainIntelligence") or {}
    composite_entity_tokens: set[str] = set()
    for g in intel.get("crossSurfaceEntityGuidance", []):
        if g.get("suitability") == "composite_requires_children":
            ent_low = str(g.get("entity", "")).lower()
            if ent_low:
                composite_entity_tokens.add(ent_low)
                if ent_low.endswith("y"):
                    composite_entity_tokens.add(ent_low[:-1] + "ies")
                else:
                    composite_entity_tokens.add(ent_low + "s")
    cross_scenarios: list[dict[str, Any]] = []
    idx = 0

    for dpg in dash_pages:
        d_url = dpg.get("url", dashboard_url)
        d_path = dpg.get("path", "/dashboard")
        snap_rel = dpg.get("snapshot", "")
        dsnap: dict[str, Any] = {}
        if snap_rel and (project_dir / snap_rel).exists():
            dsnap = json.loads((project_dir / snap_rel).read_text(encoding="utf-8"))

        # 1. Complex Dashboard Control-Plane health: route load, zero stuck skeletons, and SPA tab switching
        dash_steps: list[dict[str, Any]] = [
            {"action": "goto", "url": d_url, "waitForNetworkIdle": True},
            {"action": "assert_no_skeleton"},
        ]
        for tab in (dsnap.get("tabs") or [])[:5]:
            if tab.get("text"):
                dash_steps.append({"action": "click_tab", "value": tab["text"]})
                dash_steps.append({"action": "assert_no_skeleton"})

        idx += 1
        cross_scenarios.append(
            {
                "id": f"XSURF-DASH-{idx:03d}",
                "phase": "Dashboard Control Plane",
                "title": f"Dashboard '{d_path}' loads data tables/charts, resolves skeletons & switches SPA tabs",
                "severity": "HIGH",
                "expected": "Dashboard view and all SPA tab panels render cleanly with zero 5xx or stuck skeletons.",
                "dashboardSteps": dash_steps,
            }
        )

        # 2. Cross-Surface Dashboard Mutation -> User Web & Mobile App Propagation (when writes/sync approved)
        # Skip blind single-record create->customer-assert on composite entities requiring child items (e.g. empty Category without Products)!
        path_is_composite = any(tok in d_path.lower() for tok in composite_entity_tokens)
        if allow_writes and (base_url or has_mobile) and not path_is_composite:
            for form in (dsnap.get("forms") or [])[:3]:
                fields = form.get("fields", [])
                sub_txt = (form.get("submitText") or "").strip()
                field_types = {str(f.get("type", "")).lower() for f in fields}
                if not fields or not sub_txt or "password" in field_types:
                    continue
                if any(w in sub_txt.lower() for w in ("delete", "remove", "logout", "sign out", "cancel account")):
                    continue

                mut_steps: list[dict[str, Any]] = [{"action": "goto", "url": d_url, "waitForNetworkIdle": True}]
                tracked_token_used = False
                for fld in fields[:6]:
                    if fld.get("tag") in ("input", "textarea") and fld.get("type") not in ("checkbox", "radio", "file", "submit", "button"):
                        ftype = (fld.get("type") or "text").lower()
                        if ftype in ("text", "") and not tracked_token_used:
                            val = "Item {{RUN_TOKEN}}"
                            tracked_token_used = True
                        else:
                            val = _sample_value_for_field(fld, negative=False)
                        mut_steps.append({"action": "fill", "target": _locator_for_field(fld), "value": val})
                if len(mut_steps) <= 1:
                    continue
                mut_steps.append({"action": "click", "target": {"by": "role", "role": "button", "value": sub_txt}})
                mut_steps.append({"action": "wait", "ms": 400})

                idx += 1
                verify_web = (
                    [
                        {"action": "goto", "url": base_url, "waitForNetworkIdle": True},
                        *([{"action": "assert_text", "contains": "Item {{RUN_TOKEN}}"}] if tracked_token_used else []),
                    ]
                    if base_url
                    else []
                )
                verify_mob = (
                    [
                        {"action": "pull_to_refresh"},
                        *(
                            [{"action": "assert_text_present", "contains": "Item {{RUN_TOKEN}}"}]
                            if tracked_token_used
                            else [{"action": "wait", "ms": 500}]
                        ),
                    ]
                    if has_mobile
                    else []
                )
                cross_scenarios.append(
                    {
                        "id": f"XSURF-SYNC-{idx:03d}",
                        "phase": "Cross-Surface Propagation",
                        "title": f"Mutate via Dashboard '{sub_txt}' on '{d_path}' & verify live User View propagation",
                        "severity": "CRITICAL",
                        "expected": "Change saved in Dashboard appears accurately in User Web and/or Mobile App view.",
                        "dashboardSteps": mut_steps,
                        "verifyUserWeb": verify_web,
                        "verifyUserMobile": verify_mob,
                        "cleanupDashboardSteps": [],
                    }
                )

            # Toggle switches on Dashboard -> verify User View health & auto-rollback toggle!
            for sw in (dsnap.get("switches") or [])[:2]:
                if not (sw.get("testid") or sw.get("id") or sw.get("label")):
                    continue
                sw_target = (
                    {"by": "testid", "value": sw["testid"]}
                    if sw.get("testid")
                    else ({"by": "css", "value": f"#{sw['id']}"} if sw.get("id") else {"by": "label", "value": sw["label"]})
                )
                orig_checked = bool(sw.get("checked", False))
                idx += 1
                cross_scenarios.append(
                    {
                        "id": f"XSURF-TOGGLE-{idx:03d}",
                        "phase": "Cross-Surface Propagation",
                        "title": f"Toggle Dashboard switch '{sw.get('label') or sw.get('id')}' on '{d_path}', check User View & rollback",
                        "severity": "HIGH",
                        "expected": "Toggling dashboard setting updates cleanly without breaking User View and rolls back.",
                        "dashboardSteps": [
                            {"action": "goto", "url": d_url, "waitForNetworkIdle": True},
                            {"action": "toggle_switch", "target": sw_target, "checked": not orig_checked},
                        ],
                        "verifyUserWeb": [{"action": "goto", "url": base_url, "expectStatus": 200}] if base_url else [],
                        "verifyUserMobile": [{"action": "pull_to_refresh"}] if has_mobile else [],
                        "cleanupDashboardSteps": [
                            {"action": "goto", "url": d_url},
                            {"action": "toggle_switch", "target": sw_target, "checked": orig_checked},
                        ],
                    }
                )

    return {
        "version": 3,
        "generatedAt": utc_now_iso(),
        "autoSynthesized": True,
        "scenarios": cross_scenarios,
    }


def _build_qa_roadmap_md(
    *,
    cfg: dict[str, Any],
    disc: dict[str, Any],
    phases: list[dict[str, Any]],
    open_questions: list[dict[str, Any]],
    approvals_needed: list[dict[str, Any]],
) -> str:
    """Build plans/qa-roadmap.md presenting a complete multi-phase professional QA roadmap."""
    project_name = cfg.get("project", "qa-project")
    repo = disc.get("repository") or {}

    lines = [
        f"# Project QA Roadmap — {project_name}",
        "",
        "- **Approval Status**: `PENDING_APPROVAL` (Revision 1)",
        f"- **Generated At**: {utc_now_iso()}",
        f"- **Environment**: `{cfg.get('environment', 'staging')}` | **Target URL**: `{cfg.get('baseUrl') or 'N/A'}`",
        "",
        "## Phased QA Execution Roadmap",
        "",
        "| Phase | Priority | Focus Area | Scope & Deliverables | Est. Checks |",
        "|---|---|---|---|---:|",
    ]
    for ph in phases:
        lines.append(
            f"| **{ph['phase']}** | `{ph['priority']}` | {ph['title']} | {ph['scope']} | {ph['estimatedChecks']} |"
        )

    lines.extend(
        [
            "",
            "## Phase Details & Strategy",
        ]
    )
    for ph in phases:
        lines.extend(
            [
                f"### {ph['phase']} ({ph['priority']}) — {ph['title']}",
                f"- **Objective**: {ph['objective']}",
                f"- **Scope**: {ph['scope']}",
                f"- **Command**: `{ph['command']}`",
                "",
            ]
        )

    if repo.get("untestedModules"):
        lines.extend(
            [
                "## Codebase Unit & Integration Test Gap Backlog",
                "The following modules lacked obvious matching test files during repository analysis and are prioritized for new unit/integration coverage:",
                *[f"- `{m}`" for m in repo["untestedModules"][:15]],
                "",
            ]
        )

    if approvals_needed or open_questions:
        lines.extend(
            [
                "## Pending Decisions & Approvals",
                *[f"- **{ap['id']}**: {ap['question']}" for ap in approvals_needed],
                *[f"- **{oq['id']}**: {oq['question']}" for oq in open_questions],
                "",
            ]
        )

    lines.extend(
        [
            "## Plan Governance (Accept / Edit / Decline)",
            "- **Accept Plan**: `qa-agent plan-status --project <project-dir> --approve --notes \"Approved\"`",
            "- **Edit Plan / Scope**: `qa-agent plan-status --project <project-dir> --record-edit \"<changes>\" [--exclude-pattern ...] [--domains ...]`",
            "- **Decline Plan**: `qa-agent plan-status --project <project-dir> --decline --notes \"<reason>\"`",
        ]
    )
    return "\n".join(lines) + "\n"


def synthesize_blackbox_plan(project_dir: Path, *, overwrite: bool = True) -> dict[str, Any]:
    """Generate project-understanding.md, qa-roadmap.md, test-plan.md, scenarios.json, api-scenarios.json, and plan-approval.json."""
    cfg = load_config(project_dir)
    disc_index_path = project_dir / "discovery" / "discovery-index.json"
    env_name = str(cfg.get("environment", "staging")).strip().lower()
    safety_cfg = cfg.get("safety", {})
    allow_writes = bool(safety_cfg.get("productionWrites", False)) or bool(safety_cfg.get("allowWrites", False)) or env_name == "local"

    disc: dict[str, Any] = {}
    pages: list[dict[str, Any]] = []
    if disc_index_path.exists():
        disc = json.loads(disc_index_path.read_text(encoding="utf-8"))
        pages = disc.get("pages", [])

    open_questions: list[dict[str, Any]] = disc.get("openQuestions", [])
    approvals_needed: list[dict[str, Any]] = disc.get("approvalsNeeded", [])

    scenarios: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    plan_sections: list[str] = []
    sc_idx = 0

    # Universal deduplication registries:
    #  - Test each dynamic route template (`/product/:slug`, `/category/:param`) deeply ONCE instead of N times
    #  - Test each global/shared form (navbar search, footer newsletter), SPA input bar, and global button ONCE across the whole site!
    seen_urls_in_plan: set[str] = set()
    planner_siblings: dict[str, int] = {}
    seen_route_templates: dict[str, int] = {}
    seen_form_signatures: set[str] = set()
    seen_spa_signatures: set[str] = set()
    seen_button_signatures: set[str] = set()

    for pg in pages:
        url = pg.get("url", "")
        url_path_key = urlparse(url).path.rstrip("/") or "/"
        if not url or url_path_key in seen_urls_in_plan:
            continue
        seen_urls_in_plan.add(url_path_key)

        path_label = pg.get("path", "/")
        snap_rel = pg.get("snapshot", "")
        snap: dict[str, Any] = {}
        if snap_rel and (project_dir / snap_rel).exists():
            snap = json.loads((project_dir / snap_rel).read_text(encoding="utf-8"))
            snapshots.append(snap)

        tmpl_key = route_template_key(url, sibling_parent_counts=planner_siblings)
        is_dynamic_template = any(tok in tmpl_key for tok in (":slug", ":param", ":id"))
        prev_tmpl_hits = seen_route_templates.get(tmpl_key, 0)
        seen_route_templates[tmpl_key] = prev_tmpl_hits + 1
        if is_dynamic_template and prev_tmpl_hits >= 1:
            # Representative route for this template is already in the plan; skip redundant sibling clone scenarios!
            continue

        # 1. Core route smoke + visual baseline + dynamic link discovery scenario
        sc_idx += 1
        smoke_id = f"AUTO-ROUTE-{sc_idx:03d}"
        steps: list[dict[str, Any]] = [
            {"action": "goto", "url": url, "expectStatus": pg.get("status") if 200 <= int(pg.get("status", 200)) < 400 else 200},
            {"action": "visual_baseline", "name": f"route-{sc_idx:03d}"},
        ]
        if snap.get("captchas"):
            steps.append({"action": "captcha_verify_presence"})
        scenarios.append(
            {
                "id": smoke_id,
                "phase": "Phase 1 — Smoke & Health",
                "module": path_label,
                "title": f"Load route '{path_label}', verify runtime health & capture baseline",
                "severity": "HIGH",
                "expected": "Page loads cleanly with HTTP < 400, zero uncaught JS errors, and stable visual baseline.",
                "steps": steps,
            }
        )

        # 2. Auto-synthesize form validation & interactive scenarios from snapshot fields (deduplicated across pages!)
        page_forms_added = 0
        for form in snap.get("forms", []):
            fields = form.get("fields", [])
            submit_txt = (form.get("submitText") or "").strip()
            is_destructive = any(w in submit_txt.lower() for w in DESTRUCTIVE_SUBMIT_WORDS)
            has_captcha = bool(snap.get("captchas"))
            if not fields:
                continue

            form_sig = (
                f"{submit_txt.lower()}|{(form.get('action') or '').lower()}|"
                + "|".join(
                    f"{fld.get('tag','')}:{fld.get('type','')}:{(fld.get('testid') or fld.get('name') or fld.get('id') or fld.get('label') or fld.get('placeholder') or '').lower()}"
                    for fld in fields[:8]
                )
            )
            if form_sig in seen_form_signatures:
                continue
            seen_form_signatures.add(form_sig)
            page_forms_added += 1

            if any(f.get("required") for f in fields) and submit_txt and not is_destructive and not has_captcha:
                sc_idx += 1
                scenarios.append(
                    {
                        "id": f"AUTO-FORM-NEG-{sc_idx:03d}",
                        "phase": "Phase 2 — Core Journeys & Forms",
                        "module": path_label,
                        "title": f"Form negative test (empty required submit) on '{path_label}'",
                        "severity": "HIGH",
                        "expected": "Submitting empty required fields triggers validation without HTTP 500 or JS crash.",
                        "steps": [
                            {"action": "goto", "url": url},
                            {"action": "click", "target": {"by": "role", "role": "button", "value": submit_txt}},
                            {"action": "wait", "ms": 300},
                        ],
                    }
                )

            fill_steps: list[dict[str, Any]] = [{"action": "goto", "url": url}]
            for fld in fields[:8]:
                if fld.get("tag") in ("input", "textarea") and fld.get("type") not in ("checkbox", "radio", "file", "submit", "button"):
                    if not (fld.get("testid") or fld.get("label") or fld.get("placeholder") or fld.get("name") or fld.get("id")):
                        continue
                    fill_steps.append(
                        {
                            "action": "fill",
                            "target": _locator_for_field(fld),
                            "value": _sample_value_for_field(fld, negative=False),
                        }
                    )
            if len(fill_steps) > 1:
                if allow_writes and submit_txt and not is_destructive and not has_captcha:
                    fill_steps.append({"action": "click", "target": {"by": "role", "role": "button", "value": submit_txt}})
                    fill_steps.append({"action": "wait", "ms": 400})
                sc_idx += 1
                scenarios.append(
                    {
                        "id": f"AUTO-FORM-FLOW-{sc_idx:03d}",
                        "phase": "Phase 2 — Core Journeys & Forms",
                        "module": path_label,
                        "title": f"Form interactive synthetic input flow on '{path_label}'",
                        "severity": "HIGH",
                        "expected": "All form controls accept synthetic input cleanly without layout break or 5xx error.",
                        "steps": fill_steps,
                    }
                )

        # 2b. Standalone / formless SPA inputs (deduplicated across global header/filter bars!)
        spa_inputs = [
            f for f in snap.get("standaloneInputs", [])
            if f.get("tag") in ("input", "textarea") and f.get("type") not in ("checkbox", "radio", "file", "submit", "button")
            and (f.get("testid") or f.get("label") or f.get("placeholder") or f.get("name") or f.get("id"))
        ]
        spa_sig = "|".join(
            (f.get("testid") or f.get("name") or f.get("id") or f.get("label") or f.get("placeholder") or "").lower()
            for f in spa_inputs[:6]
        )
        if spa_inputs and spa_sig not in seen_spa_signatures:
            seen_spa_signatures.add(spa_sig)
            spa_steps: list[dict[str, Any]] = [{"action": "goto", "url": url}]
            for fld in spa_inputs[:6]:
                spa_steps.append(
                    {
                        "action": "fill",
                        "target": _locator_for_field(fld),
                        "value": _sample_value_for_field(fld, negative=False),
                    }
                )
            sc_idx += 1
            scenarios.append(
                {
                    "id": f"AUTO-SPA-INPUT-{sc_idx:03d}",
                    "phase": "Phase 2 — Core Journeys & Forms",
                    "module": path_label,
                    "title": f"Interactive SPA input controls on '{path_label}'",
                    "severity": "HIGH",
                    "expected": "Formless SPA controls accept synthetic input without JS runtime errors.",
                    "steps": spa_steps,
                }
            )

        # 3. Minimal starter interactive click skeleton (test global header controls ONCE on landing page + at most 1 primary page CTA;
        #    NEVER spam filter-sidebar checkboxes across catalog pages — AI Architect curates real business journeys from `ai-architect-brief.md`!)
        raw_safe_btns = [
            b for b in snap.get("buttons", [])
            if b.get("text") and not any(w in b["text"].lower() for w in DESTRUCTIVE_SUBMIT_WORDS)
        ]
        if len(seen_urls_in_plan) == 1:
            max_btns_here = 2
        else:
            raw_safe_btns = [b for b in raw_safe_btns if not b.get("inGlobalChrome")]
            max_btns_here = 1 if not is_dynamic_template and len(raw_safe_btns) <= 12 else 0

        page_btns_added = 0
        for btn in raw_safe_btns:
            if page_btns_added >= max_btns_here:
                break
            if any((f.get("submitText") or "").lower() == btn["text"].lower() for f in snap.get("forms", [])):
                continue
            btn_sig = (btn.get("testid") or btn["text"]).strip().lower()
            if btn_sig in seen_button_signatures:
                continue
            seen_button_signatures.add(btn_sig)
            page_btns_added += 1
            sc_idx += 1
            scenarios.append(
                {
                    "id": f"AUTO-UI-CLICK-{sc_idx:03d}",
                    "phase": "Phase 2 — Core Journeys & Forms",
                    "module": path_label,
                    "title": f"Click interactive control '{btn['text']}' on '{path_label}' & test any revealed view",
                    "severity": "WARNING",
                    "expected": "Control responds cleanly with zero JS/5xx errors; any newly revealed route is queued for testing.",
                    "steps": [
                        {"action": "goto", "url": url},
                        {"action": "click", "target": {"by": "role", "role": "button", "value": btn["text"]}},
                        {"action": "wait", "ms": 350},
                    ],
                }
            )

        plan_sections.append(
            f"- **`{path_label}`**: Route smoke + baseline, {page_forms_added} unique form(s), "
            f"{page_btns_added} unique interactive control(s), multi-viewport UI/UX & WCAG AA, and visible text/spelling audit."
        )

    plans_dir = project_dir / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    scenarios_path = plans_dir / "scenarios.json"
    if overwrite or not scenarios_path.exists():
        scenarios_path.write_text(
            json.dumps(
                {
                    "version": 3,
                    "generatedAt": utc_now_iso(),
                    "autoSynthesized": True,
                    "planMode": "starter_skeleton_for_ai_curation",
                    "dynamicExpansion": True,
                    "scenarios": scenarios,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    # Synthesize API scenarios from discovered XHR GETs + OpenAPI if overwrite or empty
    api_scenarios_path = plans_dir / "api-scenarios.json"
    api_payload = _synthesize_api_scenarios(cfg, disc, project_dir)
    existing_api_count = 0
    if api_scenarios_path.exists():
        try:
            existing_api_count = len(json.loads(api_scenarios_path.read_text(encoding="utf-8")).get("scenarios", []))
        except Exception:
            existing_api_count = 0
    if (overwrite and existing_api_count == 0) or not api_scenarios_path.exists():
        api_scenarios_path.write_text(json.dumps(api_payload, indent=2), encoding="utf-8")
        api_count = len(api_payload["scenarios"])
    else:
        api_count = existing_api_count

    # Synthesize Cross-Surface Dashboard -> User View scenarios when dashboardUrl or dashboard snapshots exist
    cross_scenarios_path = plans_dir / "cross-surface-scenarios.json"
    cross_payload = _synthesize_cross_surface_scenarios(
        cfg=cfg,
        disc=disc,
        project_dir=project_dir,
        allow_writes=allow_writes,
    )
    existing_cross_count = 0
    if cross_scenarios_path.exists():
        try:
            existing_cross_count = len(json.loads(cross_scenarios_path.read_text(encoding="utf-8")).get("scenarios", []))
        except Exception:
            existing_cross_count = 0
    if (overwrite and existing_cross_count == 0) or not cross_scenarios_path.exists():
        cross_scenarios_path.write_text(json.dumps(cross_payload, indent=2), encoding="utf-8")
        cross_count = len(cross_payload["scenarios"])
    else:
        cross_count = existing_cross_count

    # Build structured multi-phase QA roadmap metadata
    platforms = cfg.get("platforms", {})
    repo = disc.get("repository") or {}
    apk = disc.get("apk") or {}
    phases: list[dict[str, Any]] = []

    smoke_count = sum(1 for s in scenarios if s["id"].startswith("AUTO-ROUTE-"))
    journey_count = len(scenarios) - smoke_count
    vps_count = len(platforms.get("web", {}).get("viewports", [1, 2, 3]))

    if platforms.get("web", {}).get("enabled") or pages:
        phases.append(
            {
                "phase": "Phase 1",
                "priority": "P0",
                "title": "Smoke, Route Health & Visual Baselines",
                "objective": "Verify every discovered route responds < HTTP 400 with zero uncaught JS crashes and capture baseline screenshots.",
                "scope": f"{smoke_count} discovered web route(s)",
                "estimatedChecks": max(1, smoke_count),
                "command": f"qa-agent web --project {project_dir}",
            }
        )
        phases.append(
            {
                "phase": "Phase 2",
                "priority": "P0",
                "title": "Interactive Journeys, Forms & Dynamic Route Expansion",
                "objective": "Exercise form validation, synthetic inputs, SPA controls, and dynamically test newly revealed pages mid-run.",
                "scope": f"{journey_count} form/control scenario(s) + up to {cfg.get('discovery', {}).get('maxDynamicPages', 20)} dynamic routes",
                "estimatedChecks": max(1, journey_count),
                "command": f"qa-agent web --project {project_dir}",
            }
        )

    if platforms.get("dashboard", {}).get("enabled") or cfg.get("dashboardUrl") or cross_count > 0:
        targets_desc = []
        if cfg.get("baseUrl"):
            targets_desc.append("User Web")
        if cfg.get("apkPath") or apk.get("packageName"):
            targets_desc.append("Android Mobile App")
        sync_label = f" -> {' & '.join(targets_desc)}" if targets_desc else " Control Plane"
        phases.append(
            {
                "phase": f"Phase {len(phases) + 1}",
                "priority": "P0",
                "title": f"Complex Dashboard & Cross-Surface Propagation ({sync_label.lstrip(' ')})",
                "objective": "Verify complex dashboard tables/tabs/skeletons, execute dashboard mutations in isolated admin context, confirm live state propagation in User Web/Mobile views, and rollback.",
                "scope": f"{cross_count} dashboard/cross-surface scenario(s) across `{cfg.get('dashboardUrl') or 'dashboard'}`{sync_label}",
                "estimatedChecks": max(1, cross_count),
                "command": f"qa-agent sync --project {project_dir}",
            }
        )

    if platforms.get("android", {}).get("enabled") or apk.get("packageName"):
        max_scr = int(platforms.get("android", {}).get("maxScreens", 12))
        phases.append(
            {
                "phase": f"Phase {len(phases) + 1}",
                "priority": "P0",
                "title": "Android APK Emulator Exploration, UI/UX & Crash Audit",
                "objective": "Auto-boot emulator, install APK, explore screens via live uiautomator dumps, and check TalkBack/48dp/spelling/logcat crashes.",
                "scope": f"`{apk.get('packageName') or cfg.get('apkPath')}` (up to {max_scr} unique screens)",
                "estimatedChecks": max_scr * 2,
                "command": f"qa-agent apk --apk \"{cfg.get('apkPath')}\" --project {project_dir}",
            }
        )

    if platforms.get("api", {}).get("enabled") or api_count > 0:
        phases.append(
            {
                "phase": f"Phase {len(phases) + 1}",
                "priority": "P0",
                "title": "API Contracts, AuthN/AuthZ Boundaries & OWASP Headers",
                "objective": "Validate API status/schema/latency, enforce RBAC/IDOR boundaries, and check passive OWASP headers, cookies, CORS & stack leaks.",
                "scope": f"{api_count} API scenario(s) + passive OWASP header/cookie checks",
                "estimatedChecks": max(1, api_count * 2),
                "command": f"qa-agent api --project {project_dir}",
            }
        )

    if platforms.get("a11y", {}).get("enabled") or platforms.get("web", {}).get("enabled") or pages:
        phases.append(
            {
                "phase": f"Phase {len(phases) + 1}",
                "priority": "P1",
                "title": "Multi-Viewport Expert UI/UX, WCAG 2.2 AA & Copy/Spelling",
                "objective": "Audit Desktop/Tablet/Mobile layout collisions, clipping, overflow, contrast, labels, typos, i18n leaks + multimodal vision review.",
                "scope": f"{max(1, len(pages))} route(s) × {vps_count} viewport(s) + visible copy audit",
                "estimatedChecks": max(1, len(pages)) * vps_count + max(1, len(pages)),
                "command": f"qa-agent uiux --project {project_dir}",
            }
        )

    if platforms.get("codebase", {}).get("enabled") or repo.get("exists"):
        test_files_count = len(repo.get("testFiles", []))
        untested_count = len(repo.get("untestedModules", []))
        phases.append(
            {
                "phase": f"Phase {len(phases) + 1}",
                "priority": "P1",
                "title": "Codebase Automated Tests & Coverage Gap Remediation",
                "objective": "Run existing repository unit/integration suite and track untested source modules for regression coverage.",
                "scope": f"Frameworks: {', '.join(repo.get('testFrameworks', [])) or 'auto'} ({test_files_count} test file(s), {untested_count} untested module gap(s))",
                "estimatedChecks": max(1, test_files_count),
                "command": f"qa-agent code --repo \"{cfg.get('repoPath') or '.'}\" --project {project_dir}",
            }
        )

    phases.append(
        {
            "phase": f"Phase {len(phases) + 1}",
            "priority": "P0",
            "title": "Two-Subagent Defect Verification, Severity Audit & Release Gate",
            "objective": "Independently disprove false positives (`qa-defect-verifier`), calibrate severities/verdict (`qa-rating-auditor`), and build HTML/PDF reports.",
            "scope": "All non-PASS findings across executed domains",
            "estimatedChecks": 2,
            "command": f"qa-agent apply-audits --run-dir {project_dir}/runs/<run-id>",
        }
    )

    understanding_md = _build_project_understanding_md(
        cfg=cfg,
        disc=disc,
        pages=pages,
        snapshots=snapshots,
        open_questions=open_questions,
        approvals_needed=approvals_needed,
    )
    understanding_path = plans_dir / "project-understanding.md"
    understanding_path.write_text(understanding_md, encoding="utf-8")

    roadmap_md = _build_qa_roadmap_md(
        cfg=cfg,
        disc=disc,
        phases=phases,
        open_questions=open_questions,
        approvals_needed=approvals_needed,
    )
    roadmap_path = plans_dir / "qa-roadmap.md"
    roadmap_path.write_text(roadmap_md, encoding="utf-8")

    md_lines = [
        f"# QA Test Plan — {cfg.get('project')}",
        "",
        "- **Approval Status**: `PENDING_APPROVAL` (Revision 1)",
        f"- **Generated At**: {utc_now_iso()}",
        f"- **Target URL**: `{cfg.get('baseUrl') or 'N/A'}` | **Dashboard URL**: `{cfg.get('dashboardUrl') or 'N/A'}`",
        f"- **Environment**: `{cfg.get('environment')}` | **Form Writes Enabled**: `{allow_writes}` | **Dynamic Expansion**: `Enabled`",
        f"- **Planned Scenarios**: {len(scenarios)} Web E2E + {cross_count} Dashboard/Cross-Surface + {api_count} API/Security across {len(phases)} Roadmap Phases",
        "",
        "## Linked Strategy Documents",
        "- Project Understanding & Risk Profile: `plans/project-understanding.md`",
        "- Multi-Phase QA Roadmap: `plans/qa-roadmap.md`",
        "- Approval & Edit History: `plans/plan-approval.json`",
        "",
        "## Execution Governance (User Sign-Off Required)",
        "Execution via `qa-agent run` is **locked** until this plan is reviewed and approved by the user:",
        "1. Resolve any items under **Approvals Needed & Open Questions** below.",
        "2. Accept (`qa-agent plan-status --project <dir> --approve`), Edit (`--record-edit`), or Decline (`--decline`).",
        "",
    ]

    if approvals_needed or open_questions:
        md_lines.append("## Approvals Needed & Open Questions")
        for ap in approvals_needed:
            md_lines.append(f"- **[Approval `{ap['id']}`]** {ap['question']}")
        for oq in open_questions:
            md_lines.append(f"- **[Question `{oq['id']}`]** {oq['question']}")
        md_lines.append("")

    md_lines.extend(
        [
            "## Discovered Scope",
            *(
                plan_sections
                or (
                    [f"- **Codebase (`{repo.get('path')}`)**: {len(repo.get('testFiles', []))} test file(s), {len(repo.get('untestedModules', []))} untested module(s)."]
                    if repo.get("exists")
                    else [f"- **Android APK (`{apk.get('packageName')}`)**: Dynamic emulator exploration up to {platforms.get('android', {}).get('maxScreens', 12)} screens."]
                    if apk.get("packageName")
                    else ["- No web pages, APK, or repository discovered yet; run `qa-agent discover` first."]
                )
            ),
        ]
    )
    plan_md_path = plans_dir / "test-plan.md"
    plan_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    approval_state = init_or_refresh_plan_approval(
        project_dir,
        open_questions=open_questions,
        approvals_needed=approvals_needed,
    )

    return {
        "status": "ok",
        "planStatus": approval_state["status"],
        "revision": approval_state["revision"],
        "scenariosCount": len(scenarios),
        "apiScenariosCount": api_count,
        "crossSurfaceScenariosCount": cross_count,
        "phasesCount": len(phases),
        "openQuestions": open_questions,
        "approvalsNeeded": approvals_needed,
        "projectUnderstandingPath": str(understanding_path),
        "roadmapPath": str(roadmap_path),
        "scenariosPath": str(scenarios_path),
        "apiScenariosPath": str(api_scenarios_path),
        "crossSurfaceScenariosPath": str(cross_scenarios_path),
        "testPlanPath": str(plan_md_path),
        "planApprovalPath": str(plans_dir / "plan-approval.json"),
    }
