"""Deterministic Two-Subagent Audit Gate engine.

Applies outputs from:
  1. qa-defect-verifier  -> <run_dir>/verification-audit.json (CONFIRMED | FALSE_POSITIVE | NEEDS_HUMAN_REVIEW)
  2. qa-rating-auditor   -> <run_dir>/rating-audit.json       (validated severities, math check, validated verdict)

Produces <run_dir>/validated-results.json and re-renders verified HTML/PDF/Markdown reports.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from qa_agent.core.models import normalize_severity, normalize_status, sort_findings, summarize_findings, utc_now_iso

VALID_VERIFICATIONS: frozenset[str] = frozenset({"CONFIRMED", "FALSE_POSITIVE", "NEEDS_HUMAN_REVIEW", "UNVERIFIED"})

RESULT_FILES: tuple[str, ...] = (
    "web-results.json",
    "cross-surface-results.json",
    "api-results.json",
    "code-results.json",
    "ai-results.json",
    "mobile-results.json",
    "uiux-results.json",
    "copy-results.json",
)


def _load_all_raw_findings(run_dir: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for fname in RESULT_FILES:
        p = run_dir / fname
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        for f in data.get("findings", []) if isinstance(data, dict) else []:
            copy = dict(f)
            copy.setdefault("_sourceFile", fname)
            items.append(copy)
    return items


def apply_subagent_audits(run_dir: Path) -> dict[str, Any]:
    """Merge verification-audit.json and rating-audit.json onto raw findings (supporting both individual `id` and compact `clusterId` / `ids` entries!)."""
    from qa_agent.core.triage import build_triage_digest

    raw_findings = _load_all_raw_findings(run_dir)
    digest_path = run_dir / "triage-digest.json"
    digest = json.loads(digest_path.read_text(encoding="utf-8")) if digest_path.exists() else build_triage_digest(run_dir)
    cluster_members: dict[str, list[dict[str, str]]] = {}
    for c in (digest.get("clusters") or []):
        cid_key = str(c.get("clusterId") or "")
        if not cid_key:
            continue
        refs: list[dict[str, str]] = list(c.get("memberRefs") or [])
        for sfile, fids in (c.get("membersByFile") or {}).items():
            for fid_val in fids:
                refs.append({"sourceFile": str(sfile), "id": str(fid_val)})
        cluster_members[cid_key] = refs

    ver_path = run_dir / "verification-audit.json"
    rat_path = run_dir / "rating-audit.json"

    ver_map: dict[Any, dict[str, Any]] = {}
    if ver_path.exists():
        vdata = json.loads(ver_path.read_text(encoding="utf-8"))
        for entry in vdata.get("decisions", []) if isinstance(vdata, dict) else []:
            cid = str(entry.get("clusterId") or "")
            if cid and cid in cluster_members:
                for ref in cluster_members[cid]:
                    ver_map[(str(ref["sourceFile"]), str(ref["id"]))] = entry
            for fid_item in (entry.get("ids") or ([entry["id"]] if entry.get("id") else [])):
                fid_key = str(fid_item)
                if entry.get("sourceFile"):
                    ver_map[(str(entry["sourceFile"]), fid_key)] = entry
                else:
                    ver_map[fid_key] = entry

    rat_map: dict[Any, dict[str, Any]] = {}
    rating_meta: dict[str, Any] = {}
    if rat_path.exists():
        rdata = json.loads(rat_path.read_text(encoding="utf-8"))
        if isinstance(rdata, dict):
            rating_meta = {
                "auditorVerdict": rdata.get("validatedVerdict"),
                "mathValid": rdata.get("mathValid", True),
                "notes": rdata.get("notes", ""),
            }
            for adj in rdata.get("adjustments", []):
                cid = str(adj.get("clusterId") or "")
                if cid and cid in cluster_members:
                    for ref in cluster_members[cid]:
                        rat_map[(str(ref["sourceFile"]), str(ref["id"]))] = adj
                for fid_item in (adj.get("ids") or ([adj["id"]] if adj.get("id") else [])):
                    fid_key = str(fid_item)
                    if adj.get("sourceFile"):
                        rat_map[(str(adj["sourceFile"]), fid_key)] = adj
                    else:
                        rat_map[fid_key] = adj

    audited_findings: list[dict[str, Any]] = []
    false_positives: list[dict[str, Any]] = []
    severity_changes: list[dict[str, Any]] = []
    confirmed_count = 0
    needs_review_count = 0

    for item in raw_findings:
        fid = str(item.get("id", ""))
        src_file = str(item.get("_sourceFile", ""))
        status = normalize_status(item.get("status"))
        orig_sev = normalize_severity(item.get("severity"))
        f = dict(item)

        # 1. Apply qa-defect-verifier decision (prefer (sourceFile, id) match over bare id)
        v_dec = ver_map.get((src_file, fid)) or ver_map.get(fid)
        if v_dec:
            v_status = str(v_dec.get("verificationStatus", "UNVERIFIED")).strip().upper()
            if v_status not in VALID_VERIFICATIONS:
                v_status = "UNVERIFIED"
            f["verificationStatus"] = v_status
            f["verificationReason"] = str(v_dec.get("reason", ""))
            f["verificationEvidence"] = str(v_dec.get("evidence", ""))
            if v_status == "CONFIRMED":
                confirmed_count += 1
            elif v_status == "NEEDS_HUMAN_REVIEW":
                needs_review_count += 1
                if status == "FAIL":
                    f["status"] = "INCONCLUSIVE"
            elif v_status == "FALSE_POSITIVE":
                f["status"] = "SKIPPED"
                false_positives.append(f)
                continue
        else:
            f["verificationStatus"] = "CONFIRMED" if status == "PASS" else "UNVERIFIED"

        # 2. Apply qa-rating-auditor severity calibration
        r_adj = rat_map.get((src_file, fid)) or rat_map.get(fid)
        if r_adj and r_adj.get("validatedSeverity"):
            new_sev = normalize_severity(str(r_adj["validatedSeverity"]))
            if new_sev != orig_sev:
                f["originalSeverity"] = orig_sev
                f["severity"] = new_sev
                f["ratingReason"] = str(r_adj.get("reason", ""))
                severity_changes.append(
                    {
                        "id": fid,
                        "from": orig_sev,
                        "to": new_sev,
                        "reason": f["ratingReason"],
                    }
                )
            else:
                f["ratingReason"] = str(r_adj.get("reason", "Severity confirmed valid."))

        audited_findings.append(f)

    ordered = sort_findings(audited_findings)
    computed_summary = summarize_findings(ordered)
    verdict_discrepancy = bool(
        rating_meta.get("auditorVerdict")
        and str(rating_meta["auditorVerdict"]).upper() != computed_summary["verdict"]
    )

    payload = {
        "schemaVersion": 3,
        "generatedAt": utc_now_iso(),
        "auditGate": {
            "defectVerifierRan": ver_path.exists(),
            "ratingAuditorRan": rat_path.exists(),
            "confirmedDefects": confirmed_count,
            "falsePositivesFiltered": len(false_positives),
            "needsHumanReview": needs_review_count,
            "severityRecalibrations": severity_changes,
            "computedVerdict": computed_summary["verdict"],
            "auditorVerdict": rating_meta.get("auditorVerdict") or computed_summary["verdict"],
            "verdictConsistent": not verdict_discrepancy,
            "ratingNotes": rating_meta.get("notes", ""),
        },
        "summary": computed_summary,
        "findings": ordered,
        "falsePositives": false_positives,
    }
    (run_dir / "validated-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
