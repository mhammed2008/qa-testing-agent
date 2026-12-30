"""Tests for core models, isolated project workspaces, and CLI entry points."""

from __future__ import annotations

import json
from pathlib import Path

from qa_agent.cli import main
from qa_agent.core.models import Finding, summarize_findings
from qa_agent.core.project import init_project, load_config


def test_finding_normalization_and_verdict() -> None:
    findings = [
        Finding(id="T-1", domain="web", engine="web", title="ok", severity="info", status="passed").to_dict(),
        Finding(id="T-2", domain="web", engine="web", title="blocked", severity="high", status="blocked").to_dict(),
    ]
    summary = summarize_findings(findings)
    assert summary["statuses"]["PASS"] == 1
    assert summary["statuses"]["BLOCKED"] == 1
    assert summary["verdict"] == "CONDITIONAL"  # BLOCKED never counts as GO


def test_init_project_v3_and_doctor_cli(tmp_path: Path, capsys) -> None:
    res = init_project(tmp_path, name="Demo App", base_url="https://staging.example.com/", repo_path=str(tmp_path))
    pdir = Path(res["projectDir"])
    assert (pdir / "config.json").exists()
    assert (pdir / "plans" / "scenarios.json").exists()
    assert (pdir / "plans" / "api-scenarios.json").exists()

    cfg = load_config(pdir)
    assert cfg["version"] == 3
    assert cfg["baseUrl"] == "https://staging.example.com"
    assert cfg["platforms"]["web"]["enabled"] is True
    assert cfg["platforms"]["codebase"]["enabled"] is True

    rc = main(["doctor"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["playwrightPython"] is True
    assert out["clis"]["pytest"] is True
