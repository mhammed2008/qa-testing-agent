"""End-to-end API contract, AuthN/AuthZ boundary matrix, and passive OWASP security tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qa_agent.core.project import create_run_dir, init_project
from qa_agent.engines.api_security import run_api_security_suite


def test_api_contract_authz_and_security_checks(tmp_path: Path, fixture_server: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_USER_A_TOKEN", "token-user-a")
    monkeypatch.setenv("TEST_USER_B_TOKEN", "token-user-b")

    info = init_project(tmp_path, name="api-fixture", base_url=fixture_server)
    pdir = Path(info["projectDir"])
    plan = {
        "version": 3,
        "roles": {
            "userA": {"Authorization": "Bearer ${TEST_USER_A_TOKEN}"},
            "userB": {"Authorization": "Bearer ${TEST_USER_B_TOKEN}"},
        },
        "scenarios": [
            {
                "id": "API-001",
                "title": "Health endpoint returns ok JSON",
                "method": "GET",
                "path": "/api/health",
                "expectStatus": 200,
                "expectJsonKeys": ["status", "service"],
                "expectJsonEquals": {"status": "ok"},
            },
            {
                "id": "API-002",
                "title": "Profile 101 enforces AuthN and IDOR/BOLA boundary",
                "method": "GET",
                "path": "/api/profile/101",
                "role": "userA",
                "expectStatus": 200,
                "expectJsonEquals": {"owner": "userA"},
                "authMatrix": [
                    {"role": "anonymous", "expectStatus": [401]},
                    {"role": "userB", "expectStatus": [403]},
                ],
            },
            {
                "id": "API-003",
                "title": "Detect CORS wildcard+credentials, weak cookie, and stack-trace leak",
                "method": "GET",
                "path": "/api/insecure-cors",
                "expectStatus": 500,
            },
        ],
    }
    (pdir / "plans" / "api-scenarios.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")

    run_dir = create_run_dir(pdir, "run-api-test")
    res = run_api_security_suite(pdir, run_dir=run_dir)
    ids = {f["id"]: f for f in res["findings"]}
    assert ids["API-001"]["status"] == "PASS"
    assert ids["API-002"]["status"] == "PASS"
    assert ids["API-002-AUTH-ANONYMOUS"]["status"] == "PASS"
    assert ids["API-002-AUTH-USERB"]["status"] == "PASS"

    titles = " | ".join(f["title"].lower() for f in res["findings"] if f["status"] == "FAIL")
    assert "cors wildcard" in titles
    assert "cookie" in titles
    assert "stack trace" in titles or "traceback" in titles
