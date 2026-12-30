"""AI-First Semantic Context Compressor (`ai-architect-brief.md`) & Zero-Token Pre-Flight Plan Validator.

Balances maximum AI QA intelligence with minimum token consumption:
  1. `build_ai_architect_brief(project_dir)`: Compresses all discovery snapshots, live Customer vs. Admin
     identity cues, real catalog/domain terms, deduplicated route templates (separating Global Chrome from
     Page-Specific Controls with ready-to-use locators), and codebase visibility preconditions into ONE
     ~1.5k-token Markdown brief (`discovery/ai-architect-brief.md`) so the AI designs smart, human-grade
     E2E journeys in 1 read instead of 50+ file reads!
  2. `validate_ai_test_plan(project_dir)`: Deterministically validates AI-authored `scenarios.json`,
     `cross-surface-scenarios.json`, and `api-scenarios.json` in <50ms (0 tokens) to catch Admin-vs-Customer
     role/selector mixups, composite entity precondition traps, repetitive action loops, and action typos
     before launching browsers.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from qa_agent.core.auth import get_auth_status
from qa_agent.core.models import utc_now_iso
from qa_agent.core.project import load_config
from qa_agent.core.surfaces import is_dashboard_url, route_template_key

VALID_WEB_ACTIONS: frozenset[str] = frozenset(
    {
        "goto", "reload", "fill", "click", "click_tab", "click_row_action", "submit_form",
        "select", "select_custom", "toggle_switch", "press", "wait", "wait_for_toast",
        "assert_no_skeleton", "assert_visible", "assert_hidden", "assert_text", "assert_not_text",
        "assert_table_row", "assert_url", "extract_text", "set_var",
        "save_auth_state", "visual_baseline", "captcha_verify_presence", "captcha_hitl_gate",
    }
)

VALID_MOBILE_ACTIONS: frozenset[str] = frozenset(
    {
        "pull_to_refresh", "relaunch_app", "scroll_down", "tap_text", "tap_id",
        "fill_input", "wait", "assert_text_present", "assert_text_absent",
    }
)


def _compact_locator_hint(item: dict[str, Any], *, is_button: bool = False) -> str:
    if item.get("testid"):
        return f'testid="{item["testid"]}"'
    if is_button:
        txt = str(item.get("text") or "").strip()
        return f'role=button:"{txt[:45]}"' if txt else "button"
    if item.get("label"):
        return f'label="{str(item["label"])[:45]}"'
    if item.get("placeholder"):
        return f'placeholder="{str(item["placeholder"])[:45]}"'
    if item.get("name"):
        return f'css="[name=\'{item["name"]}\']"'
    if item.get("id"):
        return f'css="#{item["id"]}"'
    return item.get("tag", "input")


def _load_snapshots(project_dir: Path, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for pg in pages:
        rel = pg.get("snapshot", "")
        if rel and (project_dir / rel).exists():
            try:
                out.append(json.loads((project_dir / rel).read_text(encoding="utf-8")))
            except Exception:
                pass
    return out


def build_ai_architect_brief(project_dir: Path) -> dict[str, Any]:
    """Synthesize `discovery/ai-architect-brief.json` and ultra-compact `discovery/ai-architect-brief.md` (~1.5k tokens)."""
    cfg = load_config(project_dir)
    disc_dir = project_dir / "discovery"
    disc_dir.mkdir(parents=True, exist_ok=True)
    disc_path = disc_dir / "discovery-index.json"
    disc: dict[str, Any] = json.loads(disc_path.read_text(encoding="utf-8")) if disc_path.exists() else {}

    base_url = str(cfg.get("baseUrl") or "").strip()
    dash_url = str(cfg.get("dashboardUrl") or "").strip()
    auth_status = get_auth_status(project_dir)

    user_pages = disc.get("pages", [])
    dash_pages = disc.get("dashboardPages", [])
    user_snaps = _load_snapshots(project_dir, user_pages)
    dash_snaps = _load_snapshots(project_dir, dash_pages)

    state_gated: list[dict[str, str]] = []
    for sn in user_snaps[:3]:
        for rg in sn.get("stateGatedRedirects", []) or []:
            if rg not in state_gated:
                state_gated.append(rg)
    user_cues: list[str] = []
    for sn in user_snaps[:5]:
        for cue in sn.get("identityCues", []) or []:
            c_str = str(cue).strip()
            if c_str and c_str not in user_cues:
                user_cues.append(c_str)
    dash_cues: list[str] = []
    for sn in dash_snaps[:5]:
        for cue in sn.get("identityCues", []) or []:
            c_str = str(cue).strip()
            if c_str and c_str not in dash_cues:
                dash_cues.append(c_str)

    # 2. Identify Global Layout Chrome (controls/forms repeated across >= 3 user snapshots or marked inGlobalChrome)
    btn_freq: Counter[str] = Counter()
    form_freq: Counter[str] = Counter()
    global_buttons: list[str] = []
    global_forms: list[str] = []

    for sn in user_snaps:
        seen_b: set[str] = set()
        for b in sn.get("buttons", []):
            key = (b.get("testid") or b.get("text") or "").strip()
            if key and key not in seen_b:
                seen_b.add(key)
                btn_freq[key] += 1
        seen_f: set[str] = set()
        for fm in sn.get("forms", []):
            f_fields = [ _compact_locator_hint(fl) for fl in fm.get("fields", [])[:4] ]
            fkey = f"{fm.get('submitText') or fm.get('method', 'FORM')} ({', '.join(f_fields)})"
            if f_fields and fkey not in seen_f:
                seen_f.add(fkey)
                form_freq[fkey] += 1

    global_threshold = 3 if len(user_snaps) >= 4 else 2
    global_btn_keys = {k for k, cnt in btn_freq.items() if cnt >= global_threshold}
    global_form_keys = {k for k, cnt in form_freq.items() if cnt >= global_threshold}
    global_buttons = sorted(global_btn_keys)[:10]
    global_forms = sorted(global_form_keys)[:5]

    # 3. Extract real domain sample terms (actual product/section headings) so AI never uses fake 'QA Synthetic Input' for searches!
    domain_sample_terms: list[str] = []
    for sn in user_snaps[:10]:
        for h in sn.get("headings", [])[:6]:
            txt = str(h.get("text") or "").strip()
            if 3 <= len(txt) <= 55 and txt not in domain_sample_terms:
                domain_sample_terms.append(txt)
            if len(domain_sample_terms) >= 12:
                break

    # 4. Group User Pages into Unique Route Templates with ONLY Page-Specific Controls!
    sib_counts: dict[str, int] = {}
    templates_map: dict[str, dict[str, Any]] = {}
    for sn in user_snaps:
        u = str(sn.get("url") or "")
        tk = route_template_key(u, sibling_parent_counts=sib_counts)
        if tk not in templates_map:
            page_forms: list[str] = []
            for fm in sn.get("forms", []):
                f_fields = [_compact_locator_hint(fl) for fl in fm.get("fields", [])[:5]]
                fkey = f"{fm.get('submitText') or fm.get('method', 'FORM')} ({', '.join(f_fields)})"
                if f_fields and fkey not in global_form_keys and not fm.get("inGlobalChrome"):
                    page_forms.append(fkey)
            for md in sn.get("discoveredModals", []):
                m_fields = [_compact_locator_hint(fl) for fl in md.get("fields", [])[:5]]
                page_forms.append(f"Modal[click '{md.get('triggerButton')}']->({', '.join(m_fields)})")

            page_inputs = [
                _compact_locator_hint(inp)
                for inp in sn.get("standaloneInputs", [])[:6]
                if not inp.get("inGlobalChrome") and (inp.get("testid") or inp.get("label") or inp.get("placeholder") or inp.get("name"))
            ]
            page_btns = [
                _compact_locator_hint(b, is_button=True)
                for b in sn.get("buttons", [])
                if (b.get("testid") or b.get("text") or "").strip() not in global_btn_keys and not b.get("inGlobalChrome")
            ][:8]
            templates_map[tk] = {
                "template": tk,
                "sampleUrl": u,
                "samplePath": sn.get("path", "/"),
                "title": str(sn.get("title") or "")[:65],
                "instancesCrawled": 1,
                "sampleHeadings": [h.get("text", "")[:50] for h in sn.get("headings", [])[:3] if h.get("text")],
                "pageSpecificForms": page_forms[:4],
                "pageSpecificInputs": page_inputs[:5],
                "pageSpecificButtons": page_btns[:6],
            }
        else:
            templates_map[tk]["instancesCrawled"] += 1

    # 5. Summarize Dashboard Control-Plane Modules compactly
    dash_modules: list[dict[str, Any]] = []
    seen_dash_paths: set[str] = set()
    for dsn in dash_snaps:
        dp = str(dsn.get("path") or "")
        q = urlparse(str(dsn.get("url") or "")).query
        dp_key = f"{dp}?{q}" if q else dp
        if not dp_key or dp_key in seen_dash_paths:
            continue
        seen_dash_paths.add(dp_key)
        tbl_headers = []
        for t in (dsn.get("tables") or [])[:2]:
            tbl_headers.extend(t.get("headers", [])[:5])
        tabs = [tb.get("text") for tb in (dsn.get("tabs") or [])[:5] if tb.get("text")]
        toggles = [sw.get("label") or sw.get("id") for sw in (dsn.get("switches") or [])[:4] if (sw.get("label") or sw.get("id"))]
        d_forms = [
            f"{fm.get('submitText') or 'Form'}[{', '.join(_compact_locator_hint(fl) for fl in fm.get('fields', [])[:4])}]"
            for fm in (dsn.get("forms") or [])[:3]
            if fm.get("fields")
        ]
        for md in (dsn.get("discoveredModals") or [])[:2]:
            d_forms.append(
                f"Modal[click '{md.get('triggerButton')}']->[{', '.join(_compact_locator_hint(fl) for fl in md.get('fields', [])[:4])}]"
            )
        dash_modules.append(
            {
                "route": dp_key,
                "url": dsn.get("url", ""),
                "title": str(dsn.get("title") or "")[:50],
                "tableColumns": list(dict.fromkeys(tbl_headers))[:6],
                "tabs": tabs,
                "switches": toggles,
                "forms": d_forms,
            }
        )

    intel = disc.get("domainIntelligence") or {}
    crud_matrix = list(intel.get("featureCrudMatrix") or [])
    existing_crud_routes = {c.get("adminRoute") for c in crud_matrix}
    for dm in dash_modules:
        base_r = dm["route"].split("?")[0]
        segs = [s for s in base_r.strip("/").split("/") if s and s.lower() not in ("admin", "dashboard", "manage")]
        if segs and base_r not in existing_crud_routes and segs[-1] not in ("create", "edit"):
            existing_crud_routes.add(base_r)
            crud_matrix.append(
                {
                    "module": segs[0].lower(),
                    "entity": segs[0].replace("-", " ").title().replace(" ", ""),
                    "adminRoute": base_r,
                    "hasDedicatedCreateRoute": False,
                    "operations": ["Create", "Read/Table", "Edit", "Delete"],
                    "suitability": "self_contained",
                    "requiredQaFlow": f"Full CRUD on `{base_r}` (`{{{{RUN_TOKEN}}}}`) -> Edit -> Verify User View -> Delete",
                }
            )
    # Dedupe singular/plural modules and rank business-critical CRUD modules first (RBAC & transactional entities)
    priority_tokens = ("users", "roles", "products", "categories", "orders", "coupons", "returns", "pages", "shipping", "payment")
    deduped: dict[str, dict[str, Any]] = {}
    for cm in crud_matrix:
        key = str(cm.get("module", "")).lower().rstrip("s")
        if key and key not in deduped:
            deduped[key] = cm
    crud_matrix = sorted(
        deduped.values(),
        key=lambda c: next((i for i, t in enumerate(priority_tokens) if t in str(c.get("module", "")).lower()), 99),
    )
    rbac_m = dict(intel.get("rbacModel") or {})
    dash_route_blob = " ".join(dm["route"].lower() for dm in dash_modules)
    if not rbac_m.get("supportsDynamicRoleProvisioning") and "/roles" in dash_route_blob and "/users" in dash_route_blob:
        rbac_m["supportsDynamicRoleProvisioning"] = True
        rbac_m["recommendedQaProtocol"] = (
            "Create restricted Role + Temp Staff User (`{{RUN_TOKEN}}`) -> login via `verifyRoleWeb` -> assert 200 on allowed & 403 on forbidden -> delete both."
        )

    brief_payload: dict[str, Any] = {
        "schemaVersion": 2,
        "generatedAt": utc_now_iso(),
        "project": cfg.get("project"),
        "environment": cfg.get("environment"),
        "projectArchetype": intel.get("projectArchetype") or "web_application",
        "stateMachines": intel.get("stateMachines") or [],
        "rbacModel": rbac_m,
        "featureCrudMatrix": crud_matrix[:14],
        "gitChangeRadar": intel.get("gitChangeRadar") or {},
        "surfaces": {
            "user": {
                "baseUrl": base_url,
                "authActive": auth_status.get("user", {}).get("active", False),
                "detectedRole": auth_status.get("user", {}).get("detectedRole") or "guest_or_unverified",
                "roleMismatchQuarantined": auth_status.get("user", {}).get("roleMismatch", False),
                "roleWarning": auth_status.get("user", {}).get("roleWarning", ""),
                "liveDomIdentityCues": user_cues[:8],
            },
            "dashboard": {
                "dashboardUrl": dash_url,
                "authActive": auth_status.get("dashboard", {}).get("active", False),
                "detectedRole": auth_status.get("dashboard", {}).get("detectedRole") or "unverified",
                "roleMismatch": auth_status.get("dashboard", {}).get("roleMismatch", False),
                "roleWarning": auth_status.get("dashboard", {}).get("roleWarning", ""),
                "liveDomIdentityCues": dash_cues[:8],
            },
            "mobileApk": (disc.get("apk") or {}).get("packageName") or cfg.get("apkPath") or "",
        },
        "domainSampleTerms": domain_sample_terms,
        "stateGatedRedirects": state_gated[:10],
        "globalChromeTestOnce": {
            "forms": global_forms,
            "buttons": global_buttons,
        },
        "userRouteTemplates": list(templates_map.values()),
        "dashboardModules": dash_modules[:20],
        "entityPreconditions": (intel.get("crossSurfaceEntityGuidance") or [])[:12],
        "apiRoutesSample": (intel.get("routes", {}).get("apiRoutesSample") or [])[:15],
        "capturedXhrEndpoints": (disc.get("apiEndpoints") or [])[:25],
        "cacheAndAsyncSignals": (intel.get("propagationAndCacheSignals") or [])[:10],
        "baselineConsoleErrorsCount": len(disc.get("consoleErrors") or []),
    }

    (disc_dir / "ai-architect-brief.json").write_text(json.dumps(brief_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    md = _render_ai_architect_brief_md(brief_payload)
    (disc_dir / "ai-architect-brief.md").write_text(md, encoding="utf-8")
    return brief_payload


def _render_ai_architect_brief_md(b: dict[str, Any]) -> str:
    u_surf = b["surfaces"]["user"]
    d_surf = b["surfaces"]["dashboard"]
    lines = [
        f"# AI QA Architect Semantic Brief — {b.get('project')} (`{b.get('environment')}` • Archetype: `{b.get('projectArchetype', 'web_application')}`)",
        "> **Single-Read High-IQ Context**: Design **complete functional journeys, full Admin CRUD lifecycles, and live multi-role RBAC login checks** (never stop at passive table loads!).",
        "",
    ]

    gr = b.get("gitChangeRadar") or {}
    if gr.get("changedFilesCount", 0) > 0:
        lines.extend(
            [
                "## 0. Git New-Feature & Changed-Logic Radar (PRIORITY TEST TARGETS)",
                f"- **Modified/New Source Files**: `{gr['changedFilesCount']}`",
                *([f"- **Priority Affected Routes**: {', '.join(f'`{r}`' for r in gr['priorityRoutes'][:10])}"] if gr.get("priorityRoutes") else []),
                *([f"- **Changed UI Screens/Views**: {', '.join(f'`{v}`' for v in gr['changedUiViews'][:8])}"] if gr.get("changedUiViews") else []),
                *([f"- **Changed Business Logic**: {', '.join(f'`{d}`' for d in gr['changedDomainLogic'][:8])}"] if gr.get("changedDomainLogic") else []),
                "",
            ]
        )

    if b.get("stateMachines") or (b.get("rbacModel") or {}).get("supportsDynamicRoleProvisioning"):
        lines.append("## 0b. Mandatory End-to-End Business Lifecycles & Dynamic RBAC Protocol")
        for sm in b.get("stateMachines", [])[:4]:
            lines.append(f"- **{sm['name']}**: {sm['flow']}")
        rbac_m = b.get("rbacModel") or {}
        if rbac_m.get("recommendedQaProtocol"):
            lines.append(f"- **RBAC Matrix**: {rbac_m['recommendedQaProtocol']}")
            if rbac_m.get("samplePermissions"):
                lines.append(f"  - *Detected Permissions Sample*: {', '.join(f'`{p}`' for p in rbac_m['samplePermissions'][:10])}")
        lines.append("")

    lines.extend(
        [
            "## 1. Surface & Account Role Identity Map (CRITICAL — NEVER MIX ROLES!)",
        f"- **Customer / User Surface (`scenarios.json`)**: `{u_surf['baseUrl'] or 'N/A'}` | Auth Active: `{u_surf['authActive']}` | Role: **`{u_surf['detectedRole']}`**"
        + (f" | **AUTO-QUARANTINED**: {u_surf['roleWarning']}" if u_surf.get("roleMismatchQuarantined") else "")
        + (f" | Live Account Cues: `{', '.join(u_surf['liveDomIdentityCues'][:5])}`" if u_surf.get("liveDomIdentityCues") else ""),
        f"- **Admin / Dashboard Surface (`cross-surface-scenarios.json` `dashboardSteps`)**: `{d_surf['dashboardUrl'] or 'N/A'}` | Auth Active: `{d_surf['authActive']}` | Role: **`{d_surf['detectedRole']}`**"
        + (f" | **WARNING**: {d_surf['roleWarning']}" if d_surf.get("roleMismatch") else "")
        + (f" | Live Account Cues: `{', '.join(d_surf['liveDomIdentityCues'][:5])}`" if d_surf.get("liveDomIdentityCues") else ""),
        f"- **Mobile App Surface (`verifyUserMobile` / `apk`)**: `{b['surfaces']['mobileApk'] or 'N/A'}`",
        "",
        ]
    )

    if b.get("stateGatedRedirects"):
        lines.extend(
            [
                "## 1b. State-Gated Routes (Redirected During Passive Crawl — Satisfy Prerequisite State in E2E Journey First!)",
                *[f"- `{rg['requestedUrl']}` -> redirected to `{rg['redirectedTo']}`" for rg in b["stateGatedRedirects"][:8]],
                "",
            ]
        )

    if b.get("domainSampleTerms"):
        lines.extend(
            [
                "## 2. Real Domain Terms From Live UI (Use Real Terms in Search/Filter Tests — Not `'QA Synthetic Input'`!)",
                "- " + " | ".join(f"`{t}`" for t in b["domainSampleTerms"][:10]),
                "",
            ]
        )

    gc = b.get("globalChromeTestOnce", {})
    if gc.get("forms") or gc.get("buttons"):
        lines.extend(
            [
                "## 3. Global Header/Footer Chrome (Test ONCE in 1 Journey — NEVER Repeat Across Pages!)",
                f"- **Global Forms**: {', '.join(f'`{f}`' for f in gc.get('forms', [])) or 'none'}",
                f"- **Global Controls**: {', '.join(f'`{bt}`' for bt in gc.get('buttons', [])) or 'none'}",
                "",
            ]
        )

    if b.get("userRouteTemplates"):
        lines.extend(
            [
                "## 4. Unique Customer Route Templates & Page-Specific Controls",
                "| Template (Count) | Sample Path | Page-Specific Forms & Inputs | Page-Specific Actions / Headings |",
                "|---|---|---|---|",
            ]
        )
        for rt in b["userRouteTemplates"][:10]:
            fi = "; ".join([*rt["pageSpecificForms"], *rt["pageSpecificInputs"]])[:85] or "—"
            act_h = "; ".join([*rt["pageSpecificButtons"][:3], *(f"H:{h}" for h in rt["sampleHeadings"][:1])])[:85] or "—"
            lines.append(f"| `{rt['template']}` ({rt['instancesCrawled']}) | `{rt['samplePath']}` | {fi} | {act_h} |")
        lines.append("")

    if b.get("dashboardModules"):
        lines.extend(
            [
                "## 5. Admin Dashboard Modules (Use ONLY Inside `cross-surface-scenarios.json` `dashboardSteps`!)",
                "| Admin Route | Table Columns / Tabs | Forms & Toggles |",
                "|---|---|---|",
            ]
        )
        for dm in b["dashboardModules"][:8]:
            cols_tabs = "; ".join(
                filter(
                    None,
                    [
                        f"Cols:[{', '.join(dm['tableColumns'][:3])}]" if dm["tableColumns"] else "",
                        f"Tabs:[{', '.join(dm['tabs'][:3])}]" if dm["tabs"] else "",
                    ],
                )
            ) or "—"
            ft = "; ".join([*dm["forms"][:2], *(f"Switch:{s}" for s in dm["switches"][:2])])[:85] or "—"
            lines.append(f"| `{dm['route']}` | {cols_tabs} | {ft} |")
        lines.append("")

    if b.get("featureCrudMatrix"):
        lines.extend(
            [
                "## 5b. Complete Admin CRUD & Functional Capability Matrix (DO NOT STOP AT PASSIVE TABLE LOADS!)",
                "| Module (`Admin Route`) | Operations | Required Deep Functional Test Flow |",
                "|---|---|---|",
            ]
        )
        for cm in b["featureCrudMatrix"][:14]:
            lines.append(
                f"| **`{cm['entity']}`** (`{cm['adminRoute']}`) | `{', '.join(cm['operations'][:3])}` | {cm['requiredQaFlow'][:105]} |"
            )
        lines.append("")

    if b.get("entityPreconditions"):
        lines.extend(
            [
                "## 6. Domain Business Rules & Storefront/Mobile Visibility Preconditions",
                "| Entity | Suitability | Mandatory Test-Design Rule |",
                "|---|---|---|",
            ]
        )
        for ep in b["entityPreconditions"][:6]:
            lines.append(f"| **`{ep['entity']}`** | `{ep['suitability']}` | {ep['qaStrategy'][:100]} |")
        lines.append("")

    if b.get("apiRoutesSample") or b.get("capturedXhrEndpoints"):
        lines.append("## 7. API Endpoints & Auth Guards (`bearer_token` vs `web_session_cookie` vs `public`)")
        for ar in b["apiRoutesSample"][:8]:
            lines.append(f"- `{ar['method']} {ar['path']}` -> auth: **`{ar['authType']}`**")
        if b["capturedXhrEndpoints"]:
            lines.append("- **Live XHR Sample**: " + ", ".join(f"`{x}`" for x in b["capturedXhrEndpoints"][:8]))
        lines.append("")

    return "\n".join(lines) + "\n"


def validate_ai_test_plan(project_dir: Path) -> dict[str, Any]:
    """Deterministically lint AI-authored scenarios in <50ms (0 LLM tokens) before browser execution."""
    cfg = load_config(project_dir)
    base_url = str(cfg.get("baseUrl") or "").strip()
    dash_url = str(cfg.get("dashboardUrl") or "").strip()
    distinct_dash = bool(base_url and dash_url and base_url.rstrip("/") != dash_url.rstrip("/"))

    disc_path = project_dir / "discovery" / "discovery-index.json"
    disc: dict[str, Any] = json.loads(disc_path.read_text(encoding="utf-8")) if disc_path.exists() else {}

    # Collect known control labels exclusively present in Admin Dashboard vs Customer Storefront
    user_control_labels: set[str] = set()
    for sn in _load_snapshots(project_dir, disc.get("pages", [])):
        for b in sn.get("buttons", []):
            if b.get("text"):
                user_control_labels.add(str(b["text"]).strip().lower())
        for fm in sn.get("forms", []):
            if fm.get("submitText"):
                user_control_labels.add(str(fm["submitText"]).strip().lower())
            for fl in fm.get("fields", []):
                for k in ("label", "placeholder", "name", "id", "testid"):
                    if fl.get(k):
                        user_control_labels.add(str(fl[k]).strip().lower())
        for inp in sn.get("standaloneInputs", []):
            for k in ("label", "placeholder", "name", "id", "testid"):
                if inp.get(k):
                    user_control_labels.add(str(inp[k]).strip().lower())

    dash_only_labels: set[str] = set()
    for dsn in _load_snapshots(project_dir, disc.get("dashboardPages", [])):
        for b in dsn.get("buttons", []):
            txt = str(b.get("text") or "").strip().lower()
            if txt and txt not in user_control_labels:
                dash_only_labels.add(txt)
        for fm in dsn.get("forms", []):
            for fl in fm.get("fields", []):
                for k in ("label", "placeholder"):
                    v = str(fl.get(k) or "").strip().lower()
                    if v and v not in user_control_labels:
                        dash_only_labels.add(v)

    composite_tokens: set[str] = set()
    for g in (disc.get("domainIntelligence") or {}).get("crossSurfaceEntityGuidance", []):
        if g.get("suitability") == "composite_requires_children":
            el = str(g.get("entity") or "").lower()
            if el:
                composite_tokens.add(el)
                composite_tokens.add(el[:-1] + "ies" if el.endswith("y") else el + "s")

    errors: list[str] = []
    warnings: list[str] = []
    plans_dir = project_dir / "plans"

    # 1. Validate Customer Web scenarios (`plans/scenarios.json`)
    sc_path = plans_dir / "scenarios.json"
    web_scenarios: list[dict[str, Any]] = []
    action_target_counts: Counter[str] = Counter()
    auto_count = 0

    if sc_path.exists():
        raw_sc = json.loads(sc_path.read_text(encoding="utf-8"))
        web_scenarios = raw_sc.get("scenarios", []) if isinstance(raw_sc, dict) else []
        for sc in web_scenarios:
            sid = str(sc.get("id") or "UNKNOWN")
            title_low = str(sc.get("title") or "").lower()
            if sid.startswith("AUTO-"):
                auto_count += 1
            is_rbac_neg_test = any(
                k in sid.lower() or k in title_low
                for k in ("rbac", "isolation", "block", "403", "unauth", "denied", "redirect")
            )
            for idx, st in enumerate(sc.get("steps", [])):
                act = str(st.get("action") or "")
                if act not in VALID_WEB_ACTIONS:
                    errors.append(f"[{sid} step {idx + 1}] Invalid web action '{act}'.")
                    continue
                if act == "goto":
                    u = str(st.get("url") or "")
                    if not u:
                        errors.append(f"[{sid} step {idx + 1}] 'goto' missing 'url'.")
                    elif distinct_dash and is_dashboard_url(u, base_url, dash_url) and not is_rbac_neg_test:
                        warnings.append(
                            f"[{sid}] Customer scenario navigates to Admin Dashboard URL '{u}' without being an RBAC block test — put Admin flows in `cross-surface-scenarios.json` (`dashboardSteps`)."
                        )
                elif act in ("fill", "click", "select", "select_custom", "toggle_switch"):
                    tgt = st.get("target")
                    t_val = str(tgt.get("value") if isinstance(tgt, dict) else tgt or "").strip()
                    if not t_val:
                        errors.append(f"[{sid} step {idx + 1}] '{act}' has empty target locator.")
                    else:
                        sig = f"{act}:{t_val.lower()}"
                        action_target_counts[sig] += 1
                        if t_val.lower() in dash_only_labels and user_control_labels:
                            warnings.append(
                                f"[{sid} step {idx + 1}] Customer scenario targets '{t_val}', which was only seen in Admin Dashboard snapshots (possible Admin vs. Customer role confusion!)."
                            )

        for sig, cnt in action_target_counts.items():
            if cnt >= 4:
                warnings.append(
                    f"Repetitive step '{sig}' appears {cnt} times across `scenarios.json` — deduplicate shared actions into 1 journey!"
                )

    ai_curation_recommended = bool(web_scenarios and (auto_count / max(1, len(web_scenarios))) >= 0.8)
    if ai_curation_recommended:
        warnings.append(
            f"{auto_count}/{len(web_scenarios)} web scenarios are still baseline `AUTO-*` skeletons — enrich `scenarios.json` with smart, stateful domain journeys from `discovery/ai-architect-brief.md`."
        )

    # 2. Validate Dashboard & Cross-Surface scenarios (`plans/cross-surface-scenarios.json`)
    cs_path = plans_dir / "cross-surface-scenarios.json"
    cs_scenarios: list[dict[str, Any]] = []
    passive_dash_only = 0
    if cs_path.exists():
        raw_cs = json.loads(cs_path.read_text(encoding="utf-8"))
        cs_scenarios = raw_cs.get("scenarios", []) if isinstance(raw_cs, dict) else []
        for csc in cs_scenarios:
            cid = str(csc.get("id") or "XSURF")
            for key_name in ("preUserWebSteps", "dashboardSteps", "verifyUserWeb", "cleanupDashboardSteps"):
                for idx, st in enumerate(csc.get(key_name) or []):
                    act = str(st.get("action") or "")
                    if act not in VALID_WEB_ACTIONS:
                        errors.append(f"[{cid} {key_name} step {idx + 1}] Invalid web action '{act}'.")
                    if act == "click":
                        raw_t = st.get("target")
                        css_v = str(raw_t.get("value") if isinstance(raw_t, dict) else raw_t or "").strip().lower()
                        if css_v in ("button[type='submit']", 'button[type="submit"]', "form button[type='submit']", 'form button[type="submit"]'):
                            warnings.append(
                                f"[{cid} {key_name} step {idx + 1}] Unscoped `{css_v}` can hit navbar Logout forms! Use `\"action\": \"submit_form\"` or explicit button role/name."
                            )
            role_block = csc.get("verifyRoleWeb")
            if isinstance(role_block, dict):
                r_steps = role_block.get("steps") or []
                for idx, rst in enumerate(r_steps):
                    ract = str(rst.get("action") or "")
                    if ract not in VALID_WEB_ACTIONS:
                        errors.append(f"[{cid} verifyRoleWeb step {idx + 1}] Invalid web action '{ract}'.")
            elif isinstance(role_block, list):
                for idx, rst in enumerate(role_block):
                    ract = str(rst.get("action") or "")
                    if ract not in VALID_WEB_ACTIONS:
                        errors.append(f"[{cid} verifyRoleWeb step {idx + 1}] Invalid web action '{ract}'.")

            for idx, mst in enumerate(csc.get("verifyUserMobile") or []):
                mact = str(mst.get("action") or "")
                if mact not in VALID_MOBILE_ACTIONS:
                    errors.append(f"[{cid} verifyUserMobile step {idx + 1}] Invalid mobile action '{mact}'.")

            d_acts = {str(s.get("action") or "") for s in (csc.get("dashboardSteps") or [])}
            is_interactive_crud = bool(
                d_acts & {"fill", "submit_form", "click_row_action", "toggle_switch", "select", "select_custom"}
                or csc.get("verifyRoleWeb")
            )
            if not is_interactive_crud:
                passive_dash_only += 1

            # Check composite entity visibility precondition trap
            has_user_verify = bool(csc.get("verifyUserWeb") or csc.get("verifyUserMobile"))
            d_urls = [str(s.get("url") or "").lower() for s in (csc.get("dashboardSteps") or []) if s.get("action") == "goto"]
            has_fill_mutation = any(s.get("action") in ("fill", "submit_form") for s in (csc.get("dashboardSteps") or []))
            if has_user_verify and has_fill_mutation and composite_tokens:
                hit_comp = [tok for tok in composite_tokens if any(f"/{tok}" in u for u in d_urls)]
                if hit_comp and len(set(d_urls)) == 1 and "edit" not in " ".join(d_urls) and "edit" not in str(csc.get("title", "")).lower():
                    warnings.append(
                        f"[{cid}] Mutates composite entity route ({d_urls[0]}) and expects Customer View visibility — ensure required active child items exist (see `domain-intelligence.md`), or edit an existing populated item!"
                    )

        allow_writes = bool(cfg.get("safety", {}).get("allowWrites")) or str(cfg.get("environment", "")).lower() == "local"
        if allow_writes and len(cs_scenarios) >= 4 and (passive_dash_only / len(cs_scenarios)) > 0.75:
            warnings.append(
                f"{passive_dash_only}/{len(cs_scenarios)} Admin scenarios in `cross-surface-scenarios.json` are passive page loads! Add real `Create -> Read -> Edit -> Verify -> Delete` CRUD and `verifyRoleWeb` dynamic RBAC scenarios."
            )

    return {
        "valid": len(errors) == 0,
        "errorsCount": len(errors),
        "warningsCount": len(warnings),
        "aiCurationRecommended": ai_curation_recommended,
        "webScenariosCount": len(web_scenarios),
        "crossSurfaceScenariosCount": len(cs_scenarios),
        "errors": errors,
        "warnings": warnings,
    }
