"""End-to-end tests for Priority 0 Interactive AI QA Architect Workflow:
Project Understanding, Open Questions & Approvals Detection, Multi-Phase QA Roadmap,
and Mandatory Accept / Edit / Decline Plan Governance Gate.
"""

from __future__ import annotations

import json
from pathlib import Path

from qa_agent.cli import main
from qa_agent.core.plan_gate import get_plan_status
from qa_agent.core.project import init_project
from qa_agent.engines.auto_planner import synthesize_blackbox_plan
from qa_agent.engines.web_discovery import discover_project, scan_repository


def test_deep_repo_scan_detects_readme_auth_and_untested_modules(tmp_path: Path) -> None:
    repo = tmp_path / "saas-app"
    (repo / "controllers").mkdir(parents=True)
    (repo / "models").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "README.md").write_text(
        "# Acme Billing Cloud\n\nMulti-tenant subscription & invoicing platform for B2B SaaS teams.\n\n## Architecture\nFastAPI + React.\n",
        encoding="utf-8",
    )
    (repo / "pyproject.toml").write_text("[project]\nname = 'acme'\n", encoding="utf-8")
    (repo / "controllers" / "auth_controller.py").write_text("def login(): pass\n", encoding="utf-8")
    (repo / "controllers" / "billing_service.py").write_text("def charge(): pass\n", encoding="utf-8")
    (repo / "models" / "invoice.py").write_text("class Invoice: pass\n", encoding="utf-8")
    (repo / "tests" / "test_auth.py").write_text("def test_login(): assert True\n", encoding="utf-8")

    info = scan_repository(repo)
    assert info["readme"]["title"] == "Acme Billing Cloud"
    assert "Multi-tenant subscription" in info["readme"]["summary"]
    assert any("billing_service.py" in m for m in info["untestedModules"])
    assert not any("auth_controller.py" in m for m in info["untestedModules"])
    assert any("auth_controller.py" in sig for sig in info["authSignals"])


def test_questions_approvals_roadmap_and_xhr_api_seeding(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "controllers").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "README.md").write_text("# ShopFlow\n\nModern checkout platform.\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[project]\nname = 'shopflow'\n", encoding="utf-8")
    (repo / "controllers" / "orders_controller.py").write_text("def create(): pass\n", encoding="utf-8")
    (repo / "tests" / "test_smoke.py").write_text("def test_ok(): assert True\n", encoding="utf-8")

    res = init_project(tmp_path, name="shopflow", base_url="https://staging.shopflow.example", repo_path=str(repo), env="staging")
    pdir = Path(res["projectDir"])

    # Seed realistic discovery artifacts (login + checkout form + SPA standalone input + XHR GET endpoint)
    snap = {
        "url": "https://staging.shopflow.example/login",
        "path": "/login",
        "status": 200,
        "title": "Sign In — ShopFlow",
        "headings": [{"tag": "h1", "text": "Sign in to ShopFlow"}],
        "forms": [
            {
                "index": 0,
                "method": "POST",
                "submitText": "Sign In & Checkout",
                "fields": [
                    {"tag": "input", "type": "email", "name": "email", "label": "Email", "required": True},
                    {"tag": "input", "type": "password", "name": "password", "label": "Password", "required": True},
                ],
            }
        ],
        "standaloneInputs": [
            {"tag": "input", "type": "search", "name": "global_q", "label": "Quick Search", "required": False, "testid": "quick-search"}
        ],
        "buttons": [{"text": "Preview Catalog", "type": "button"}],
        "captchas": [{"provider": "Cloudflare Turnstile"}],
    }
    snap_rel = "discovery/ui-snapshots/login.json"
    (pdir / snap_rel).write_text(json.dumps(snap, indent=2), encoding="utf-8")

    repo_scan = scan_repository(repo)
    from qa_agent.engines.web_discovery import detect_questions_and_approvals

    pages = [{"url": snap["url"], "path": "/login", "status": 200, "forms": 1, "standaloneInputs": 1, "buttons": 1, "snapshot": snap_rel}]
    oqs, apps = detect_questions_and_approvals(
        cfg=json.loads((pdir / "config.json").read_text(encoding="utf-8")),
        project_dir=pdir,
        pages_discovered=pages,
        snapshots=[snap],
        api_endpoints={"GET /api/v1/products", "POST /api/v1/orders"},
        captchas_detected=[{"url": snap["url"], "provider": "Cloudflare Turnstile"}],
        repo_info=repo_scan,
        apk_info=None,
    )
    oq_ids = {q["id"] for q in oqs}
    app_ids = {a["id"] for a in apps}
    assert "QUESTION-AUTH" in oq_ids
    assert "QUESTION-ROLES" in oq_ids
    assert "QUESTION-CAPTCHA" in oq_ids
    assert "QUESTION-CODE-GAPS" in oq_ids
    assert "APPROVAL-WRITES" in app_ids
    assert "APPROVAL-SIDE-EFFECTS" in app_ids

    disc_index = {
        "schemaVersion": 3,
        "project": "shopflow",
        "baseUrl": "https://staging.shopflow.example",
        "pagesCount": 1,
        "pages": pages,
        "apiEndpoints": ["GET /api/v1/products", "POST /api/v1/orders"],
        "captchasDetected": [{"url": snap["url"], "provider": "Cloudflare Turnstile"}],
        "consoleErrors": [],
        "repository": repo_scan,
        "openQuestions": oqs,
        "approvalsNeeded": apps,
    }
    (pdir / "discovery" / "discovery-index.json").write_text(json.dumps(disc_index, indent=2), encoding="utf-8")

    plan_out = synthesize_blackbox_plan(pdir)
    assert plan_out["planStatus"] == "PENDING_APPROVAL"
    assert Path(plan_out["projectUnderstandingPath"]).exists()
    assert Path(plan_out["roadmapPath"]).exists()
    assert Path(plan_out["testPlanPath"]).exists()
    assert plan_out["phasesCount"] >= 4

    # Verify SPA standalone input scenario and XHR GET API scenario were synthesized
    web_scs = json.loads((pdir / "plans" / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    assert any(s["id"].startswith("AUTO-SPA-INPUT-") for s in web_scs)

    api_scs = json.loads((pdir / "plans" / "api-scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    assert any(s["path"] == "/api/v1/products" for s in api_scs)
    assert not any(s["path"] == "/api/v1/orders" for s in api_scs)  # POST never auto-seeded as unsafe read check


def test_cli_plan_governance_blocks_unapproved_supports_edits_decline_approve_and_drift(
    tmp_path: Path, fixture_server: str, capsys
) -> None:
    info = init_project(tmp_path, name="gov-demo", base_url=fixture_server, env="staging")
    pdir = Path(info["projectDir"])

    # 1. Discover & synthesize plan -> status starts PENDING_APPROVAL
    discover_project(pdir, max_pages=6)
    assert main(["plan", "--project", str(pdir)]) == 0
    capsys.readouterr()

    # 2. `qa-agent run` MUST block with exit code 3 before approval
    rc_blocked = main(["run", "--project", str(pdir), "--no-pdf"])
    assert rc_blocked == 3
    blocked_out = json.loads(capsys.readouterr().out)
    assert blocked_out["status"] == "PLAN_APPROVAL_REQUIRED"
    assert blocked_out["planStatus"] == "PENDING_APPROVAL"

    # 3. User requests edits (exclude /defects route + record answer) -> status becomes EDITED, still locked
    rc_edit = main(
        [
            "plan-status",
            "--project",
            str(pdir),
            "--record-edit",
            "User requested skipping /defects route and read-only staging",
            "--exclude-pattern",
            "/defects",
            "--answer",
            "APPROVAL-WRITES=read_only",
        ]
    )
    assert rc_edit == 0
    edit_out = json.loads(capsys.readouterr().out)
    assert edit_out["status"] == "EDITED"
    assert edit_out["answeredQuestions"]["APPROVAL-WRITES"] == "read_only"
    assert len(edit_out["editHistory"]) == 1

    # Confirm /defects was actually removed from scenarios.json
    remaining = json.loads((pdir / "plans" / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    assert not any("/defects" in s.get("module", "") for s in remaining)
    assert main(["run", "--project", str(pdir), "--no-pdf"]) == 3
    capsys.readouterr()

    # 4. User declines -> status becomes DECLINED, `run` remains locked
    assert main(["plan-status", "--project", str(pdir), "--decline", "--notes", "Wait for staging deploy"]) == 0
    dec_out = json.loads(capsys.readouterr().out)
    assert dec_out["status"] == "DECLINED"
    assert "`DECLINED`" in (pdir / "plans" / "qa-roadmap.md").read_text(encoding="utf-8")
    assert main(["run", "--project", str(pdir), "--no-pdf"]) == 3
    capsys.readouterr()

    # 5. User accepts -> status becomes APPROVED, `run` unlocks and executes!
    assert main(["plan-status", "--project", str(pdir), "--approve", "--notes", "Approved by QA Lead"]) == 0
    app_out = json.loads(capsys.readouterr().out)
    assert app_out["status"] == "APPROVED"
    assert app_out["approved"] is True
    assert "`APPROVED`" in (pdir / "plans" / "qa-roadmap.md").read_text(encoding="utf-8")

    rc_run = main(["run", "--project", str(pdir), "--domains", "api", "--no-pdf"])
    run_out = json.loads(capsys.readouterr().out)
    assert rc_run in (0, 1)  # Executed (not exit code 3!)
    assert "api" in run_out["domainsExecuted"]

    # 6. Modifying scenarios.json after approval triggers hash drift -> automatically re-locks `run`!
    sc_file = pdir / "plans" / "scenarios.json"
    sc_data = json.loads(sc_file.read_text(encoding="utf-8"))
    sc_data["scenarios"].append({"id": "CUSTOM-999", "title": "Unapproved edit", "steps": []})
    sc_file.write_text(json.dumps(sc_data, indent=2), encoding="utf-8")

    drifted = get_plan_status(pdir)
    assert drifted["hashDriftedSinceApproval"] is True
    assert drifted["status"] == "EDITED"
    assert drifted["approved"] is False
    assert main(["run", "--project", str(pdir), "--domains", "api", "--no-pdf"]) == 3
    capsys.readouterr()
