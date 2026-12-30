"""Tests for unified HTML/PDF/Markdown report generation and Antigravity plugin schema validity."""

from __future__ import annotations

import json
import re
from pathlib import Path

from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.engines.audit_gate import apply_subagent_audits
from qa_agent.engines.report_builder import build_reports

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "plugin"

ALLOWED_PLUGIN_JSON_KEYS = {
    "name",
    "displayName",
    "version",
    "description",
    "logo",
    "suggestedPrompts",
    "author",
    "homepage",
    "repository",
    "disabled",
}


def test_report_builder_creates_html_pdf_and_summary(tmp_path: Path) -> None:
    run_dir = tmp_path / "qa-projects" / "demo" / "runs" / "run-001"
    run_dir.mkdir(parents=True)

    web = make_engine_payload(
        engine="web_runner",
        domain="web",
        target="http://localhost:8000",
        findings=[
            Finding(id="WEB-001", domain="web", engine="web_runner", title="Login works", severity="HIGH", status="PASS").to_dict(),
            Finding(id="WEB-002", domain="web", engine="web_runner", title="Checkout 500 error", severity="CRITICAL", status="FAIL", actual="HTTP 500").to_dict(),
        ],
    )
    uiux = make_engine_payload(
        engine="uiux_a11y",
        domain="uiux",
        target="http://localhost:8000",
        findings=[
            Finding(id="UIUX-001", domain="a11y", engine="uiux_a11y", title="Contrast failure", severity="HIGH", status="FAIL", actual="2.9:1").to_dict(),
        ],
    )
    (run_dir / "web-results.json").write_text(json.dumps(web), encoding="utf-8")
    (run_dir / "uiux-results.json").write_text(json.dumps(uiux), encoding="utf-8")

    rep = build_reports(run_dir, project_name="demo", render_pdf=True)
    assert rep["verdict"] == "NO-GO"
    assert (run_dir / "qa-report.html").exists()
    assert (run_dir / "uiux-report.html").exists()
    assert (run_dir / "summary.md").exists()
    assert rep["files"]["qaPdf"] is not None and Path(rep["files"]["qaPdf"]).stat().st_size > 1000
    assert rep["files"]["uiuxPdf"] is not None and Path(rep["files"]["uiuxPdf"]).stat().st_size > 1000


def test_plugin_bundle_schema_and_skills_integrity() -> None:
    manifest = json.loads((PLUGIN_DIR / "plugin.json").read_text(encoding="utf-8"))
    assert set(manifest.keys()).issubset(ALLOWED_PLUGIN_JSON_KEYS)
    assert manifest["name"] == "qa-testing-suite"
    assert len(manifest.get("suggestedPrompts", [])) == 3

    for agent_name in ("qa-testing-agent", "qa-defect-verifier", "qa-rating-auditor"):
        agent_md = (PLUGIN_DIR / "agents" / f"{agent_name}.md").read_text(encoding="utf-8")
        assert f"name: {agent_name}" in agent_md
        assert "mainAgent: true" in agent_md
        assert "subagent: true" in agent_md

    rules_md = PLUGIN_DIR / "rules" / "AGENTS.md"
    assert rules_md.exists() and not rules_md.read_text(encoding="utf-8").startswith("---")

    skill_dirs = sorted(p for p in (PLUGIN_DIR / "skills").iterdir() if p.is_dir())
    assert len(skill_dirs) == 7
    seen_names: set[str] = set()
    for sdir in skill_dirs:
        text = (sdir / "SKILL.md").read_text(encoding="utf-8")
        m_name = re.search(r"(?m)^name:\s*(\S+)", text)
        m_desc = re.search(r"(?m)^description:\s*(.+)$", text)
        assert m_name and m_desc, f"Missing frontmatter in {sdir}"
        assert m_name.group(1) == sdir.name
        assert m_name.group(1) not in seen_names
        seen_names.add(m_name.group(1))


def test_two_subagent_audit_gate_filters_false_positives_and_recalibrates_ratings(tmp_path: Path) -> None:
    run_dir = tmp_path / "qa-projects" / "audited" / "runs" / "run-002"
    run_dir.mkdir(parents=True)

    web = make_engine_payload(
        engine="web_runner",
        domain="web",
        target="http://localhost:8000",
        findings=[
            Finding(id="WEB-001", domain="web", engine="web_runner", title="Home loads", severity="HIGH", status="PASS").to_dict(),
            Finding(id="WEB-002", domain="web", engine="web_runner", title="Transient timeout flake", severity="CRITICAL", status="FAIL", actual="timeout").to_dict(),
        ],
    )
    uiux = make_engine_payload(
        engine="uiux_a11y",
        domain="uiux",
        target="http://localhost:8000",
        findings=[
            Finding(id="COPY-001", domain="uiux", engine="copy_spelling", title="Single footer typo", severity="CRITICAL", status="FAIL", actual="'teh' -> 'the'").to_dict(),
        ],
    )
    (run_dir / "web-results.json").write_text(json.dumps(web), encoding="utf-8")
    (run_dir / "uiux-results.json").write_text(json.dumps(uiux), encoding="utf-8")

    # Subagent 1 output: WEB-002 is FALSE_POSITIVE, COPY-001 is CONFIRMED
    (run_dir / "verification-audit.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "auditor": "qa-defect-verifier",
                "decisions": [
                    {"id": "WEB-002", "verificationStatus": "FALSE_POSITIVE", "reason": "Re-ran 3 times; passed consistently."},
                    {"id": "COPY-001", "verificationStatus": "CONFIRMED", "reason": "Visually verified typo in footer screenshot."},
                ],
            }
        ),
        encoding="utf-8",
    )
    # Subagent 2 output: recalibrate over-rated COPY-001 CRITICAL -> WARNING, verdict shifts NO-GO -> CONDITIONAL
    (run_dir / "rating-audit.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "auditor": "qa-rating-auditor",
                "mathValid": True,
                "validatedVerdict": "CONDITIONAL",
                "adjustments": [
                    {
                        "id": "COPY-001",
                        "originalSeverity": "CRITICAL",
                        "validatedSeverity": "WARNING",
                        "reason": "Single footer typo is WARNING per rubric, not CRITICAL.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    validated = apply_subagent_audits(run_dir)
    assert validated["auditGate"]["falsePositivesFiltered"] == 1
    assert validated["auditGate"]["confirmedDefects"] == 1
    assert len(validated["auditGate"]["severityRecalibrations"]) == 1
    assert validated["auditGate"]["computedVerdict"] == "CONDITIONAL"
    assert validated["auditGate"]["verdictConsistent"] is True

    rep = build_reports(run_dir, project_name="audited", render_pdf=False)
    assert rep["verdict"] == "CONDITIONAL"
    qa_html = (run_dir / "qa-report.html").read_text(encoding="utf-8")
    uiux_html = (run_dir / "uiux-report.html").read_text(encoding="utf-8")
    summary_md = (run_dir / "summary.md").read_text(encoding="utf-8")
    assert "Filtered False Positives" in qa_html
    assert "Re-rated: CRITICAL" in uiux_html
    assert "Two-Subagent Quality Gate" in summary_md
