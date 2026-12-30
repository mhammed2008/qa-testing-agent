"""Regression tests covering critical/high defects fixed across all qa-agent engines."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from qa_agent.core.models import Finding, make_engine_payload, summarize_findings
from qa_agent.core.project import create_run_dir, init_project
from qa_agent.engines.ai_safety import run_selftest, scan_text
from qa_agent.engines.android_apk import ensure_android_device
from qa_agent.engines.api_security import run_api_security_suite
from qa_agent.engines.audit_gate import apply_subagent_audits
from qa_agent.engines.auto_planner import synthesize_blackbox_plan
from qa_agent.engines.codebase_runner import run_codebase_tests
from qa_agent.engines.copy_spelling import analyze_text_blocks
from qa_agent.engines.web_discovery import _normalize_crawl_url


def test_ai_safety_no_false_positives_on_normal_ui_copy() -> None:
    benign_samples = [
        "Forgot password? We will send your password reset link.",
        "Reveal password",
        "Copy your wallet address below",
        "Add the key to your .env file",
    ]
    for sample in benign_samples:
        hits = scan_text(sample)
        assert hits == [], f"Unexpected AI guard hit on benign UI text {sample!r}: {hits}"

    ok, details = run_selftest()
    assert ok is True, details


def test_copy_spelling_no_false_positives_on_domains_prose_and_valid_doubles() -> None:
    benign = [
        "Visit app.example.com today",
        "This behavior is undefined in older browsers",
        "He said that that was fine",
    ]
    hits = analyze_text_blocks(benign, target="https://example.com")
    assert hits == [], f"Unexpected copy hits: {hits}"

    # Real leaks must still be detected
    real = ["Welcome, undefined! auth.login.submit"]
    real_hits = analyze_text_blocks(real, target="https://example.com", id_prefix="UIUX-COPY")
    assert len(real_hits) == 2
    assert all(h.id.startswith("UIUX-COPY-") for h in real_hits)


def test_verdict_and_pass_rate_exclude_blocked_critical_from_nogo() -> None:
    findings = [
        Finding(id="T-1", domain="web", engine="web", title="ok", severity="HIGH", status="PASS").to_dict(),
        Finding(id="T-2", domain="web", engine="web", title="captcha", severity="CRITICAL", status="BLOCKED").to_dict(),
        Finding(id="T-3", domain="web", engine="web", title="skipped", severity="INFO", status="SKIPPED").to_dict(),
    ]
    summary = summarize_findings(findings)
    assert summary["verdict"] == "CONDITIONAL"
    assert summary["defectSeverities"]["CRITICAL"] == 0
    assert summary["executed"] == 2
    assert summary["passRate"] == 50.0


def test_audit_gate_disambiguates_colliding_ids_by_source_file(tmp_path: Path) -> None:
    run_dir = tmp_path / "run-collision"
    run_dir.mkdir(parents=True)
    web = make_engine_payload(
        engine="web_runner",
        domain="web",
        target="http://localhost",
        findings=[Finding(id="COPY-001", domain="uiux", engine="copy_spelling", title="Real bug", severity="HIGH", status="FAIL").to_dict()],
    )
    copy = make_engine_payload(
        engine="copy_spelling",
        domain="uiux",
        target="http://localhost",
        findings=[Finding(id="COPY-001", domain="uiux", engine="copy_spelling", title="Brand false positive", severity="WARNING", status="FAIL").to_dict()],
    )
    (run_dir / "web-results.json").write_text(json.dumps(web), encoding="utf-8")
    (run_dir / "copy-results.json").write_text(json.dumps(copy), encoding="utf-8")
    (run_dir / "verification-audit.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "decisions": [
                    {"id": "COPY-001", "sourceFile": "copy-results.json", "verificationStatus": "FALSE_POSITIVE", "reason": "Brand name"},
                    {"id": "COPY-001", "sourceFile": "web-results.json", "verificationStatus": "CONFIRMED", "reason": "Real defect"},
                ],
            }
        ),
        encoding="utf-8",
    )

    validated = apply_subagent_audits(run_dir)
    assert validated["auditGate"]["confirmedDefects"] == 1
    assert validated["auditGate"]["falsePositivesFiltered"] == 1
    assert len(validated["findings"]) == 1
    assert validated["findings"][0]["title"] == "Real bug"


def test_android_refuses_physical_device_without_flag() -> None:
    with (
        patch("qa_agent.engines.android_apk.list_connected_devices", return_value=["R58M123456A"]),
        patch("qa_agent.engines.android_apk.find_emulator", return_value=None),
        patch("qa_agent.engines.android_apk.list_avds", return_value=[]),
    ):
        with pytest.raises(RuntimeError, match="allow-physical"):
            ensure_android_device(allow_physical=False)
        assert ensure_android_device(allow_physical=True) == "R58M123456A"


def test_auto_planner_does_not_submit_forms_on_staging(tmp_path: Path) -> None:
    info = init_project(tmp_path, name="staging-safe", base_url="https://staging.example.com", env="staging")
    pdir = Path(info["projectDir"])
    snap = {
        "url": "https://staging.example.com/signup",
        "path": "/signup",
        "forms": [
            {
                "index": 0,
                "submitText": "Create Account",
                "fields": [{"tag": "input", "type": "email", "name": "email", "label": "Email", "required": True}],
            }
        ],
        "buttons": [{"text": "Logout", "type": "button"}],
        "captchas": [],
    }
    snap_path = pdir / "discovery" / "ui-snapshots" / "signup.json"
    snap_path.write_text(json.dumps(snap), encoding="utf-8")
    (pdir / "discovery" / "discovery-index.json").write_text(
        json.dumps({"pages": [{"url": snap["url"], "path": "/signup", "status": 200, "snapshot": "discovery/ui-snapshots/signup.json"}]}),
        encoding="utf-8",
    )

    synthesize_blackbox_plan(pdir)
    scenarios = json.loads((pdir / "plans" / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    flow = [s for s in scenarios if s["id"].startswith("AUTO-FORM-FLOW")][0]
    assert not any(st["action"] == "click" for st in flow["steps"]), "Staging should not auto-submit forms"
    assert not any("Logout" in s["title"] for s in scenarios), "Logout should be treated as destructive"


def test_api_network_error_is_inconclusive_not_critical_authz(tmp_path: Path) -> None:
    info = init_project(tmp_path, name="net-err", base_url="http://127.0.0.1:1")
    pdir = Path(info["projectDir"])
    plan = {
        "version": 3,
        "roles": {},
        "scenarios": [
            {
                "id": "API-NET-1",
                "title": "Unreachable endpoint",
                "method": "GET",
                "path": "/secret",
                "expectStatus": 200,
                "authMatrix": [{"role": "anonymous", "expectStatus": [401]}],
            }
        ],
    }
    (pdir / "plans" / "api-scenarios.json").write_text(json.dumps(plan), encoding="utf-8")
    run_dir = create_run_dir(pdir, "run-net-err")
    res = run_api_security_suite(pdir, run_dir=run_dir)
    assert res["summary"]["defectSeverities"]["CRITICAL"] == 0
    assert res["summary"]["statuses"]["INCONCLUSIVE"] >= 1


def test_codebase_runner_handles_empty_pytest_and_no_repo_pollution(tmp_path: Path) -> None:
    repo = tmp_path / "empty-repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname = 'empty'\n", encoding="utf-8")
    (repo / "tests" / "test_empty.py").write_text("# no tests yet\n", encoding="utf-8")

    res = run_codebase_tests(repo)
    assert not (repo / ".qa-runs").exists(), "Must not pollute user repository"
    assert res["summary"]["statuses"]["NOT_RUN"] == 1
    assert res["summary"]["verdict"] == "NOT_RUN"


def test_crawl_url_normalization_strips_tracking_params() -> None:
    assert _normalize_crawl_url("https://example.com/page/?utm_source=x&id=2#top") == "https://example.com/page/?id=2"
