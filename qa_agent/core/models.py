"""Unified result, finding, and summary data contracts across all testing engines."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

SEVERITY_ORDER: dict[str, int] = {
    "CRITICAL": 0,
    "HIGH": 1,
    "WARNING": 2,
    "INFO": 3,
    "PASS": 4,
}

VALID_STATUSES: tuple[str, ...] = (
    "PASS",
    "FAIL",
    "BLOCKED",
    "NOT_RUN",
    "INCONCLUSIVE",
    "SKIPPED",
)


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def normalize_severity(sev: str | None) -> str:
    """Normalize arbitrary severity labels into CRITICAL, HIGH, WARNING, INFO."""
    raw = (sev or "INFO").strip().upper()
    if raw in ("P0", "BLOCKER", "CRITICAL", "SEV0", "SEV1"):
        return "CRITICAL"
    if raw in ("P1", "MAJOR", "HIGH", "ERROR", "SEV2"):
        return "HIGH"
    if raw in ("P2", "MEDIUM", "MODERATE", "WARN", "WARNING", "MINOR", "SEV3"):
        return "WARNING"
    return "INFO"


def normalize_status(status: str | None) -> str:
    """Normalize arbitrary status labels; never coerce non-PASS states into PASS."""
    raw = (status or "INCONCLUSIVE").strip().upper()
    mapping = {
        "PASS": "PASS",
        "PASSED": "PASS",
        "OK": "PASS",
        "FAIL": "FAIL",
        "FAILED": "FAIL",
        "ERROR": "FAIL",
        "BLOCKED": "BLOCKED",
        "NOT_RUN": "NOT_RUN",
        "SKIP": "SKIPPED",
        "SKIPPED": "SKIPPED",
        "INCONCLUSIVE": "INCONCLUSIVE",
    }
    return mapping.get(raw, "INCONCLUSIVE")


@dataclass
class Finding:
    """Normalized defect, check, or scenario execution outcome."""

    id: str
    domain: str  # web | uiux | a11y | api | security | code | ai | cloud
    engine: str
    title: str
    severity: str = "INFO"
    status: str = "PASS"
    target: str = ""
    expected: str = ""
    actual: str = ""
    evidence: str = ""
    remediation: str = ""
    viewport: str = ""
    duration_ms: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.severity = normalize_severity(self.severity)
        self.status = normalize_status(self.status)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sort_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort findings by non-pass first, then severity CRITICAL -> HIGH -> WARNING -> INFO."""
    return sorted(
        findings,
        key=lambda f: (
            0 if normalize_status(f.get("status")) == "FAIL" else 1 if normalize_status(f.get("status")) == "BLOCKED" else 2 if normalize_status(f.get("status")) != "PASS" else 3,
            SEVERITY_ORDER.get(normalize_severity(f.get("severity")), 9),
            str(f.get("domain", "")),
            str(f.get("id", "")),
        ),
    )


def summarize_findings(findings: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute status and defect-severity counts without inflating PASS."""
    status_counts: dict[str, int] = {s: 0 for s in VALID_STATUSES}
    defect_severities: dict[str, int] = {"CRITICAL": 0, "HIGH": 0, "WARNING": 0, "INFO": 0}
    for item in findings:
        st = normalize_status(item.get("status"))
        status_counts[st] = status_counts.get(st, 0) + 1
        if st == "FAIL":
            sev = normalize_severity(item.get("severity"))
            defect_severities[sev] = defect_severities.get(sev, 0) + 1

    total = len(findings)
    passed = status_counts["PASS"]
    failed = status_counts["FAIL"]
    blocked = status_counts["BLOCKED"]
    inconclusive = status_counts["INCONCLUSIVE"]
    executed = total - status_counts["SKIPPED"] - status_counts["NOT_RUN"]

    if executed == 0:
        verdict = "NOT_RUN"
    elif defect_severities["CRITICAL"] > 0:
        verdict = "NO-GO"
    elif failed > 0 or blocked > 0 or inconclusive > 0:
        verdict = "CONDITIONAL"
    elif passed > 0:
        verdict = "GO"
    else:
        verdict = "NOT_RUN"

    return {
        "total": total,
        "executed": executed,
        "statuses": status_counts,
        "defectSeverities": defect_severities,
        "passRate": round((passed / executed) * 100.0, 1) if executed else 0.0,
        "verdict": verdict,
    }


def make_engine_payload(
    *,
    engine: str,
    domain: str,
    target: str,
    findings: list[dict[str, Any]],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a standard engine output envelope."""
    ordered = sort_findings(findings)
    payload: dict[str, Any] = {
        "schemaVersion": 3,
        "engine": engine,
        "domain": domain,
        "target": target,
        "generatedAt": utc_now_iso(),
        "summary": summarize_findings(ordered),
        "findings": ordered,
    }
    if extra:
        payload["meta"] = extra
    return payload
