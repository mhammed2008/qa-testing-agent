"""Unified CLI for qa-agent (Zero-Code Web & Android APK, Expert UI/UX, Copy/Spelling, API/Security, Codebase, AI Safety, Reporting)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from qa_agent import __version__
from qa_agent.core.auth import configure_token_auth, get_auth_status, interactive_browser_login, login_with_credentials
from qa_agent.core.plan_gate import apply_plan_edits, approve_plan, check_plan_approved, decline_plan, get_plan_status
from qa_agent.core.project import create_run_dir, init_project, load_config, slugify
from qa_agent.core.triage import build_triage_digest
from qa_agent.engines.ai_safety import MAX_INPUT_BYTES, run_selftest, scan_project_snapshots, scan_to_payload
from qa_agent.engines.android_apk import find_aapt2, find_emulator, inspect_apk, list_avds, list_connected_devices, run_android_apk_suite
from qa_agent.engines.api_security import run_api_security_suite
from qa_agent.engines.audit_gate import apply_subagent_audits
from qa_agent.engines.auto_planner import synthesize_blackbox_plan
from qa_agent.engines.code_intelligence import analyze_repositories
from qa_agent.engines.codebase_runner import detect_frameworks, run_codebase_tests
from qa_agent.engines.copy_spelling import run_copy_audit_on_project
from qa_agent.engines.cross_surface import run_cross_surface_suite
from qa_agent.engines.report_builder import build_reports
from qa_agent.engines.uiux_a11y import run_uiux_a11y_audit
from qa_agent.engines.web_discovery import discover_project
from qa_agent.engines.web_runner import generate_reusable_scripts, run_web_suite


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2))


def cmd_doctor(_args: argparse.Namespace) -> int:
    """Check local runtimes, Playwright, Android emulator/AVDs, spellchecker, and plugin status."""
    clis = {}
    for tool in ("python", "pytest", "node", "npm", "npx", "php", "composer", "flutter", "dart", "adb", "emulator", "android", "docker"):
        clis[tool] = shutil.which(tool) is not None

    plugin_dir = Path.home() / ".gemini" / "config" / "plugins" / "qa-testing-suite"
    try:
        connected = list_connected_devices()
    except Exception:
        connected = []
    info = {
        "qaAgentVersion": __version__,
        "pythonExecutable": sys.executable,
        "playwrightPython": importlib.util.find_spec("playwright") is not None,
        "spellcheckerPython": importlib.util.find_spec("spellchecker") is not None,
        "androidAapt2": find_aapt2(),
        "androidEmulatorExe": find_emulator(),
        "androidAvds": list_avds(),
        "androidConnectedDevices": connected,
        "pluginInstalled": (plugin_dir / "plugin.json").exists(),
        "pluginDir": str(plugin_dir),
        "clis": clis,
    }
    _print_json(info)
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    res = init_project(
        workspace=Path(args.workspace),
        name=args.name,
        base_url=args.url or "",
        repo_path=args.repo,
        mobile_repo_path=args.mobile_repo,
        openapi_spec=args.openapi,
        apk_path=args.apk,
        dashboard_url=args.dashboard_url or "",
        env=args.env,
        captcha_mode=args.captcha_mode,
    )
    if args.generate_scripts:
        res["scripts"] = generate_reusable_scripts(Path(res["projectDir"]))
    _print_json(res)
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    """Run zero-token static domain & business-rule intelligence across repositories."""
    repos = [Path(r.strip()) for r in args.repo if r.strip()]
    disc_dir = (Path(args.project) / "discovery") if args.project else None
    intel = analyze_repositories(repos, discovery_dir=disc_dir)
    _print_json(
        {
            "status": "ok",
            "analyzedRepositories": intel["analyzedRepositories"],
            "entitiesCount": intel["entitiesCount"],
            "visibilityRulesCount": intel["visibilityRulesCount"],
            "crossSurfaceEntityGuidance": intel["crossSurfaceEntityGuidance"][:15],
            "markdownPath": str(disc_dir / "domain-intelligence.md") if disc_dir else None,
        }
    )
    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    """Build compact root-cause cluster `triage-digest.json` & `ai-triage-brief.md` for low-token subagent verification."""
    run_dir = Path(args.run_dir)
    digest = build_triage_digest(run_dir)
    _print_json(
        {
            "status": "ok",
            "runDir": digest["runDir"],
            "nonPassFindingsTotal": digest["nonPassFindingsTotal"],
            "uniqueRootCauseClusters": digest["uniqueRootCauseClusters"],
            "digestPath": str(run_dir / "triage-digest.json"),
            "aiTriageBriefPath": str(run_dir / "ai-triage-brief.md"),
        }
    )
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    """Build ultra-compact discovery/ai-architect-brief.md (~1.5k tokens) for high-IQ AI test design."""
    from qa_agent.core.ai_brief import build_ai_architect_brief

    project_dir = Path(args.project)
    brief = build_ai_architect_brief(project_dir)
    _print_json(
        {
            "status": "ok",
            "project": brief.get("project"),
            "briefMarkdownPath": str(project_dir / "discovery" / "ai-architect-brief.md"),
            "briefJsonPath": str(project_dir / "discovery" / "ai-architect-brief.json"),
            "userRouteTemplatesCount": len(brief.get("userRouteTemplates", [])),
            "dashboardModulesCount": len(brief.get("dashboardModules", [])),
            "entityPreconditionsCount": len(brief.get("entityPreconditions", [])),
        }
    )
    return 0


def cmd_validate_plan(args: argparse.Namespace) -> int:
    """Deterministically validate AI-authored scenarios for role mixups, preconditions, loops & schema typos (<50ms, 0 tokens)."""
    from qa_agent.core.ai_brief import validate_ai_test_plan

    res = validate_ai_test_plan(Path(args.project))
    _print_json(res)
    return 0 if res["valid"] else 1


def cmd_auth(args: argparse.Namespace) -> int:
    """Configure or capture authentication (`browser` self-sign-in, `token`/cookie/header, or `credentials` login)."""
    project_dir = Path(args.project)
    cfg = load_config(project_dir)
    surface = args.surface
    if surface == "auto":
        surface = "dashboard" if (cfg.get("dashboardUrl") and not cfg.get("baseUrl")) else "user"

    if args.mode == "status":
        _print_json({"status": "ok", "project": project_dir.name, "surfaces": get_auth_status(project_dir)})
        return 0
    if args.mode == "browser":
        res = interactive_browser_login(
            project_dir,
            surface=surface,
            login_url=args.login_url or "",
            timeout_seconds=args.timeout,
        )
        _print_json(res)
        return 0
    if args.mode == "token":
        res = configure_token_auth(
            project_dir,
            surface=surface,
            bearer_token=args.token or "",
            token_env=args.token_env or "",
            headers=args.header,
            cookies=args.cookie,
            local_storage=args.local_storage,
        )
        _print_json(res)
        return 0
    if args.mode == "credentials":
        res = login_with_credentials(
            project_dir,
            surface=surface,
            login_url=args.login_url or "",
            username=args.username or "",
            password=args.password or "",
            username_selector=args.username_selector or "",
            password_selector=args.password_selector or "",
            submit_selector=args.submit_selector or "",
            headed=args.headed,
        )
        _print_json(res)
        return 0 if res.get("authenticated") else 1
    raise ValueError(f"Unsupported auth mode: {args.mode}")


def cmd_discover(args: argparse.Namespace) -> int:
    res = discover_project(
        Path(args.project),
        max_pages=args.max_pages,
        max_depth=args.max_depth,
        repo_path=Path(args.repo) if args.repo else None,
        auth_capture=args.auth_capture,
        dashboard_auth_capture=args.dashboard_auth_capture,
        headed=args.headed,
        headless=args.headless,
        slow_mo_ms=args.slow_mo,
    )
    _print_json(
        {
            "status": "ok",
            "pagesCount": res["pagesCount"],
            "dashboardPagesCount": res.get("dashboardPagesCount", 0),
            "apiEndpointsCount": len(res["apiEndpoints"]),
            "captchasDetected": len(res["captchasDetected"]),
            "consoleErrors": len(res["consoleErrors"]),
            "openQuestionsCount": len(res.get("openQuestions", [])),
            "approvalsNeededCount": len(res.get("approvalsNeeded", [])),
            "openQuestions": res.get("openQuestions", []),
            "approvalsNeeded": res.get("approvalsNeeded", []),
            "repository": res.get("repository"),
            "apk": res.get("apk"),
            "summaryPath": str(Path(args.project) / "discovery" / "discovery-summary.md"),
            "aiArchitectBriefPath": str(Path(args.project) / "discovery" / "ai-architect-brief.md"),
        }
    )
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    """Synthesize Project Understanding, Multi-Phase QA Roadmap, Test Plan, and initial PENDING_APPROVAL gate."""
    res = synthesize_blackbox_plan(Path(args.project), overwrite=not args.keep_existing)
    _print_json(res)
    return 0


def cmd_plan_status(args: argparse.Namespace) -> int:
    """Inspect or update QA Roadmap & Test Plan governance (Accept, Edit, Decline, record answers)."""
    project_dir = Path(args.project)
    answers: dict[str, str] = {}
    for item in args.answer or []:
        if "=" in item:
            k, v = item.split("=", 1)
            answers[k.strip()] = v.strip()

    allow_writes: bool | None = True if args.enable_writes else (False if args.disable_writes else None)
    domains = [d.strip() for d in args.domains.split(",") if d.strip()] if args.domains else None

    if args.record_edit or allow_writes is not None or domains or args.exclude_pattern or (answers and not args.approve):
        if allow_writes is not None:
            cfg = load_config(project_dir)
            cfg.setdefault("safety", {})["allowWrites"] = allow_writes
            (project_dir / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            sc_p = project_dir / "plans" / "scenarios.json"
            is_ai_curated = False
            if sc_p.exists():
                try:
                    is_ai_curated = json.loads(sc_p.read_text(encoding="utf-8")).get("autoSynthesized") is False
                except Exception:
                    is_ai_curated = False
            synthesize_blackbox_plan(project_dir, overwrite=not is_ai_curated)
        apply_plan_edits(
            project_dir,
            summary=args.record_edit or args.notes or "Plan updated via plan-status",
            exclude_pattern=args.exclude_pattern,
            domains=domains,
            allow_writes=allow_writes,
            answers=answers or None,
        )

    if args.decline:
        decline_plan(project_dir, notes=args.notes)
    elif args.approve:
        approve_plan(project_dir, notes=args.notes, answers=answers or None)

    report = get_plan_status(project_dir)
    _print_json(report)
    return 0


def cmd_copy(args: argparse.Namespace) -> int:
    """Audit visible text across discovered web pages and mobile screens for spelling, placeholders, and i18n leaks."""
    project_dir = Path(args.project)
    run_dir = Path(args.run_dir) if args.run_dir else create_run_dir(project_dir)
    res = run_copy_audit_on_project(project_dir, run_dir=run_dir)
    _print_json({"runDir": str(run_dir), "summary": res["summary"], "meta": res.get("meta")})
    return 1 if res["summary"]["statuses"]["FAIL"] > 0 else 0


def cmd_apk(args: argparse.Namespace) -> int:
    """Zero-code Android APK testing: inspect, auto-boot emulator, install, crawl screens, audit UI/UX & spelling."""
    apk = Path(args.apk).resolve()
    if args.inspect_only:
        _print_json(inspect_apk(apk))
        return 0
    if args.project:
        project_dir = Path(args.project)
        if not args.auto_approve and (project_dir / "plans" / "plan-approval.json").exists():
            approved, status_rep = check_plan_approved(project_dir)
            if not approved:
                _print_json(
                    {
                        "status": "PLAN_APPROVAL_REQUIRED",
                        "planStatus": status_rep["status"],
                        "message": "Execution locked: approve the QA Roadmap & Test Plan first (`qa-agent plan-status --project ... --approve`) or pass `--auto-approve`.",
                        "planSummary": status_rep,
                    }
                )
                return 3
    else:
        slug = slugify(apk.stem)
        init_res = init_project(workspace=Path(args.workspace), name=slug, apk_path=str(apk))
        project_dir = Path(init_res["projectDir"])

    run_dir = Path(args.run_dir) if args.run_dir else create_run_dir(project_dir)
    res = run_android_apk_suite(
        project_dir,
        apk,
        run_dir=run_dir,
        max_screens=args.max_screens,
        avd_name=args.avd,
        allow_physical=args.allow_physical,
    )
    reports = None
    if not args.no_report:
        reports = build_reports(run_dir, project_name=project_dir.name, render_pdf=not args.no_pdf)["files"]
    _print_json(
        {
            "projectDir": str(project_dir),
            "runDir": str(run_dir),
            "summary": res["summary"],
            "meta": res.get("meta"),
            "reports": reports,
        }
    )
    return 1 if res["summary"]["defectSeverities"]["CRITICAL"] > 0 else 0


def cmd_sync(args: argparse.Namespace) -> int:
    """Execute complex Dashboard & Cross-Surface (Dashboard -> User Web / Android Mobile App) scenarios."""
    project_dir = Path(args.project)
    run_dir = Path(args.run_dir) if args.run_dir else create_run_dir(project_dir)
    res = run_cross_surface_suite(
        project_dir,
        run_dir=run_dir,
        headed=args.headed,
        headless=args.headless,
        slow_mo_ms=args.slow_mo,
        allow_physical_mobile=args.allow_physical,
    )
    if not args.no_report:
        rep = build_reports(run_dir, render_pdf=not args.no_pdf)
        res["reports"] = rep["files"]
    _print_json({"runDir": str(run_dir), "summary": res["summary"], "reports": res.get("reports")})
    return 1 if res["summary"]["statuses"]["FAIL"] > 0 else 0


def cmd_web(args: argparse.Namespace) -> int:
    project_dir = Path(args.project)
    if args.generate_scripts:
        scripts = generate_reusable_scripts(project_dir)
        if args.scripts_only:
            _print_json({"status": "ok", "scripts": scripts})
            return 0
    run_dir = Path(args.run_dir) if args.run_dir else create_run_dir(project_dir)
    res = run_web_suite(
        project_dir,
        run_dir=run_dir,
        headed=args.headed,
        headless=args.headless,
        slow_mo_ms=args.slow_mo,
        dynamic_expand=not args.no_dynamic_expand,
        max_dynamic_pages=args.max_dynamic_pages,
        scenarios_override_file=Path(args.scenarios_file) if args.scenarios_file else None,
        append_results=args.append_results,
    )
    if not args.no_report:
        rep = build_reports(run_dir, render_pdf=not args.no_pdf)
        res["reports"] = rep["files"]
    _print_json(
        {
            "runDir": str(run_dir),
            "summary": res["summary"],
            "dynamicallyDiscoveredUrls": res.get("meta", {}).get("dynamicallyDiscoveredUrls", []),
            "reports": res.get("reports"),
        }
    )
    return 1 if res["summary"]["statuses"]["FAIL"] > 0 else 0


def cmd_uiux(args: argparse.Namespace) -> int:
    project_dir = Path(args.project)
    run_dir = Path(args.run_dir) if args.run_dir else create_run_dir(project_dir)
    vps = [v.strip() for v in args.viewports.split(",") if v.strip()] if args.viewports else None
    res = run_uiux_a11y_audit(
        project_dir,
        run_dir=run_dir,
        viewport_names=vps,
        max_routes=args.max_routes,
        headed=args.headed,
        headless=args.headless,
        slow_mo_ms=args.slow_mo,
    )
    if not args.no_report:
        rep = build_reports(run_dir, render_pdf=not args.no_pdf)
        res["reports"] = rep["files"]
    _print_json({"runDir": str(run_dir), "summary": res["summary"], "reports": res.get("reports")})
    return 1 if res["summary"]["defectSeverities"]["CRITICAL"] > 0 else 0


def cmd_api(args: argparse.Namespace) -> int:
    project_dir = Path(args.project)
    run_dir = Path(args.run_dir) if args.run_dir else create_run_dir(project_dir)
    spec = Path(args.spec) if args.spec else None
    res = run_api_security_suite(
        project_dir,
        run_dir=run_dir,
        spec_path=spec,
        check_security_headers=not args.skip_security_headers,
    )
    if not args.no_report:
        rep = build_reports(run_dir, render_pdf=not args.no_pdf)
        res["reports"] = rep["files"]
    _print_json({"runDir": str(run_dir), "summary": res["summary"], "reports": res.get("reports")})
    return 1 if res["summary"]["statuses"]["FAIL"] > 0 else 0


def cmd_code(args: argparse.Namespace) -> int:
    repo = Path(args.repo)
    project_dir = Path(args.project) if args.project else None
    run_dir = Path(args.run_dir) if args.run_dir else (create_run_dir(project_dir) if project_dir else None)
    if args.detect_only:
        _print_json({"repo": str(repo.resolve()), "detectedFrameworks": detect_frameworks(repo)})
        return 0
    res = run_codebase_tests(
        repo,
        project_dir=project_dir,
        run_dir=run_dir,
        framework=args.framework,
        changed_only=args.changed_only,
        target_path=args.target,
        coverage=args.coverage,
        timeout_seconds=args.timeout,
    )
    _print_json({"summary": res["summary"], "meta": res.get("meta")})
    return 1 if res["summary"]["statuses"]["FAIL"] > 0 else 0


def cmd_ai_guard(args: argparse.Namespace) -> int:
    if args.selftest:
        ok, details = run_selftest()
        _print_json(details)
        return 0 if ok else 1
    if not args.source:
        print("Provide a file path, '-', or --selftest.", file=sys.stderr)
        return 2
    try:
        if args.source == "-":
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            raw = Path(args.source).read_bytes()[: MAX_INPUT_BYTES + 1]
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError("input exceeds 1 MiB limit")
        payload = scan_to_payload(raw.decode("utf-8"), target=args.source)
    except Exception as exc:
        print(f"SCAN ERROR: {exc}", file=sys.stderr)
        return 2
    _print_json(payload)
    return 1 if payload["summary"]["statuses"]["FAIL"] > 0 else 0


def cmd_report(args: argparse.Namespace) -> int:
    rep = build_reports(Path(args.run_dir), project_name=args.name or "", render_pdf=not args.no_pdf)
    _print_json(rep)
    return 0


def cmd_apply_audits(args: argparse.Namespace) -> int:
    """Apply qa-defect-verifier & qa-rating-auditor outputs and rebuild verified HTML/PDF/MD reports."""
    run_dir = Path(args.run_dir)
    validated = apply_subagent_audits(run_dir)
    rep = build_reports(run_dir, project_name=args.name or "", render_pdf=not args.no_pdf)
    _print_json({"auditGate": validated["auditGate"], "verdict": rep["verdict"], "reports": rep["files"]})
    return 1 if rep["verdict"] == "NO-GO" else 0


def cmd_run(args: argparse.Namespace) -> int:
    """Orchestrate multi-domain testing with mandatory plan-approval governance and dynamic page expansion."""
    project_dir = Path(args.project)
    cfg = load_config(project_dir)
    platforms = cfg.get("platforms", {})

    if args.auto_approve:
        # CI / explicit auto-approve mode: auto-discover, auto-plan, and approve if needed
        if not (project_dir / "discovery" / "discovery-index.json").exists():
            discover_project(project_dir)
        sc_path = project_dir / "plans" / "scenarios.json"
        has_plan = (project_dir / "plans" / "qa-roadmap.md").exists()
        if not has_plan or (sc_path.exists() and not json.loads(sc_path.read_text(encoding="utf-8")).get("scenarios") and cfg.get("baseUrl")):
            synthesize_blackbox_plan(project_dir)
        approve_plan(project_dir, notes="Auto-approved via --auto-approve")
    else:
        approved, status_rep = check_plan_approved(project_dir)
        if not approved:
            _print_json(
                {
                    "status": "PLAN_APPROVAL_REQUIRED",
                    "planStatus": status_rep["status"],
                    "hashDriftedSinceApproval": status_rep["hashDriftedSinceApproval"],
                    "message": (
                        "Execution locked until the QA Roadmap & Test Plan is reviewed and approved by the user. "
                        "1) Run `qa-agent discover` & `qa-agent plan` if unplanned; "
                        "2) Ask any `openQuestions` / `approvalsNeeded` via `ask_question`; "
                        "3) Present `plans/qa-roadmap.md` & `plans/test-plan.md` for Accept / Edit / Decline; "
                        "4) Run `qa-agent plan-status --project <dir> --approve` once accepted (or pass `--auto-approve` for CI)."
                    ),
                    "planSummary": status_rep,
                }
            )
            return 3

    run_dir = create_run_dir(project_dir)

    if args.domains:
        domains = [d.strip().lower() for d in args.domains.split(",") if d.strip()]
    else:
        domains = []
        if platforms.get("web", {}).get("enabled"):
            domains.extend(["web", "uiux"])
        cross_file = project_dir / "plans" / "cross-surface-scenarios.json"
        has_cross = cross_file.exists() and bool(json.loads(cross_file.read_text(encoding="utf-8")).get("scenarios"))
        if platforms.get("dashboard", {}).get("enabled") or cfg.get("dashboardUrl") or has_cross:
            domains.append("sync")
        if platforms.get("android", {}).get("enabled") and cfg.get("apkPath"):
            domains.append("mobile")
        if platforms.get("api", {}).get("enabled"):
            domains.append("api")
        if platforms.get("codebase", {}).get("enabled") and cfg.get("repoPath"):
            domains.append("code")
        if platforms.get("aiSystem", {}).get("enabled"):
            domains.append("ai")

    results: dict[str, Any] = {}
    newly_discovered_urls: list[str] = []

    if "web" in domains and cfg.get("baseUrl"):
        web_out = run_web_suite(
            project_dir,
            run_dir=run_dir,
            headed=args.headed,
            headless=args.headless,
            slow_mo_ms=args.slow_mo,
            dynamic_expand=True,
            max_dynamic_pages=int(cfg.get("discovery", {}).get("maxDynamicPages", 20)),
            run_copy_on_dynamic=("uiux" not in domains and "a11y" not in domains),
        )
        results["web"] = web_out["summary"]
        newly_discovered_urls = list(web_out.get("meta", {}).get("dynamicallyDiscoveredUrls", []))
        dynamic_wave_brief = str(web_out.get("meta", {}).get("dynamicWaveBriefPath", ""))
    else:
        dynamic_wave_brief = ""

    if ("sync" in domains or "dashboard" in domains) and (cfg.get("dashboardUrl") or cfg.get("baseUrl")):
        results["sync"] = run_cross_surface_suite(
            project_dir,
            run_dir=run_dir,
            headed=args.headed,
            headless=args.headless,
            slow_mo_ms=args.slow_mo,
        )["summary"]

    if ("uiux" in domains or "a11y" in domains) and (cfg.get("baseUrl") or cfg.get("dashboardUrl")):
        # Automatically audit ALL originally discovered, dashboard, AND dynamically uncovered pages!
        dash_urls: list[str] = []
        disc_idx_file = project_dir / "discovery" / "discovery-index.json"
        if disc_idx_file.exists():
            dash_urls = [p["url"] for p in json.loads(disc_idx_file.read_text(encoding="utf-8")).get("dashboardPages", []) if p.get("url")]
        results["uiux"] = run_uiux_a11y_audit(
            project_dir,
            run_dir=run_dir,
            extra_urls=[*dash_urls, *newly_discovered_urls],
            max_routes=35,
            headed=args.headed,
            headless=args.headless,
            slow_mo_ms=args.slow_mo,
        )["summary"]

    if "mobile" in domains and cfg.get("apkPath"):
        mob_cfg = platforms.get("android", {})
        results["mobile"] = run_android_apk_suite(
            project_dir,
            Path(cfg["apkPath"]),
            run_dir=run_dir,
            max_screens=int(mob_cfg.get("maxScreens", 12)),
            avd_name=mob_cfg.get("avd"),
        )["summary"]

    if "api" in domains and (cfg.get("baseUrl") or cfg.get("openapiSpec")):
        results["api"] = run_api_security_suite(project_dir, run_dir=run_dir)["summary"]

    if "code" in domains and cfg.get("repoPath"):
        results["code"] = run_codebase_tests(Path(cfg["repoPath"]), project_dir=project_dir, run_dir=run_dir)["summary"]

    if "ai" in domains:
        results["ai"] = scan_project_snapshots(project_dir, run_dir=run_dir)["summary"]

    generate_reusable_scripts(project_dir)
    report_out = build_reports(run_dir, project_name=cfg.get("project", ""), render_pdf=not args.no_pdf)
    _print_json(
        {
            "project": cfg.get("project"),
            "runDir": str(run_dir),
            "domainsExecuted": list(results.keys()),
            "dynamicallyDiscoveredUrls": newly_discovered_urls,
            "dynamicWaveBriefPath": dynamic_wave_brief,
            "verdict": report_out["verdict"],
            "domainSummaries": results,
            "reports": report_out["files"],
        }
    )
    return 1 if report_out["verdict"] == "NO-GO" else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa-agent",
        description="Unified zero-code black-box & codebase QA engine for Antigravity qa-testing-suite.",
    )
    parser.add_argument("--version", action="version", version=f"qa-agent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check local runtimes, Playwright, Android emulator/AVDs, and plugin status")
    p_doc.set_defaults(func=cmd_doctor)

    p_init = sub.add_parser("init", help="Initialize an isolated QA project workspace")
    p_init.add_argument("--workspace", default=".", help="Workspace root directory")
    p_init.add_argument("--name", required=True, help="Project name or slug")
    p_init.add_argument("--url", default="", help="Target end-user Website base URL")
    p_init.add_argument("--dashboard-url", default="", help="Optional Admin/Merchant Dashboard URL for complex dashboard & cross-surface sync testing")
    p_init.add_argument("--apk", default=None, help="Target Android APK path (zero-code black-box mobile)")
    p_init.add_argument("--repo", default=None, help="Optional backend/web local repository path")
    p_init.add_argument("--mobile-repo", default=None, help="Optional mobile app local repository path (e.g. Flutter/React-Native)")
    p_init.add_argument("--openapi", default=None, help="Optional OpenAPI JSON/YAML spec path")
    p_init.add_argument("--env", default="staging", help="Target environment (local|staging|prod)")
    p_init.add_argument("--captcha-mode", default="passive-verify", choices=["passive-verify", "staging-test-key", "hitl-pause"])
    p_init.add_argument("--generate-scripts", action="store_true", help="Also generate reusable runner scripts")
    p_init.set_defaults(func=cmd_init)

    p_auth = sub.add_parser("auth", help="Authenticate User or Dashboard surface (self sign-in browser, token/cookie, or credentials)")
    p_auth.add_argument("--project", required=True, help="Path to qa-projects/<slug>")
    p_auth.add_argument("--surface", default="auto", choices=["auto", "user", "dashboard"], help="Target surface (user or dashboard)")
    p_auth.add_argument("--mode", default="status", choices=["status", "browser", "token", "credentials"], help="Authentication method")
    p_auth.add_argument("--login-url", default="", help="Optional explicit login URL override")
    p_auth.add_argument("--token", default="", help="Bearer token value (for --mode token)")
    p_auth.add_argument("--token-env", default="", help="Environment variable holding Bearer token, e.g. QA_DASHBOARD_TOKEN")
    p_auth.add_argument("--header", action="append", default=None, help="Custom auth header KEY=VALUE (repeatable)")
    p_auth.add_argument("--cookie", action="append", default=None, help="Session cookie NAME=VALUE (repeatable)")
    p_auth.add_argument("--local-storage", action="append", default=None, help="localStorage token KEY=VALUE (repeatable)")
    p_auth.add_argument("--username", default="", help="Login email/username or ${ENV_VAR} (for --mode credentials)")
    p_auth.add_argument("--password", default="", help="Login password or ${ENV_VAR} (for --mode credentials)")
    p_auth.add_argument("--username-selector", default="", help="Optional CSS selector for username field")
    p_auth.add_argument("--password-selector", default="", help="Optional CSS selector for password field")
    p_auth.add_argument("--submit-selector", default="", help="Optional CSS selector for login submit button")
    p_auth.add_argument("--timeout", type=int, default=180, help="Max seconds to wait for browser self-sign-in (default 180)")
    p_auth.add_argument("--headed", action="store_true", help="Show browser during automated credentials login")
    p_auth.set_defaults(func=cmd_auth)

    p_disc = sub.add_parser("discover", help="Discover routes, UI snapshots, text, APIs, CAPTCHAs, and repo stack")
    p_disc.add_argument("--project", required=True, help="Path to qa-projects/<slug>")
    p_disc.add_argument("--max-pages", type=int, default=None)
    p_disc.add_argument("--max-depth", type=int, default=None)
    p_disc.add_argument("--repo", default=None)
    p_disc.add_argument("--auth-capture", action="store_true", help="Open headed browser to capture customer auth-state.json")
    p_disc.add_argument("--dashboard-auth-capture", action="store_true", help="Open headed browser to capture admin/operator auth-dashboard.json")
    p_disc.add_argument("--headed", action="store_true", help="Force visible Google Chrome with Live QA HUD (default in interactive mode)")
    p_disc.add_argument("--headless", action="store_true", help="Run silently in background without opening a browser window")
    p_disc.add_argument("--slow-mo", type=int, default=None, help="Action pacing in ms for visible Watch Mode (default 350)")
    p_disc.set_defaults(func=cmd_discover)

    p_plan = sub.add_parser("plan", help="Synthesize Project Understanding, Multi-Phase QA Roadmap & Test Plan")
    p_plan.add_argument("--project", required=True, help="Path to qa-projects/<slug>")
    p_plan.add_argument("--keep-existing", action="store_true")
    p_plan.set_defaults(func=cmd_plan)

    p_pstat = sub.add_parser("plan-status", help="Inspect, Approve, Edit, or Decline the QA Roadmap & Test Plan")
    p_pstat.add_argument("--project", required=True, help="Path to qa-projects/<slug>")
    p_pstat.add_argument("--approve", action="store_true", help="Mark the current QA Roadmap & Test Plan as APPROVED")
    p_pstat.add_argument("--decline", action="store_true", help="Mark the current QA Roadmap & Test Plan as DECLINED")
    p_pstat.add_argument("--record-edit", default="", help="Summary of user-requested edits applied to the plan")
    p_pstat.add_argument("--exclude-pattern", default=None, help="Regex of routes/scenarios to exclude from plan")
    p_pstat.add_argument("--domains", default="", help="Update active domains in config (e.g. web,uiux,api,code)")
    p_pstat.add_argument("--enable-writes", action="store_true", help="Approve synthetic form write submissions")
    p_pstat.add_argument("--disable-writes", action="store_true", help="Enforce read-only / non-submitting form checks")
    p_pstat.add_argument("--answer", action="append", default=None, help="Record answer KEY=VALUE for openQuestions/approvalsNeeded")
    p_pstat.add_argument("--notes", default="", help="Approval, edit, or decline notes")
    p_pstat.set_defaults(func=cmd_plan_status)

    p_copy = sub.add_parser("copy", help="Audit visible text for spelling, placeholders, and untranslated i18n keys")
    p_copy.add_argument("--project", required=True, help="Path to qa-projects/<slug>")
    p_copy.add_argument("--run-dir", default=None)
    p_copy.set_defaults(func=cmd_copy)

    p_apk = sub.add_parser("apk", help="Test an Android APK on emulator (auto-boot, install, crawl screens, UI/UX & spelling)")
    p_apk.add_argument("--apk", required=True, help="Path to .apk file")
    p_apk.add_argument("--workspace", default=".", help="Workspace root if --project is not given")
    p_apk.add_argument("--project", default=None, help="Existing QA project dir")
    p_apk.add_argument("--run-dir", default=None)
    p_apk.add_argument("--avd", default=None, help="Specific Android Emulator AVD name")
    p_apk.add_argument("--max-screens", type=int, default=12, help="Max unique screens to explore dynamically")
    p_apk.add_argument("--allow-physical", action="store_true", help="Explicitly allow running on a connected physical Android device")
    p_apk.add_argument("--auto-approve", action="store_true", help="Bypass pending project plan approval check (for CI)")
    p_apk.add_argument("--inspect-only", action="store_true", help="Only inspect APK manifest/metadata without launching")
    p_apk.add_argument("--no-report", action="store_true")
    p_apk.add_argument("--no-pdf", action="store_true")
    p_apk.set_defaults(func=cmd_apk)

    p_run = sub.add_parser("run", help="Run unified multi-domain QA suite (requires approved plan or --auto-approve)")
    p_run.add_argument("--project", required=True, help="Path to qa-projects/<slug>")
    p_run.add_argument("--domains", default="", help="Comma-separated subset: web,sync,uiux,mobile,api,code,ai")
    p_run.add_argument("--headed", action="store_true", help="Force visible Google Chrome with Live QA HUD (default in interactive mode)")
    p_run.add_argument("--headless", action="store_true", help="Run silently in background without opening browser windows")
    p_run.add_argument("--slow-mo", type=int, default=None, help="Action pacing in ms for visible Watch Mode (default 350)")
    p_run.add_argument("--auto-approve", action="store_true", help="Auto-plan and auto-approve without interactive gate (for CI)")
    p_run.add_argument("--no-pdf", action="store_true", help="Skip PDF rendering")
    p_run.set_defaults(func=cmd_run)

    p_sync = sub.add_parser("sync", help="Run complex Dashboard & Cross-Surface (Dashboard -> User Web / Mobile App) propagation tests")
    p_sync.add_argument("--project", required=True)
    p_sync.add_argument("--run-dir", default=None)
    p_sync.add_argument("--headed", action="store_true", help="Force visible Google Chrome with Live QA HUD")
    p_sync.add_argument("--headless", action="store_true", help="Run silently in background")
    p_sync.add_argument("--slow-mo", type=int, default=None, help="Action pacing in ms for visible Watch Mode (default 350)")
    p_sync.add_argument("--allow-physical", action="store_true", help="Allow mobile verification on physical Android device")
    p_sync.add_argument("--no-report", action="store_true")
    p_sync.add_argument("--no-pdf", action="store_true")
    p_sync.set_defaults(func=cmd_sync)

    p_web = sub.add_parser("web", help="Run Playwright functional E2E, visual baselines & dynamic page expansion")
    p_web.add_argument("--project", required=True)
    p_web.add_argument("--run-dir", default=None)
    p_web.add_argument("--headed", action="store_true", help="Force visible Google Chrome with Live QA HUD")
    p_web.add_argument("--headless", action="store_true", help="Run silently in background")
    p_web.add_argument("--slow-mo", type=int, default=None, help="Action pacing in ms for visible Watch Mode (default 350)")
    p_web.add_argument("--no-dynamic-expand", action="store_true")
    p_web.add_argument("--max-dynamic-pages", type=int, default=20)
    p_web.add_argument("--scenarios-file", default="", help="Optional Wave-2 override scenarios JSON file")
    p_web.add_argument("--append-results", action="store_true", help="Append findings into existing run-dir/web-results.json")
    p_web.add_argument("--generate-scripts", action="store_true")
    p_web.add_argument("--scripts-only", action="store_true")
    p_web.add_argument("--no-report", action="store_true")
    p_web.add_argument("--no-pdf", action="store_true")
    p_web.set_defaults(func=cmd_web)

    p_ui = sub.add_parser("uiux", help="Run multi-viewport expert UI/UX, copy/spelling & WCAG 2.2 AA audit")
    p_ui.add_argument("--project", required=True)
    p_ui.add_argument("--run-dir", default=None)
    p_ui.add_argument("--viewports", default="", help="Comma-separated: desktop,tablet,mobile")
    p_ui.add_argument("--max-routes", type=int, default=12)
    p_ui.add_argument("--headed", action="store_true", help="Force visible Google Chrome with Live QA HUD")
    p_ui.add_argument("--headless", action="store_true", help="Run silently in background")
    p_ui.add_argument("--slow-mo", type=int, default=None, help="Action pacing in ms for visible Watch Mode")
    p_ui.add_argument("--no-report", action="store_true")
    p_ui.add_argument("--no-pdf", action="store_true")
    p_ui.set_defaults(func=cmd_uiux)

    p_api = sub.add_parser("api", help="Run API contract, OWASP security headers, and AuthZ boundary checks")
    p_api.add_argument("--project", required=True)
    p_api.add_argument("--run-dir", default=None)
    p_api.add_argument("--spec", default=None, help="Optional OpenAPI JSON spec path")
    p_api.add_argument("--skip-security-headers", action="store_true")
    p_api.add_argument("--no-report", action="store_true")
    p_api.add_argument("--no-pdf", action="store_true")
    p_api.set_defaults(func=cmd_api)

    p_code = sub.add_parser("code", help="Auto-detect and run local repo unit/feature tests")
    p_code.add_argument("--repo", default=".", help="Repository path")
    p_code.add_argument("--project", default=None, help="Optional QA project dir for saving run outputs")
    p_code.add_argument("--run-dir", default=None)
    p_code.add_argument("--framework", default="auto", choices=["auto", "pytest", "vitest", "jest", "pest", "phpunit", "flutter"])
    p_code.add_argument("--changed-only", action="store_true", help="Run only git-changed test files")
    p_code.add_argument("--target", default=None, help="Specific test file or path")
    p_code.add_argument("--coverage", action="store_true")
    p_code.add_argument("--timeout", type=int, default=300, help="Subprocess timeout in seconds (default 300)")
    p_code.add_argument("--detect-only", action="store_true")
    p_code.set_defaults(func=cmd_code)

    p_ai = sub.add_parser("ai-guard", help="Scan untrusted text/logs/pages for OWASP LLM01 prompt-injection markers")
    p_ai.add_argument("source", nargs="?", help="File path or '-' for stdin")
    p_ai.add_argument("--selftest", action="store_true", help="Run built-in detector self-test")
    p_ai.set_defaults(func=cmd_ai_guard)

    p_anl = sub.add_parser("analyze", help="Run zero-token static codebase domain, entity & visibility-precondition analysis")
    p_anl.add_argument("--repo", action="append", required=True, help="Repository path (repeatable for backend + mobile repos)")
    p_anl.add_argument("--project", default=None, help="Optional QA project dir to write discovery/domain-intelligence.md")
    p_anl.set_defaults(func=cmd_analyze)

    p_dig = sub.add_parser("digest", help="Cluster raw findings into triage-digest.json & ultra-compact ai-triage-brief.md")
    p_dig.add_argument("--run-dir", required=True, help="Path to runs/<run-id>")
    p_dig.set_defaults(func=cmd_digest)

    p_brf = sub.add_parser("brief", help="Generate ultra-compact discovery/ai-architect-brief.md (~1.5k tokens) for AI test design")
    p_brf.add_argument("--project", required=True, help="Path to qa-projects/<slug>")
    p_brf.set_defaults(func=cmd_brief)

    p_val = sub.add_parser("validate-plan", help="Validate AI-authored scenarios for role mixups, preconditions, loops & schema typos")
    p_val.add_argument("--project", required=True, help="Path to qa-projects/<slug>")
    p_val.set_defaults(func=cmd_validate_plan)

    p_rep = sub.add_parser("report", help="Generate HTML/PDF and Markdown reports from an existing run directory")
    p_rep.add_argument("--run-dir", required=True)
    p_rep.add_argument("--name", default="")
    p_rep.add_argument("--no-pdf", action="store_true")
    p_rep.set_defaults(func=cmd_report)

    p_aud = sub.add_parser("apply-audits", help="Apply qa-defect-verifier & qa-rating-auditor audits and rebuild verified reports")
    p_aud.add_argument("--run-dir", required=True)
    p_aud.add_argument("--name", default="")
    p_aud.add_argument("--no-pdf", action="store_true")
    p_aud.set_defaults(func=cmd_apply_audits)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
