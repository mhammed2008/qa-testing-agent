"""Universal Zero-Token Codebase & Domain Intelligence Engine (`code_intelligence.py`).

Statically analyzes arbitrary backend, web, and mobile repositories (PHP/Laravel, Python/FastAPI/Django,
TypeScript/JavaScript/Next.js/NestJS/Express/Prisma, Flutter/Dart, OpenAPI) in pure Python (0 LLM tokens)
to extract:
  1. Domain Entities, Fields & Parent/Child Relationships
  2. Customer/Public Visibility Preconditions & Business Invariants (e.g., `products_count > 0`,
     `whereHas('products')`, `is_active == true`, `is_featured == true`, `status == 'published'`, `stock > 0`)
  3. Cache, Observer, Queue & Service-Worker Propagation Boundaries
  4. Declared Web/API Routes & Auth Middleware Separation (Session/CSRF vs Bearer Token)
  5. Cross-Surface Mutation Suitability Ranking (Self-Contained entities vs Composite entities requiring child data)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

SKIP_DIRS: frozenset[str] = frozenset(
    {
        "node_modules", ".git", "vendor", "__pycache__", ".venv", "venv",
        "qa-projects", ".pytest_cache", "build", "dist", ".next", ".nuxt",
        ".dart_tool", "ios", "android", "macos", "linux", "windows", "web",
        "storage", "bootstrap", "coverage", ".idea", ".vscode",
    }
)

SOURCE_EXTS: frozenset[str] = frozenset({".php", ".py", ".ts", ".tsx", ".js", ".jsx", ".prisma", ".dart"})

# Universal patterns detecting customer/storefront visibility preconditions & query filters across stacks
VISIBILITY_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "non_empty_relation_required",
        "Requires >= 1 related child record to appear in public/customer queries",
        re.compile(
            r"(?:whereHas|orWhereHas|has)\s*\(\s*['\"]([\w.]+)['\"]"
            r"|([\w]+)_count\s*(?:>|>=|!==?|!=)\s*0"
            r"|\.filter\s*\([^)]*count\s*>\s*0"
            r"|\bsome\s*:\s*\{\s*\w+"
            r"|HAVING\s+COUNT\s*\([^)]+\)\s*>\s*0",
            re.IGNORECASE,
        ),
    ),
    (
        "active_or_published_flag",
        "Filtered by active/published/enabled boolean or status state",
        re.compile(
            r"(?:where|filter|filter_by)\s*\(\s*['\"]?(is_active|is_published|is_visible|is_enabled|active|published|enabled|status)['\"]?\s*(?:,|=|==|===)\s*(['\"\w]+)"
            r"|\b(is_active|is_published|is_visible|published)\s*:\s*(true|1)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "featured_or_pinned_flag",
        "Filtered by featured/promoted/homepage flag on landing views",
        re.compile(
            r"(?:where|filter)\s*\(\s*['\"]?(is_featured|featured|show_on_home|is_pinned|is_promoted)['\"]?\s*(?:,|=)\s*(true|1)"
            r"|\b(is_featured|show_on_home)\s*:\s*true\b",
            re.IGNORECASE,
        ),
    ),
    (
        "stock_or_inventory_guard",
        "Filtered by positive stock / inventory availability",
        re.compile(
            r"(?:where|filter)\s*\(\s*['\"]?(stock|quantity|inventory|available_qty)['\"]?\s*,\s*['\"]?>['\"]?\s*,\s*0"
            r"|\b(in_stock|is_available)\s*(?:==|===|:)\s*true\b",
            re.IGNORECASE,
        ),
    ),
    (
        "schedule_or_expiry_window",
        "Filtered by date/time schedule window (`starts_at` / `expires_at` / `published_at`)",
        re.compile(
            r"(?:where|whereDate|filter)\s*\(\s*['\"]?(starts_at|ends_at|expires_at|published_at|valid_until|valid_from)['\"]?",
            re.IGNORECASE,
        ),
    ),
    (
        "approval_or_verification_guard",
        "Requires moderation approval or verification (`is_approved` / `approved_at` / `verified_at`)",
        re.compile(
            r"(?:where|whereNotNull|filter)\s*\(\s*['\"]?(is_approved|approved_at|verified_at|moderation_status)['\"]?",
            re.IGNORECASE,
        ),
    ),
)

RELATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hasMany", re.compile(r"(?:hasMany|HasMany)\s*\(\s*([A-Z]\w*)|(\w+)\s*:\s*([A-Z]\w*)\[\]")),
    ("belongsTo", re.compile(r"(?:belongsTo|BelongsTo|ForeignKey)\s*\(\s*['\"]?([A-Z]\w*)")),
    ("belongsToMany", re.compile(r"(?:belongsToMany|ManyToManyField)\s*\(\s*['\"]?([A-Z]\w*)")),
)

CACHE_AND_ASYNC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("server_cache", re.compile(r"\b(?:Cache::remember|Cache::rememberForever|Cache::tags|@cache|cache_page|unstable_cache|revalidateTag|revalidatePath)\b")),
    ("cache_invalidation", re.compile(r"\b(?:Cache::forget|Cache::flush|clear\w*Cache\w*|invalidate\w*Cache\w*)\b", re.IGNORECASE)),
    ("model_observer_or_signal", re.compile(r"\b(?:::observe\s*\(|@receiver\s*\(post_save|afterCreate|afterUpdate)\b")),
    ("background_queue", re.compile(r"\b(?:ShouldQueue|Queue::push|dispatch\s*\(|@shared_task| BackgroundTasks|\.addJob\s*\()\b")),
)


def _file_priority(rel_path: str) -> int:
    low = "/" + rel_path.replace("\\", "/").lower()
    if any(k in low for k in ("/models/", "/entities/", "/schemas/", "models.py", ".prisma")):
        return 0
    if any(k in low for k in ("/routes/", "urls.py", "router", "api_client", "api_endpoints")):
        return 1
    if any(k in low for k in ("/services/", "/repositories/", "/observers/")):
        return 2
    if any(k in low for k in ("/controllers/", "/views/", "api")):
        return 3
    return 4


def _iter_repo_files(repo_path: Path, max_files: int = 600) -> tuple[list[Path], bool]:
    candidates: list[tuple[int, str, Path]] = []
    if not repo_path.exists():
        return ([], False)
    for root, dirs, filenames in os.walk(repo_path):
        # Prune heavy third-party/build directories in-place before descending (100x faster than rglob!)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        root_p = Path(root)
        for fname in sorted(filenames):
            ext = os.path.splitext(fname)[1].lower()
            if ext not in SOURCE_EXTS:
                continue
            p = root_p / fname
            try:
                if p.stat().st_size > 300_000:
                    continue
            except OSError:
                continue
            rel = str(p.relative_to(repo_path)).replace("\\", "/")
            candidates.append((_file_priority(rel), rel, p))
    candidates.sort(key=lambda item: (item[0], item[1]))
    truncated = len(candidates) > max_files
    return ([item[2] for item in candidates[:max_files]], truncated)


def _infer_entity_name(file_path: Path, content: str) -> str:
    # Check explicit class declaration first
    m_cls = re.search(
        r"class\s+([A-Z]\w*)\s+(?:extends\s+(?:Model|Authenticatable|Pivot)|\(models\.Model\)|\(BaseModel\))",
        content,
    )
    if m_cls:
        return m_cls.group(1)
    stem = file_path.stem
    for suffix in (
        "Controller", "Service", "Repository", "Observer", "Policy",
        "Resource", "Request", "Model", "Serializer", "ViewSet",
        "_controller", "_service", "_repository", "_model", "_router",
    ):
        if stem.endswith(suffix) and len(stem) > len(suffix):
            stem = stem[: -len(suffix)]
    for prefix in ("Admin", "Api", "Public", "Customer", "Storefront"):
        if stem.startswith(prefix) and len(stem) > len(prefix) and stem[len(prefix)].isupper():
            stem = stem[len(prefix) :]
    return stem.strip("_-") or file_path.stem


def _is_admin_only_file(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lower()
    return "/admin/" in f"/{norm}" or norm.startswith("admin/")


def _extract_entities_and_rules(repo_path: Path, files: list[Path]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    entities: dict[str, dict[str, Any]] = {}
    visibility_rules: list[dict[str, Any]] = []
    propagation_signals: set[str] = set()
    seen_rules: set[tuple[str, str, str]] = set()

    for fpath in files:
        rel = str(fpath.relative_to(repo_path)).replace("\\", "/")
        low_rel = rel.lower()
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue

        # 1. Prisma schema multi-model support
        if fpath.suffix.lower() == ".prisma":
            for pm in re.finditer(r"model\s+([A-Z]\w*)\s*\{([^}]*)\}", text):
                ename, body = pm.group(1), pm.group(2)
                fields = re.findall(r"(?m)^\s*([a-zA-Z_]\w*)\s+[A-Za-z_]", body)
                rels = re.findall(r"(?m)^\s*[a-zA-Z_]\w*\s+([A-Z]\w*)(\[\])?", body)
                entities[ename] = {
                    "entity": ename,
                    "file": rel,
                    "fields": fields[:18],
                    "hasMany": sorted({r[0] for r in rels if r[1]}),
                    "belongsTo": sorted({r[0] for r in rels if not r[1] and r[0] not in ("String", "Int", "Boolean", "Float", "DateTime", "Json", "Decimal", "BigInt")}),
                }
            continue

        # 2. Model / Entity definitions (Laravel Eloquent, Django, Pydantic/SQLAlchemy, TypeORM, Dart)
        is_model_dir = any(seg in f"/{low_rel}" for seg in ("/models/", "/entities/", "/schemas/", "models.py"))
        is_helper_or_trait = any(seg in f"/{low_rel}" for seg in ("/traits/", "/concerns/", "/middleware/", "/providers/"))
        if is_model_dir and not is_helper_or_trait:
            ename = _infer_entity_name(fpath, text)
            if not ename:
                continue
            # Canonicalize PascalCase entity key case-insensitively so `Category` and `category` merge cleanly!
            ekey = ename.lower()
            canonical_name = ename if ename[0].isupper() else (entities[ekey]["entity"] if ekey in entities else ename[:1].upper() + ename[1:])
            fields: list[str] = list(entities.get(ekey, {}).get("fields", []))
            m_fill = re.search(r"\$fillable\s*=\s*\[([^\]]+)\]", text, re.DOTALL)
            if m_fill:
                fields.extend(re.findall(r"['\"]([a-zA-Z0-9_]+)['\"]", m_fill.group(1)))
            if not fields:
                fields.extend(re.findall(r"(?m)^\s+([a-z_][a-z0-9_]{1,30})\s*(?:=|:)\s*(?:models\.|Column|Field|string|number|boolean)", text))

            has_many: set[str] = set(entities.get(ekey, {}).get("hasMany", []))
            belongs_to: set[str] = set(entities.get(ekey, {}).get("belongsTo", []))
            for rkind, rpat in RELATION_PATTERNS:
                for rm in rpat.finditer(text):
                    target_cls = next((g for g in rm.groups() if g and g[0].isupper()), "")
                    if not target_cls or target_cls.lower() == ekey:
                        continue
                    if rkind == "hasMany":
                        has_many.add(target_cls)
                    else:
                        belongs_to.add(target_cls)

            entities[ekey] = {
                "entity": canonical_name,
                "file": entities[ekey]["file"] if (ekey in entities and ename[0].islower()) else rel,
                "fields": list(dict.fromkeys(fields))[:18],
                "hasMany": sorted(has_many),
                "belongsTo": sorted(belongs_to),
            }

        # 3. Customer / Public / Storefront Visibility Preconditions & Query Filters
        if not _is_admin_only_file(rel) and "test" not in low_rel:
            lines = text.splitlines()
            inferred_ent = _infer_entity_name(fpath, text)
            for rule_kind, rule_desc, pat in VISIBILITY_PATTERNS:
                for m in pat.finditer(text):
                    line_no = text.count("\n", 0, m.start()) + 1
                    snippet = lines[line_no - 1].strip()[:160] if 0 < line_no <= len(lines) else m.group(0)[:120]
                    # Filter out user-specific ownership/purchase existence checks (e.g. `whereHas('order', ... user_id ...)->exists()`)
                    if rule_kind == "non_empty_relation_required" and re.search(
                        r"\b(?:user_id|customer_id|auth\s*\(|->exists\s*\()", snippet, re.IGNORECASE
                    ):
                        continue
                    # Credit rule to explicitly queried model on the line (`PaymentMethod::where`, `Category.objects`, `prisma.page.`)
                    explicit_model_m = re.search(
                        r"\b([A-Z][A-Za-z0-9_]+)::(?:query|where|with|withCount|has|whereHas)\b"
                        r"|\b([A-Z][A-Za-z0-9_]+)\.objects\b"
                        r"|\bprisma\.([a-zA-Z0-9_]+)\.",
                        snippet,
                    )
                    if explicit_model_m:
                        raw_m = next(g for g in explicit_model_m.groups() if g)
                        if raw_m not in ("Route", "DB", "Cache", "Auth", "Log", "Request", "Response"):
                            target_ent = raw_m[:1].upper() + raw_m[1:]
                        else:
                            target_ent = inferred_ent
                    else:
                        target_ent = inferred_ent
                    dedup_k = (target_ent.lower(), rule_kind, snippet[:65])
                    if dedup_k in seen_rules:
                        continue
                    seen_rules.add(dedup_k)
                    visibility_rules.append(
                        {
                            "entity": target_ent,
                            "ruleType": rule_kind,
                            "summary": rule_desc,
                            "location": f"{rel}:L{line_no}",
                            "codeExcerpt": snippet[:140],
                        }
                    )
                    if len(visibility_rules) >= 50:
                        break

        # 4. Cache, Observer & Queue propagation signals
        for sig_kind, sig_pat in CACHE_AND_ASYNC_PATTERNS:
            if sig_pat.search(text):
                propagation_signals.add(f"{sig_kind} ({rel})")

    # Check Service Worker presence in public/
    for sw_rel in ("public/sw.js", "public/service-worker.js", "src/sw.ts", "src/service-worker.ts"):
        if (repo_path / sw_rel).exists():
            propagation_signals.add(f"service_worker ({sw_rel})")

    return sorted(entities.values(), key=lambda x: x["entity"]), visibility_rules, sorted(propagation_signals)[:20]


UNSAFE_SEED_TOKENS: tuple[str, ...] = (
    "logout", "signout", "sign-out", "export", "download", "delete", "destroy",
    "remove", "webhook", "callback", "oauth", "verify", "reset", "unsubscribe", " impersonate",
)


def _clean_static_seed_path(raw_path: str) -> str | None:
    """Normalize a declared GET route into a safe crawleable seed path, or None if parameterized/unsafe."""
    p = "/" + raw_path.strip().lstrip("/")
    # Strip leading optional/mandatory locale placeholder (`/{locale}/orders`, `/{locale?}/returns`, `/:lang/cart`)
    p = re.sub(r"^/(?:\{[a-zA-Z_]*locale[a-zA-Z_?]*\}|\{[a-zA-Z_]*lang[a-zA-Z_?]*\}|:(?:locale|lang)\??)(?=/|$)", "", p, flags=re.IGNORECASE)
    p = "/" + p.lstrip("/")
    # Reject routes that still require dynamic parameters (`{id}`, `{slug}`, `:id`, `<int:pk>`, `[slug]`)
    if any(ch in p for ch in ("{", "}", ":", "<", ">", "[", "]", "*")):
        return None
    low = p.lower()
    if low.startswith("/api/") or low == "/api":
        return None
    if any(low.endswith(ext) for ext in (".xml", ".txt", ".json", ".rss", ".atom", ".csv", ".pdf", ".png", ".jpg", ".svg", ".ico")):
        return None
    if any(tok in low for tok in UNSAFE_SEED_TOKENS):
        return None
    return p.rstrip("/") or "/"


def _extract_routes_and_auth_boundaries(repo_path: Path, files: list[Path]) -> dict[str, Any]:
    """Extract declared routes, static GET seed paths for crawling, and Session/Cookie vs Token/API guards."""
    api_routes: list[dict[str, str]] = []
    web_routes: list[dict[str, str]] = []
    mobile_endpoints: list[str] = []
    static_web_seeds: list[str] = []

    def _add_seed(candidate: str) -> None:
        cleaned = _clean_static_seed_path(candidate)
        if cleaned and cleaned != "/" and cleaned not in static_web_seeds:
            static_web_seeds.append(cleaned)

    for fpath in files:
        rel = str(fpath.relative_to(repo_path)).replace("\\", "/")
        low_rel = rel.lower()

        # File-based frontend routers (Next.js `app/**/page.tsx`, `pages/**/*.tsx`, Nuxt `pages/**/*.vue`)
        m_app_page = re.match(r"^(?:src/)?app/(.+)/page\.(?:tsx|jsx|ts|js)$", rel)
        if m_app_page:
            segs = [s for s in m_app_page.group(1).split("/") if not (s.startswith("(") and s.endswith(")"))]
            route_p = "/" + "/".join(segs)
            web_routes.append({"method": "GET", "path": route_p, "authType": "auto", "source": rel})
            _add_seed(route_p)
            continue
        m_pages_router = re.match(r"^(?:src/)?pages/(.+)\.(?:tsx|jsx|ts|js|vue)$", rel)
        if m_pages_router and not low_rel.startswith(("pages/api/", "src/pages/api/")):
            raw_seg = m_pages_router.group(1)
            if not raw_seg.split("/")[-1].startswith("_"):
                route_p = "/" + ("" if raw_seg == "index" else re.sub(r"/index$", "", raw_seg))
                web_routes.append({"method": "GET", "path": route_p, "authType": "auto", "source": rel})
                _add_seed(route_p)
            continue

        if fpath.suffix.lower() != ".dart" and not any(
            tok in low_rel for tok in ("route", "router", "urls.py", "api", "main.py", "app.py", "controller")
        ):
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue

        is_api_file = "api" in low_rel and "routes/web" not in low_rel
        # Laravel Route::get/view/post(...) with brace-depth middleware/prefix group tracking
        if fpath.suffix.lower() == ".php":
            brace_depth = 0
            group_stack: list[tuple[int, str, str]] = []  # (depth, prefix, auth_type)
            pending_prefix = ""
            pending_auth = ""
            for raw_ln in text.splitlines():
                mpref = re.search(r"prefix\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", raw_ln)
                if mpref:
                    pending_prefix = mpref.group(1).strip("/")
                if re.search(r"auth:sanctum|auth:api", raw_ln):
                    pending_auth = "bearer_token"
                elif re.search(r"['\"]auth['\"]", raw_ln):
                    pending_auth = "web_session_cookie"

                for m in re.finditer(r"Route::(get|view|post|put|patch|delete|resource|apiResource)\s*\(\s*['\"]([^'\"]+)['\"]", raw_ln, re.IGNORECASE):
                    raw_verb, rpath = m.group(1).upper(), m.group(2).strip("/")
                    method = "GET" if raw_verb in ("VIEW", "RESOURCE", "APIRESOURCE") else raw_verb
                    active_prefixes = [p for _, p, _ in group_stack if p]
                    if pending_prefix and "group(" not in raw_ln:
                        active_prefixes.append(pending_prefix)
                    joined = "/".join([*active_prefixes, rpath]).strip("/")
                    full_p = f"/api/{joined}" if (is_api_file and not joined.startswith("api/")) else f"/{joined}"
                    active_auths = [a for _, _, a in group_stack if a]
                    line_auth = (
                        "bearer_token"
                        if re.search(r"auth:sanctum|auth:api", raw_ln)
                        else (active_auths[-1] if active_auths else ("web_session_cookie" if not is_api_file else "public"))
                    )
                    entry = {"method": method, "path": full_p, "authType": line_auth, "source": rel}
                    if is_api_file:
                        api_routes.append(entry)
                    else:
                        web_routes.append(entry)
                        if method == "GET":
                            _add_seed(full_p)

                opens = raw_ln.count("{")
                closes = raw_ln.count("}")
                if opens > 0 and ("group(" in raw_ln or pending_prefix or pending_auth):
                    group_stack.append((brace_depth + opens, pending_prefix, pending_auth))
                    pending_prefix = ""
                    pending_auth = ""
                brace_depth += opens - closes
                while group_stack and brace_depth < group_stack[-1][0]:
                    group_stack.pop()

        # FastAPI / Flask / Django / Express / NestJS / Vue-Router / React-Router routes
        elif fpath.suffix.lower() in (".py", ".ts", ".tsx", ".js", ".jsx"):
            for m in re.finditer(r"(?:@(?:app|router)\.|router\.)(get|post|put|patch|delete)\s*\(\s*['\"]([^'\"]+)['\"]", text, re.IGNORECASE):
                method, rpath = m.group(1).upper(), m.group(2)
                is_api_r = is_api_file or rpath.startswith("/api")
                target_list = api_routes if is_api_r else web_routes
                target_list.append({"method": method, "path": rpath, "authType": "auto", "source": rel})
                if not is_api_r and method == "GET":
                    _add_seed(rpath)
            # Vue Router / React Router `{ path: '/checkout' }` or `<Route path="/orders" />`
            for mr in re.finditer(r"(?:\bpath\s*:\s*|path=)['\"](/[a-zA-Z0-9_./:-]+)['\"]", text):
                rp_val = mr.group(1)
                if not rp_val.startswith("/api"):
                    web_routes.append({"method": "GET", "path": rp_val, "authType": "auto", "source": rel})
                    _add_seed(rp_val)

        # Flutter / Mobile client endpoint constants & HTTP/Dio client calls
        elif fpath.suffix.lower() == ".dart":
            for pat in (
                r"(?:static\s+const|final)\s+\w+\s*=\s*['\"](/[^'\"]{2,80}|https?://[^'\"]+)['\"]",
                r"\.(?:get|post|put|patch|delete)\s*(?:<[^>]+>)?\s*\(\s*['\"](/[^'\"]{2,80}|https?://[^'\"]+)['\"]",
            ):
                for m in re.finditer(pat, text):
                    val = m.group(1)
                    if val not in mobile_endpoints:
                        mobile_endpoints.append(val)

    return {
        "apiRoutesCount": len(api_routes),
        "webRoutesCount": len(web_routes),
        "apiRoutesAll": api_routes[:250],
        "webRoutesAll": web_routes[:250],
        "apiRoutesSample": api_routes[:35],
        "webRoutesSample": web_routes[:35],
        "staticWebSeedPaths": static_web_seeds[:80],
        "mobileClientEndpoints": mobile_endpoints[:30],
    }


def extract_git_change_radar(
    repo_paths: list[Path],
    *,
    web_routes: list[dict[str, str]] | None = None,
    api_routes: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Detect uncommitted or last-commit changed routes, UI screens, and domain logic via git (0 LLM tokens)."""
    changed_files: list[str] = []
    changed_routes_files: list[str] = []
    changed_ui_views: list[str] = []
    changed_domain_logic: list[str] = []

    for rp in repo_paths:
        if not rp or not (rp / ".git").exists():
            continue
        raw_paths: set[str] = set()
        try:
            st = subprocess.run(
                ["git", "-C", str(rp), "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if st.returncode == 0:
                for ln in st.stdout.splitlines():
                    if len(ln) > 3:
                        fpath = ln[3:].strip().split(" -> ")[-1].strip('"')
                        raw_paths.add(fpath.replace("\\", "/"))
            if not raw_paths:
                df = subprocess.run(
                    ["git", "-C", str(rp), "diff", "--name-only", "HEAD~1..HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                )
                if df.returncode == 0:
                    for ln in df.stdout.splitlines():
                        if ln.strip():
                            raw_paths.add(ln.strip().replace("\\", "/"))
        except Exception:
            continue

        for rel in sorted(raw_paths):
            parts = set(rel.split("/"))
            if SKIP_DIRS & parts or "qa-projects" in rel:
                continue
            ext = os.path.splitext(rel)[1].lower()
            if ext not in (*SOURCE_EXTS, ".vue", ".svelte", ".html"):
                continue
            changed_files.append(rel)
            low = rel.lower()
            if any(k in low for k in ("route", "router", "urls.py")):
                changed_routes_files.append(rel)
            elif ext in (".vue", ".tsx", ".jsx", ".svelte") or "blade.php" in low or "/screens/" in low or "/pages/" in low or "/views/" in low:
                changed_ui_views.append(rel)
            elif any(k in low for k in ("model", "service", "controller", "repository", "policy", "observer", "action")):
                changed_domain_logic.append(rel)

    # Map changed UI/controller stems onto matching route paths so the crawler & AI target them first!
    changed_tokens: set[str] = set()
    for f in [*changed_ui_views, *changed_domain_logic]:
        stem = Path(f).stem
        for suf in ("Controller", "Service", "Page", "Screen", "View", "Model", "_controller", "_service"):
            if stem.endswith(suf) and len(stem) > len(suf) + 1:
                stem = stem[: -len(suf)]
        tok = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", stem).lower().strip("_-")
        if len(tok) >= 3:
            changed_tokens.add(tok)
            changed_tokens.add(tok.replace("-", ""))

    priority_routes: list[str] = []
    for r in [*(web_routes or []), *(api_routes or [])]:
        rp_str = str(r.get("path") or "")
        rp_clean = rp_str.lower().replace("-", "").replace("_", "")
        if any(t in rp_clean for t in changed_tokens) and rp_str not in priority_routes:
            priority_routes.append(rp_str)

    return {
        "changedFilesCount": len(changed_files),
        "changedRouteFiles": changed_routes_files[:10],
        "changedUiViews": changed_ui_views[:15],
        "changedDomainLogic": changed_domain_logic[:15],
        "priorityRoutes": priority_routes[:15],
    }


def _rank_cross_surface_candidates(
    entities: list[dict[str, Any]],
    visibility_rules: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Classify entities into SAFE SELF-CONTAINED sync targets vs COMPOSITE targets with child preconditions!"""
    rules_by_entity: dict[str, list[dict[str, Any]]] = {}
    for vr in visibility_rules:
        rules_by_entity.setdefault(vr["entity"].lower(), []).append(vr)
        # Also match singular/plural stem
        stem = vr["entity"].lower().rstrip("s")
        if stem.endswith("ie"):
            stem = stem[:-2] + "y"
        rules_by_entity.setdefault(stem, []).append(vr)

    guidance: list[dict[str, Any]] = []
    for ent in entities:
        ename = ent["entity"]
        elow = ename.lower()
        estem = elow.rstrip("s")
        matched_rules = list({r["location"]: r for r in (rules_by_entity.get(elow, []) + rules_by_entity.get(estem, []))}.values())
        rule_types = {r["ruleType"] for r in matched_rules}

        if "non_empty_relation_required" in rule_types:
            child_list = ", ".join(ent.get("hasMany", [])) or "related child items"
            strategy = (
                f"COMPOSITE PRECONDITION: Creating an empty `{ename}` alone WILL NOT appear in customer views "
                f"because public queries filter out `{ename}` records with 0 active children ({child_list}). "
                f"To test cross-surface sync on `{ename}`: either (a) edit & revert a non-destructive field on an existing populated `{ename}`, "
                f"or (b) also create/attach an active child record ({child_list}) and roll back both."
            )
            suitability = "composite_requires_children"
        elif matched_rules:
            flags_needed = ", ".join(sorted(rule_types))
            strategy = (
                f"PRECONDITION FLAGS REQUIRED ({flags_needed}): Ensure required visibility flags/dates/stock are enabled "
                f"(see {', '.join(r['location'] for r in matched_rules[:2])}) when testing `{ename}` propagation to customer views."
            )
            suitability = "self_contained_with_flags"
        else:
            strategy = f"SELF-CONTAINED: `{ename}` has no non-empty child filter detected; suitable for direct create/toggle -> verify -> rollback."
            suitability = "self_contained"

        guidance.append(
            {
                "entity": ename,
                "suitability": suitability,
                "fields": ent.get("fields", [])[:10],
                "hasMany": ent.get("hasMany", []),
                "preconditionsCount": len(matched_rules),
                "preconditionLocations": [r["location"] for r in matched_rules[:4]],
                "qaStrategy": strategy,
            }
        )

    # Sort so composite traps & flagged entities appear right at the top where the planner/agent sees them immediately!
    order = {"composite_requires_children": 0, "self_contained_with_flags": 1, "self_contained": 2}
    guidance.sort(key=lambda g: (order.get(g["suitability"], 9), g["entity"]))
    return guidance


def _infer_project_archetype_and_capabilities(
    entities: list[dict[str, Any]],
    api_routes: list[dict[str, str]],
    web_routes: list[dict[str, str]],
    cross_surface_guidance: list[dict[str, Any]],
    repo_paths: list[Path],
) -> dict[str, Any]:
    """Infer universal Project Archetype, State Machines, RBAC Permission Model, and Full CRUD Capability Matrix (0 tokens)."""
    ent_names = {e["entity"].lower(): e for e in entities}
    all_paths = [r.get("path", "").lower() for r in [*web_routes, *api_routes]]
    blob = " ".join([*ent_names.keys(), *all_paths])

    def _has_any(*tokens: str) -> bool:
        return any(tok in blob for tok in tokens)

    # 1. Project Archetype Inference
    scores: dict[str, int] = {
        "e_commerce_platform": sum(
            2 for tok in ("product", "cart", "checkout", "order", "category", "shipping", "payment", "coupon", "wishlist", "return")
            if _has_any(tok)
        ),
        "multi_vendor_marketplace": sum(
            3 for tok in ("vendor", "seller", "merchant", "payout", "commission", "storefront")
            if _has_any(tok)
        ),
        "b2b_saas_workspace": sum(
            2 for tok in ("workspace", "tenant", "organization", "subscription", "billing", "invoice", "member", "apikey", "webhook")
            if _has_any(tok)
        ),
        "cms_publishing_portal": sum(
            2 for tok in ("article", "post", "page", "author", "comment", "media", "banner", "tag")
            if _has_any(tok)
        ),
        "booking_service_platform": sum(
            3 for tok in ("booking", "appointment", "reservation", "schedule", "slot", "calendar")
            if _has_any(tok)
        ),
        "fintech_ledger_app": sum(
            3 for tok in ("wallet", "ledger", "transaction", "transfer", "remittance", "kyc", "balance")
            if _has_any(tok)
        ),
    }
    best_arch, best_score = max(scores.items(), key=lambda kv: kv[1])
    archetype = best_arch if best_score >= 4 else "full_stack_web_and_admin_application"

    # 2. RBAC & Dynamic Role Provisioning Capability Detection
    role_routes = [p for p in all_paths if any(k in p for k in ("/roles", "/permissions", "/abilities", "/policies"))]
    user_admin_routes = [p for p in all_paths if any(k in p for k in ("/admin/users", "/admin/staff", "/admin/members", "/admin/admins", "/users"))]
    has_role_entity = _has_any("role", "permission", "ability")
    detected_permissions: list[str] = []
    for rp in repo_paths:
        if not rp or not rp.exists():
            continue
        for candidate_dir in ("database/seeders", "app/Models", "app/Policies", "src", "app"):
            cpath = rp / candidate_dir
            if not cpath.exists():
                continue
            for fp in list(cpath.rglob("*"))[:45]:
                if not fp.is_file() or fp.suffix.lower() not in SOURCE_EXTS:
                    continue
                if not any(k in fp.name.lower() for k in ("role", "permission", "policy", "ability", "auth", "seeder")):
                    continue
                try:
                    txt = fp.read_text(encoding="utf-8", errors="replace")[:40000]
                except Exception:
                    continue
                for pm in re.finditer(
                    r"['\"]([a-z][a-z0-9_-]{1,24}(?:\.[a-z][a-z0-9_-]{1,24}|_[a-z][a-z0-9_-]{1,24}))['\"]",
                    txt,
                ):
                    tok = pm.group(1)
                    if any(
                        v in tok
                        for v in ("view", "create", "edit", "update", "delete", "manage", "read", "write", "export", "approve", "assign")
                    ):
                        if tok not in detected_permissions:
                            detected_permissions.append(tok)
                if len(detected_permissions) >= 24:
                    break

    supports_dynamic_rbac = bool((role_routes or has_role_entity) and user_admin_routes)
    rbac_model = {
        "hasRoleModel": has_role_entity,
        "supportsDynamicRoleProvisioning": supports_dynamic_rbac,
        "roleAdminRoutes": sorted(set(role_routes))[:6],
        "userAdminRoutes": sorted(set(user_admin_routes))[:6],
        "samplePermissions": detected_permissions[:18],
        "recommendedQaProtocol": (
            "DYNAMIC RBAC MATRIX REQUIRED: In Admin, create a restricted custom Role (`QA Role {{RUN_TOKEN}}`) with 1 allowed module "
            "(e.g. view products/orders) and no role/user/settings permissions + create a temporary Staff User assigned ONLY that role -> "
            "authenticate via `verifyRoleWeb` (isolated BrowserContext) -> assert HTTP 200 on allowed admin module AND HTTP 403 / hidden "
            "mutation buttons on forbidden admin modules -> delete temporary Staff User & Role in `cleanupDashboardSteps`."
            if supports_dynamic_rbac
            else "Verify Anonymous vs. Customer vs. Admin route & API authorization boundaries (401/403)."
        ),
    }

    # 3. End-to-End Business State Machines
    state_machines: list[dict[str, str]] = []
    if _has_any("cart", "checkout", "order"):
        state_machines.append(
            {
                "name": "Complete Transactional Order Lifecycle",
                "flow": (
                    "Browse/Search Item -> Product Detail -> Add to Cart -> Checkout (Fill Address, Shipping & Offline/COD/Sandbox Payment) "
                    "-> Submit Order & Extract `{{ORDER_ID}}` -> Verify Order Details (human item summary + localized titles on Customer Web & Mobile App) "
                    "-> Verify Order Row in Admin `/orders` & Cancel/Clean Up Order"
                ),
            }
        )
    if _has_any("return", "refund", "warranty"):
        state_machines.append(
            {
                "name": "Post-Purchase Return / Warranty Lifecycle",
                "flow": "Customer Orders/Returns Portal -> Validate Return Request Form & Status Tracking -> Admin Returns Queue Moderation",
            }
        )
    if supports_dynamic_rbac:
        state_machines.append(
            {
                "name": "Dynamic Staff Role & Permission Enforcement Lifecycle",
                "flow": "Admin Create Restricted Role -> Create Temp Staff User -> Isolated Staff Login (`verifyRoleWeb`) -> Assert Allowed (200) vs Forbidden (403/Hidden UI) -> Delete User & Role",
            }
        )

    # 4. Complete Admin CRUD & Customer Feature Capability Matrix
    guidance_map = {g["entity"].lower(): g for g in cross_surface_guidance}
    admin_web_paths = sorted({r["path"] for r in web_routes if "/admin" in r["path"].lower() or "/dashboard" in r["path"].lower()})
    crud_matrix: list[dict[str, Any]] = []
    seen_modules: set[str] = set()

    for ap in admin_web_paths:
        segs = [s for s in ap.strip("/").split("/") if s and s.lower() not in ("admin", "dashboard", "manage", "panel")]
        if not segs or segs[-1].lower() in ("create", "edit", "export", "csv"):
            continue
        mod_slug = segs[0].lower()
        if mod_slug in seen_modules or "{" in mod_slug or ":" in mod_slug:
            continue
        seen_modules.add(mod_slug)

        singular = mod_slug[:-3] + "y" if mod_slug.endswith("ies") else mod_slug.rstrip("s")
        matched_g = guidance_map.get(mod_slug) or guidance_map.get(singular) or guidance_map.get(singular.replace("-", ""))
        ent_label = matched_g["entity"] if matched_g else mod_slug.replace("-", " ").title().replace(" ", "")
        suitability = matched_g["suitability"] if matched_g else "self_contained"

        has_create_route = any(p.startswith(f"{ap}/create") or p.startswith(f"{ap}/new") for p in admin_web_paths)
        ops = ["Read/Table-Filter", "Create", "Update/Edit", "Delete/Rollback"]
        if mod_slug in ("settings", "languages", "currencies", "payment-methods"):
            ops = ["Read", "Toggle/Update", "Cross-Surface Verify", "Revert"]
        elif mod_slug in ("reports", "inquiries", "stocktaking"):
            ops = ["Read/Filter", "Detail/Search", "Safe Validation"]

        if suitability == "composite_requires_children":
            flow_rule = (
                f"Composite CRUD: Create `{ent_label}` (`{{{{RUN_TOKEN}}}}`) + attach/create 1 active child record -> "
                "Verify Table Search + Edit -> Verify Customer Web & Mobile reflection -> Delete child & parent!"
            )
        elif mod_slug in ("roles", "users"):
            flow_rule = (
                "Full CRUD + Live RBAC Login: Create restricted Role & Staff User (`{{RUN_TOKEN}}`) -> "
                "Edit/Verify in table -> Login in `verifyRoleWeb` isolated session to test allowed (200) vs forbidden (403) -> Delete both!"
            )
        elif mod_slug == "orders":
            flow_rule = "Order Fulfillment & Cleanup: Locate newly placed Customer E2E Order (`{{ORDER_ID}}`), verify status/items, and Cancel/Rollback!"
        else:
            flow_rule = (
                f"Full CRUD Lifecycle: Create `{ent_label}` (`{{{{RUN_TOKEN}}}}`, enabling required active/published flags) "
                + (f"via `{ap}/create`" if has_create_route else f"on `{ap}` (form or modal)")
                + " -> Assert Table Row -> Edit (`click_row_action`) -> Verify Customer Web/Mobile -> Delete (`click_row_action`)!"
            )

        crud_matrix.append(
            {
                "module": mod_slug,
                "entity": ent_label,
                "adminRoute": ap,
                "hasDedicatedCreateRoute": has_create_route,
                "operations": ops,
                "suitability": suitability,
                "requiredQaFlow": flow_rule,
            }
        )

    return {
        "projectArchetype": archetype,
        "archetypeConfidenceScore": best_score,
        "rbacModel": rbac_model,
        "stateMachines": state_machines,
        "featureCrudMatrix": crud_matrix[:24],
    }
def analyze_repositories(repo_paths: list[Path], *, discovery_dir: Path | None = None) -> dict[str, Any]:
    """Run zero-token static domain intelligence across one or more repos (e.g. backend + mobile app)."""
    all_entities: list[dict[str, Any]] = []
    all_vis_rules: list[dict[str, Any]] = []
    all_prop_signals: list[str] = []
    combined_routes: dict[str, Any] = {
        "apiRoutesCount": 0,
        "webRoutesCount": 0,
        "apiRoutesAll": [],
        "webRoutesAll": [],
        "apiRoutesSample": [],
        "webRoutesSample": [],
        "staticWebSeedPaths": [],
        "mobileClientEndpoints": [],
    }
    analyzed_repos: list[str] = []

    any_truncated = False
    merged_entities: dict[str, dict[str, Any]] = {}
    for rp in repo_paths:
        if not rp or not rp.exists():
            continue
        analyzed_repos.append(str(rp.resolve()))
        files, was_trunc = _iter_repo_files(rp)
        any_truncated = any_truncated or was_trunc
        ents, vrules, psigs = _extract_entities_and_rules(rp, files)
        rinfo = _extract_routes_and_auth_boundaries(rp, files)
        for ent in ents:
            ek = ent["entity"].lower()
            if ek not in merged_entities:
                merged_entities[ek] = dict(ent)
            else:
                cur = merged_entities[ek]
                if ent["entity"][0].isupper() and not cur["entity"][0].isupper():
                    cur["entity"] = ent["entity"]
                cur["fields"] = list(dict.fromkeys([*cur["fields"], *ent["fields"]]))[:18]
                cur["hasMany"] = sorted({*cur["hasMany"], *ent["hasMany"]})
                cur["belongsTo"] = sorted({*cur["belongsTo"], *ent["belongsTo"]})
        all_vis_rules.extend(vrules)
        all_prop_signals.extend(psigs)
        combined_routes["apiRoutesCount"] += rinfo["apiRoutesCount"]
        combined_routes["webRoutesCount"] += rinfo["webRoutesCount"]
        combined_routes["apiRoutesAll"].extend(rinfo.get("apiRoutesAll", []))
        combined_routes["webRoutesAll"].extend(rinfo.get("webRoutesAll", []))
        combined_routes["apiRoutesSample"].extend(rinfo["apiRoutesSample"])
        combined_routes["webRoutesSample"].extend(rinfo["webRoutesSample"])
        for sp in rinfo.get("staticWebSeedPaths", []):
            if sp not in combined_routes["staticWebSeedPaths"]:
                combined_routes["staticWebSeedPaths"].append(sp)
        for mep in rinfo["mobileClientEndpoints"]:
            if mep not in combined_routes["mobileClientEndpoints"]:
                combined_routes["mobileClientEndpoints"].append(mep)

    all_entities = sorted(merged_entities.values(), key=lambda x: x["entity"])
    cross_surface_guidance = _rank_cross_surface_candidates(all_entities, all_vis_rules)
    git_radar = extract_git_change_radar(
        [p for p in repo_paths if p and p.exists()],
        web_routes=combined_routes["webRoutesAll"],
        api_routes=combined_routes["apiRoutesAll"],
    )
    arch_caps = _infer_project_archetype_and_capabilities(
        all_entities,
        combined_routes["apiRoutesAll"],
        combined_routes["webRoutesAll"],
        cross_surface_guidance,
        [p for p in repo_paths if p and p.exists()],
    )

    payload: dict[str, Any] = {
        "analyzedRepositories": analyzed_repos,
        "filesTruncated": any_truncated,
        "projectArchetype": arch_caps["projectArchetype"],
        "rbacModel": arch_caps["rbacModel"],
        "stateMachines": arch_caps["stateMachines"],
        "featureCrudMatrix": arch_caps["featureCrudMatrix"],
        "gitChangeRadar": git_radar,
        "entitiesCount": len(all_entities),
        "entities": all_entities[:30],
        "visibilityRulesCount": len(all_vis_rules),
        "visibilityRules": all_vis_rules[:35],
        "crossSurfaceEntityGuidance": cross_surface_guidance[:25],
        "propagationAndCacheSignals": sorted(set(all_prop_signals))[:20],
        "routes": {
            "apiRoutesCount": combined_routes["apiRoutesCount"],
            "webRoutesCount": combined_routes["webRoutesCount"],
            "apiRoutesSample": combined_routes["apiRoutesSample"][:35],
            "webRoutesSample": combined_routes["webRoutesSample"][:25],
            "staticWebSeedPaths": combined_routes["staticWebSeedPaths"][:60],
            "mobileClientEndpoints": combined_routes["mobileClientEndpoints"][:30],
        },
    }

    if discovery_dir is not None:
        discovery_dir.mkdir(parents=True, exist_ok=True)
        (discovery_dir / "domain-intelligence.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        (discovery_dir / "domain-intelligence.md").write_text(render_domain_intelligence_markdown(payload), encoding="utf-8")

    return payload


def render_domain_intelligence_markdown(intel: dict[str, Any]) -> str:
    """Render a compact, high-signal Markdown brief (~1.5k tokens) replacing 50+ manual `read_file` calls."""
    lines = [
        "# Codebase Domain & Business-Rule Intelligence (Zero-Token Static Analysis)",
        "",
        f"- **Repositories Analyzed**: {', '.join(f'`{r}`' for r in intel.get('analyzedRepositories', [])) or 'none'}",
        f"- **Domain Entities Extracted**: {intel.get('entitiesCount', 0)}",
        f"- **Customer Visibility Preconditions Found**: {intel.get('visibilityRulesCount', 0)}",
        f"- **Declared Routes**: {intel.get('routes', {}).get('webRoutesCount', 0)} Web / {intel.get('routes', {}).get('apiRoutesCount', 0)} API / {len(intel.get('routes', {}).get('mobileClientEndpoints', []))} Mobile Client Endpoints",
        "",
    ]

    guidance = intel.get("crossSurfaceEntityGuidance", [])
    if guidance:
        lines.extend(
            [
                "## 1. Cross-Surface Visibility Preconditions & Entity Invariants (CRITICAL FOR TEST DESIGN)",
                "",
                "| Entity | Relations (`hasMany`) | Cross-Surface Test Design Strategy |",
                "|---|---|---|",
            ]
        )
        for g in guidance[:18]:
            rels = ", ".join(g.get("hasMany", [])) or "—"
            lines.append(f"| **`{g['entity']}`** | `{rels}` | {g['qaStrategy']} |")
        lines.append("")

    vrules = intel.get("visibilityRules", [])
    if vrules:
        lines.extend(["## 2. Exact Source Visibility Filters & Business Rules", ""])
        for vr in vrules[:20]:
            lines.append(f"- **`{vr['entity']}`** (`{vr['ruleType']}`) at `{vr['location']}`: `{vr['codeExcerpt']}`")
        lines.append("")

    psigs = intel.get("propagationAndCacheSignals", [])
    if psigs:
        lines.extend(["## 3. Cache, Observer, Queue & Service-Worker Boundaries", ""])
        for s in psigs[:15]:
            lines.append(f"- `{s}`")
        lines.append("")

    routes = intel.get("routes", {})
    if routes.get("apiRoutesSample"):
        lines.extend(["## 4. API Route & Auth Boundary Sample (Note `bearer_token` vs `web_session_cookie`)", ""])
        for r in routes["apiRoutesSample"][:18]:
            lines.append(f"- `{r['method']} {r['path']}` — auth: `{r['authType']}` (`{r['source']}`)")
        lines.append("")

    if routes.get("mobileClientEndpoints"):
        lines.extend(["## 5. Mobile App Consumed API Endpoints", ""])
        for mep in routes["mobileClientEndpoints"][:18]:
            lines.append(f"- `{mep}`")
        lines.append("")

    return "\n".join(lines) + "\n"
