"""Auto-detecting local codebase unit/integration/feature test & coverage runner."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.core.project import create_run_dir


def detect_frameworks(repo_path: Path) -> list[str]:
    """Detect available test frameworks in a local repository."""
    found: list[str] = []
    if (repo_path / "pyproject.toml").exists() or (repo_path / "pytest.ini").exists() or (repo_path / "tests").exists():
        if list(repo_path.glob("tests/**/test_*.py")) or list(repo_path.glob("test_*.py")):
            found.append("pytest")

    pkg_json = repo_path / "package.json"
    if pkg_json.exists():
        try:
            pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            if "vitest" in deps:
                found.append("vitest")
            elif "jest" in deps:
                found.append("jest")
        except Exception:
            pass

    if (repo_path / "composer.json").exists():
        if (repo_path / "vendor" / "bin" / "pest").exists() or (repo_path / "vendor" / "bin" / "pest.bat").exists():
            found.append("pest")
        elif (repo_path / "vendor" / "bin" / "phpunit").exists() or (repo_path / "vendor" / "bin" / "phpunit.bat").exists():
            found.append("phpunit")

    if (repo_path / "pubspec.yaml").exists() and (repo_path / "test").exists():
        found.append("flutter")

    return found


def _parse_junit_xml(xml_path: Path, engine_label: str) -> list[Finding]:
    """Convert JUnit XML testcases into normalized Findings."""
    findings: list[Finding] = []
    if not xml_path.exists():
        return findings
    tree = ET.parse(xml_path)
    root = tree.getroot()
    cases = root.findall(".//testcase")
    for idx, tc in enumerate(cases, start=1):
        cls = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", f"case-{idx}")
        dur_ms = int(float(tc.attrib.get("time", "0") or 0) * 1000)
        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        if failure is not None or error is not None:
            node = failure if failure is not None else error
            msg = (node.attrib.get("message") or (node.text or "")).strip()[:280]
            status, sev, actual = "FAIL", "HIGH", msg or "Test assertion failed"
        elif skipped is not None:
            status, sev, actual = "SKIPPED", "INFO", (skipped.attrib.get("message") or "Skipped")[:180]
        else:
            status, sev, actual = "PASS", "INFO", f"Passed in {dur_ms}ms"
        findings.append(
            Finding(
                id=f"CODE-{idx:03d}",
                domain="code",
                engine=engine_label,
                title=f"{cls}.{name}" if cls else name,
                severity=sev,
                status=status,
                target=cls or name,
                actual=actual,
                duration_ms=dur_ms,
            )
        )
    return findings


def _parse_jest_json(json_path: Path) -> list[Finding]:
    """Convert Jest `--json --outputFile` output into normalized per-test Findings."""
    findings: list[Finding] = []
    if not json_path.exists():
        return findings
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return findings

    idx = 0
    for suite in data.get("testResults", []) if isinstance(data, dict) else []:
        suite_name = Path(str(suite.get("name") or "suite")).name
        assertions = suite.get("assertionResults") or []
        if not assertions and suite.get("status") == "failed":
            idx += 1
            findings.append(
                Finding(
                    id=f"CODE-{idx:03d}",
                    domain="code",
                    engine="codebase:jest",
                    title=f"{suite_name} (suite load failure)",
                    severity="HIGH",
                    status="FAIL",
                    target=suite_name,
                    actual=str(suite.get("message") or "Jest test suite failed to load")[:280],
                )
            )
            continue

        for case in assertions:
            idx += 1
            raw_st = str(case.get("status") or "").lower()
            title = str(case.get("fullName") or case.get("title") or f"case-{idx}").strip()
            dur_ms = int(case.get("duration") or 0)
            if raw_st == "passed":
                status, sev, actual = "PASS", "INFO", f"Passed in {dur_ms}ms"
            elif raw_st in ("pending", "skipped", "todo", "disabled"):
                status, sev, actual = "SKIPPED", "INFO", f"Skipped ({raw_st})"
            else:
                msgs = case.get("failureMessages") or []
                first_msg = str(msgs[0]).strip()[:280] if msgs else "Jest assertion failed"
                status, sev, actual = "FAIL", "HIGH", first_msg
            findings.append(
                Finding(
                    id=f"CODE-{idx:03d}",
                    domain="code",
                    engine="codebase:jest",
                    title=title,
                    severity=sev,
                    status=status,
                    target=suite_name,
                    actual=actual,
                    duration_ms=dur_ms,
                )
            )
    return findings


def _parse_flutter_machine_ndjson(stdout_text: str) -> list[Finding]:
    """Convert `flutter test --machine` NDJSON stream into normalized per-test Findings."""
    tests_meta: dict[int, dict[str, Any]] = {}
    errors_by_id: dict[int, list[str]] = {}
    findings: list[Finding] = []
    idx = 0

    for raw_line in (stdout_text or "").splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            evt = json.loads(line)
        except Exception:
            continue
        etype = evt.get("type")
        if etype == "testStart":
            t = evt.get("test") or {}
            tid = t.get("id")
            if isinstance(tid, int):
                tests_meta[tid] = {
                    "name": str(t.get("name") or f"test-{tid}"),
                    "url": str(t.get("url") or t.get("root_url") or ""),
                    "startTime": int(evt.get("time") or 0),
                }
        elif etype == "error":
            tid = evt.get("testID")
            if isinstance(tid, int) and evt.get("error"):
                errors_by_id.setdefault(tid, []).append(str(evt["error"]).strip())
        elif etype == "testDone":
            if evt.get("hidden"):
                continue
            tid = evt.get("testID")
            if not isinstance(tid, int) or tid not in tests_meta:
                continue
            meta = tests_meta[tid]
            name = meta["name"]
            if name.startswith("loading "):
                continue
            idx += 1
            dur_ms = max(0, int(evt.get("time") or 0) - meta["startTime"])
            target = Path(meta["url"]).name if meta["url"] else name
            if evt.get("skipped"):
                status, sev, actual = "SKIPPED", "INFO", "Skipped"
            elif evt.get("result") == "success":
                status, sev, actual = "PASS", "INFO", f"Passed in {dur_ms}ms"
            else:
                err_txt = "; ".join(errors_by_id.get(tid, []))[:280] or "Flutter test failed"
                status, sev, actual = "FAIL", "HIGH", err_txt
            findings.append(
                Finding(
                    id=f"CODE-{idx:03d}",
                    domain="code",
                    engine="codebase:flutter",
                    title=name,
                    severity=sev,
                    status=status,
                    target=target,
                    actual=actual,
                    duration_ms=dur_ms,
                )
            )
    return findings


def _changed_test_files(repo_path: Path) -> list[str]:
    """Find git-changed test files for surgical test execution."""
    if not shutil.which("git") or not (repo_path / ".git").exists():
        return []
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(repo_path),
        capture_output=True,
        text=True,
        check=False,
    )
    hits: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip().strip('"')
        low = rel.lower()
        if any(tok in low for tok in ("test_", "_test.", ".spec.", ".test.", "/tests/", "\\tests\\")):
            if (repo_path / rel).exists():
                hits.append(rel)
    return hits


def run_codebase_tests(
    repo_path: Path,
    *,
    project_dir: Path | None = None,
    run_dir: Path | None = None,
    framework: str = "auto",
    changed_only: bool = False,
    target_path: str | None = None,
    coverage: bool = False,
    timeout_seconds: int = 300,
) -> dict[str, Any]:
    """Run local repository unit/feature tests and emit unified code-results.json."""
    repo = repo_path.resolve()
    if run_dir is not None:
        out_dir = run_dir
    elif project_dir is not None:
        out_dir = create_run_dir(project_dir)
    else:
        out_dir = Path(tempfile.mkdtemp(prefix="qa-agent-code-"))
    (out_dir / "logs").mkdir(parents=True, exist_ok=True)

    detected = detect_frameworks(repo)
    chosen = detected[0] if framework == "auto" and detected else ("" if framework == "auto" else framework)

    if not chosen:
        payload = make_engine_payload(
            engine="codebase_runner",
            domain="code",
            target=str(repo),
            findings=[
                Finding(
                    id="CODE-000",
                    domain="code",
                    engine="codebase_runner",
                    title="No supported local test framework detected",
                    severity="INFO",
                    status="NOT_RUN",
                    target=str(repo),
                    actual=f"Detected frameworks: {detected}",
                ).to_dict()
            ],
            extra={"detectedFrameworks": detected},
        )
        (out_dir / "code-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    junit_xml = out_dir / "logs" / f"{chosen}-junit.xml"
    jest_json = out_dir / "logs" / "jest-results.json"
    junit_xml.unlink(missing_ok=True)
    jest_json.unlink(missing_ok=True)
    cmd: list[str] = []
    surgical_targets = [target_path] if target_path else (_changed_test_files(repo) if changed_only else [])

    if chosen == "pytest":
        cmd = [sys.executable, "-m", "pytest", f"--junitxml={junit_xml}", "-q"]
        if coverage:
            cmd.extend(["--cov=.", "--cov-report=term-missing"])
        cmd.extend(surgical_targets)
    elif chosen == "vitest":
        npx = shutil.which("npx") or "npx"
        cmd = [npx, "vitest", "run", "--reporter=junit", f"--outputFile={junit_xml}", *surgical_targets]
    elif chosen == "jest":
        npx = shutil.which("npx") or "npx"
        cmd = [npx, "jest", "--ci", "--json", f"--outputFile={jest_json}", *surgical_targets]
    elif chosen in ("pest", "phpunit"):
        php = shutil.which("php") or "php"
        bin_name = "pest" if chosen == "pest" else "phpunit"
        cmd = [php, f"vendor/bin/{bin_name}", f"--log-junit={junit_xml}", *surgical_targets]
    elif chosen == "flutter":
        fl = shutil.which("flutter") or "flutter"
        cmd = [fl, "test", "--machine", *surgical_targets]
    else:
        raise ValueError(f"Unsupported test framework: {chosen}")

    start = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        stdout_text = proc.stdout or ""
        stderr_text = proc.stderr or ""
        return_code = proc.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout_text = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        stderr_text = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
        return_code = -1
    elapsed_ms = int((time.monotonic() - start) * 1000)

    log_path = out_dir / "logs" / f"{chosen}-output.log"
    combined_log = stdout_text + ("\n--- STDERR ---\n" + stderr_text if stderr_text else "")
    log_path.write_text(combined_log, encoding="utf-8")

    if timed_out:
        findings_objs: list[Finding] = []
    elif chosen == "jest":
        findings_objs = _parse_jest_json(jest_json)
    elif chosen == "flutter":
        findings_objs = _parse_flutter_machine_ndjson(stdout_text)
    else:
        findings_objs = _parse_junit_xml(junit_xml, f"codebase:{chosen}")
    if timed_out:
        findings_objs = [
            Finding(
                id="CODE-TIMEOUT",
                domain="code",
                engine=f"codebase:{chosen}",
                title=f"{chosen} test suite timed out after {timeout_seconds}s",
                severity="HIGH",
                status="FAIL",
                target=str(repo),
                actual=f"Test process exceeded {timeout_seconds}s timeout and was terminated.",
                evidence=str(log_path.relative_to(out_dir)),
                duration_ms=elapsed_ms,
            )
        ]
    elif not findings_objs:
        if chosen == "pytest" and return_code == 5:
            status_val, sev_val = "NOT_RUN", "INFO"
            actual_msg = "Pytest collected 0 tests (exit code 5)."
        else:
            status_val = "PASS" if return_code == 0 else "FAIL"
            sev_val = "INFO" if return_code == 0 else "HIGH"
            actual_msg = (combined_log.strip().splitlines()[-1] if combined_log.strip() else f"Exit code {return_code}")[:240]
        findings_objs = [
            Finding(
                id="CODE-001",
                domain="code",
                engine=f"codebase:{chosen}",
                title=f"{chosen} test suite execution",
                severity=sev_val,
                status=status_val,
                target=str(repo),
                actual=actual_msg,
                evidence=str(log_path.relative_to(out_dir)),
                duration_ms=elapsed_ms,
            )
        ]

    payload = make_engine_payload(
        engine=f"codebase:{chosen}",
        domain="code",
        target=str(repo),
        findings=[f.to_dict() for f in findings_objs],
        extra={
            "framework": chosen,
            "detectedFrameworks": detected,
            "exitCode": return_code,
            "timedOut": timed_out,
            "command": cmd,
            "logFile": str(log_path.relative_to(out_dir)),
        },
    )
    (out_dir / "code-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
