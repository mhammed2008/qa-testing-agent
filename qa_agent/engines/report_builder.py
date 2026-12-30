"""Unified severity-ranked HTML, PDF (Playwright Chromium), and executive Markdown report builder."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from qa_agent.core.models import sort_findings, summarize_findings, utc_now_iso
from qa_agent.core.triage import build_triage_digest

REPORT_CSS = """
@page { size: A4; margin: 14mm 12mm; }
* { box-sizing: border-box; }
body { font: 13px/1.5 "Segoe UI", Arial, sans-serif; color: #0f172a; margin: 0 auto; max-width: 1120px; padding: 20px; background: #f8fafc; }
.header { background: #0f172a; color: #f8fafc; padding: 18px 22px; border-radius: 10px; margin-bottom: 16px; display: flex; justify-content: space-between; align-items: center; }
.header h1 { margin: 0 0 4px; font-size: 20px; }
.header .meta { color: #cbd5e1; font-size: 12px; }
.verdict { padding: 6px 14px; border-radius: 999px; font-weight: 800; font-size: 13px; letter-spacing: .05em; }
.verdict-GO { background: #dcfce7; color: #166534; }
.verdict-CONDITIONAL { background: #fef3c7; color: #92400e; }
.verdict-NO-GO { background: #fee2e2; color: #991b1b; }
.verdict-NOT_RUN { background: #e2e8f0; color: #475569; }
.kpi-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; margin-bottom: 16px; }
.kpi { background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px; }
.kpi .label { font-size: 10px; color: #64748b; text-transform: uppercase; letter-spacing: .04em; }
.kpi .val { font-size: 20px; font-weight: 700; margin-top: 2px; }
section { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
h2 { margin: 0 0 10px; font-size: 15px; border-bottom: 1px solid #e2e8f0; padding-bottom: 6px; }
table { width: 100%; border-collapse: collapse; font-size: 12px; }
th, td { border-bottom: 1px solid #e2e8f0; padding: 7px 8px; text-align: left; vertical-align: top; }
th { background: #f1f5f9; font-weight: 600; color: #334155; }
tr { break-inside: avoid; }
.badge { display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 10px; font-weight: 700; letter-spacing: .03em; }
.sev-CRITICAL { background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
.sev-HIGH { background: #ffedd5; color: #9a3412; border: 1px solid #fdba74; }
.sev-WARNING { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
.sev-INFO { background: #dbeafe; color: #1e40af; border: 1px solid #93c5fd; }
.st-PASS { background: #dcfce7; color: #166534; }
.st-FAIL { background: #fee2e2; color: #991b1b; }
.st-BLOCKED { background: #f3e8ff; color: #6b21a8; }
.st-SKIPPED, .st-NOT_RUN { background: #f1f5f9; color: #475569; }
.st-INCONCLUSIVE { background: #fef3c7; color: #92400e; }
.ver-CONFIRMED { background: #dcfce7; color: #166534; }
.ver-FALSE_POSITIVE { background: #f1f5f9; color: #475569; text-decoration: line-through; }
.ver-NEEDS_HUMAN_REVIEW { background: #fef3c7; color: #92400e; }
.ver-UNVERIFIED { background: #f1f5f9; color: #64748b; }
.audit-banner { background: #eff6ff; border: 1px solid #93c5fd; color: #1e3a8a; padding: 10px 14px; border-radius: 8px; margin-bottom: 14px; font-size: 12px; }
.muted { color: #64748b; font-size: 11px; }
.thumb { display: block; max-width: 140px; max-height: 90px; object-fit: cover; border: 1px solid #cbd5e1; border-radius: 4px; margin-top: 4px; }
code { background: #f1f5f9; padding: 1px 4px; border-radius: 4px; font-size: 11px; }
@media print { body { background: #fff; padding: 0; max-width: none; } section { box-shadow: none; } }
"""


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _badge(text: str, prefix: str) -> str:
    up = (text or "INFO").upper()
    return f'<span class="badge {prefix}-{_esc(up)}">{_esc(up)}</span>'


def _render_html(
    title: str,
    subtitle: str,
    findings: list[dict[str, Any]],
    *,
    run_dir: Path | None = None,
    audit_gate: dict[str, Any] | None = None,
    false_positives: list[dict[str, Any]] | None = None,
) -> str:
    ordered = sort_findings(findings)
    summary = summarize_findings(ordered)
    verdict = summary["verdict"]
    sevs = summary["defectSeverities"]
    sts = summary["statuses"]

    rows: list[str] = []
    for f in ordered:
        rem = f"<div class='muted'>Fix: {_esc(f.get('remediation'))}</div>" if f.get("remediation") else ""
        vp = f"<div class='muted'>{_esc(f.get('viewport'))}</div>" if f.get("viewport") else ""
        raw_ev = str(f.get("evidence") or "")
        dash_ev = str((f.get("meta") or {}).get("dashboardEvidence") or "")
        if raw_ev:
            ev_rel = raw_ev.replace("\\", "/")
            if ev_rel.lower().endswith(".png") and run_dir is not None and (run_dir / raw_ev).exists():
                ev = f"<a href='{_esc(ev_rel)}' target='_blank'><code>{_esc(ev_rel)}</code><img class='thumb' src='{_esc(ev_rel)}' alt='user-view-evidence' /></a>"
            else:
                ev = f"<code>{_esc(ev_rel)}</code>"
            if dash_ev and dash_ev != raw_ev:
                d_rel = dash_ev.replace("\\", "/")
                if d_rel.lower().endswith(".png") and run_dir is not None and (run_dir / dash_ev).exists():
                    ev = (
                        f"<div class='muted'>Dashboard:</div><a href='{_esc(d_rel)}' target='_blank'><code>{_esc(d_rel)}</code>"
                        f"<img class='thumb' src='{_esc(d_rel)}' alt='dashboard-evidence' /></a>"
                        f"<div class='muted' style='margin-top:4px'>User View:</div>{ev}"
                    )
        else:
            ev = "<span class='muted'>—</span>"
        ver_st = f.get("verificationStatus")
        ver_html = f"<div style='margin-top:3px'>{_badge(ver_st, 'ver')}</div>" if ver_st else ""
        rerate_html = (
            f"<div class='muted'>Re-rated: {_esc(f['originalSeverity'])} &rarr; {_esc(f['severity'])}</div>"
            if f.get("originalSeverity")
            else ""
        )
        rows.append(
            "<tr>"
            f"<td><code>{_esc(f.get('id'))}</code><div class='muted'>{_esc(f.get('domain'))}</div></td>"
            f"<td>{_badge(f.get('severity', 'INFO'), 'sev')}{rerate_html}</td>"
            f"<td>{_badge(f.get('status', 'INCONCLUSIVE'), 'st')}{ver_html}</td>"
            f"<td><strong>{_esc(f.get('title'))}</strong><div class='muted'>{_esc(f.get('target'))}</div>{vp}</td>"
            f"<td>{_esc(f.get('actual'))}{rem}</td>"
            f"<td>{ev}</td>"
            "</tr>"
        )

    table_body = "\n".join(rows) if rows else '<tr><td colspan="6" class="muted">No checks recorded in this scope.</td></tr>'

    audit_banner_html = ""
    if audit_gate:
        dv = "RAN" if audit_gate.get("defectVerifierRan") else "NOT RUN"
        ra = "RAN" if audit_gate.get("ratingAuditorRan") else "NOT RUN"
        audit_banner_html = (
            "<div class='audit-banner'>"
            f"<strong>Two-Subagent Quality Gate</strong> &mdash; "
            f"Defect Verifier: <strong>{dv}</strong> ({audit_gate.get('confirmedDefects', 0)} confirmed, "
            f"{audit_gate.get('falsePositivesFiltered', 0)} false positives filtered, "
            f"{audit_gate.get('needsHumanReview', 0)} needs review) &bull; "
            f"Rating Auditor: <strong>{ra}</strong> ({len(audit_gate.get('severityRecalibrations', []))} severity recalibration(s), "
            f"verdict consistent: <strong>{audit_gate.get('verdictConsistent', True)}</strong>)"
            "</div>"
        )

    fp_section_html = ""
    if false_positives:
        fp_rows = "".join(
            f"<tr><td><code>{_esc(fp.get('id'))}</code></td><td>{_esc(fp.get('title'))}</td><td>{_esc(fp.get('verificationReason'))}</td></tr>"
            for fp in false_positives
        )
        fp_section_html = (
            "<section><h2>Filtered False Positives (Disproved by qa-defect-verifier)</h2>"
            "<table><thead><tr><th style='width:14%'>ID</th><th style='width:38%'>Original Claim</th><th>Why Disproved</th></tr></thead>"
            f"<tbody>{fp_rows}</tbody></table></section>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{_esc(title)}</title>
<style>{REPORT_CSS}</style>
</head>
<body>
  <div class="header">
    <div>
      <h1>{_esc(title)}</h1>
      <div class="meta">{_esc(subtitle)} &bull; Generated {_esc(utc_now_iso())}</div>
    </div>
    <div class="verdict verdict-{_esc(verdict)}">{_esc(verdict)}</div>
  </div>
  {audit_banner_html}
  <div class="kpi-grid">
    <div class="kpi"><div class="label">Critical</div><div class="val" style="color:#991b1b">{sevs['CRITICAL']}</div></div>
    <div class="kpi"><div class="label">High</div><div class="val" style="color:#9a3412">{sevs['HIGH']}</div></div>
    <div class="kpi"><div class="label">Warning</div><div class="val" style="color:#92400e">{sevs['WARNING']}</div></div>
    <div class="kpi"><div class="label">Passed</div><div class="val" style="color:#166534">{sts['PASS']}</div></div>
    <div class="kpi"><div class="label">Failed / Blocked</div><div class="val">{sts['FAIL']} / {sts['BLOCKED']}</div></div>
    <div class="kpi"><div class="label">Pass Rate</div><div class="val">{summary['passRate']}%</div></div>
  </div>

  <section>
    <h2>Severity-Ranked Findings ({summary['total']} total)</h2>
    <table>
      <thead>
        <tr>
          <th style="width:11%">ID / Domain</th>
          <th style="width:11%">Severity</th>
          <th style="width:12%">Status / Audit</th>
          <th style="width:26%">Check &amp; Target</th>
          <th style="width:26%">Observed Result &amp; Remediation</th>
          <th style="width:14%">Evidence</th>
        </tr>
      </thead>
      <tbody>
        {table_body}
      </tbody>
    </table>
  </section>
  {fp_section_html}
</body>
</html>
"""


def _html_to_pdf(html_path: Path, pdf_path: Path) -> bool:
    """Render an HTML report to A4 PDF using Playwright headless Chromium."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(html_path.resolve().as_uri(), wait_until="load", timeout=15000)
            page.pdf(path=str(pdf_path), format="A4", print_background=True)
            browser.close()
        return pdf_path.exists() and pdf_path.stat().st_size > 0
    except Exception:
        return False


def _load_findings(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("findings", [])) if isinstance(data, dict) else []


def build_reports(run_dir: Path, *, project_name: str = "", render_pdf: bool = True) -> dict[str, Any]:
    """Generate dual HTML/PDF reports (Main QA + UI/UX-Copy-A11y) and executive summary.md."""
    qa_findings: list[dict[str, Any]] = []
    uiux_findings: list[dict[str, Any]] = []
    audit_gate: dict[str, Any] | None = None
    qa_fps: list[dict[str, Any]] = []
    uiux_fps: list[dict[str, Any]] = []

    validated_path = run_dir / "validated-results.json"
    if validated_path.exists():
        vdata = json.loads(validated_path.read_text(encoding="utf-8"))
        audit_gate = vdata.get("auditGate")
        for item in vdata.get("findings", []):
            if item.get("domain") in ("uiux", "a11y"):
                uiux_findings.append(item)
            else:
                qa_findings.append(item)
        for fp in vdata.get("falsePositives", []):
            if fp.get("domain") in ("uiux", "a11y"):
                uiux_fps.append(fp)
            else:
                qa_fps.append(fp)
    else:
        for fname in ("web-results.json", "cross-surface-results.json", "api-results.json", "code-results.json", "ai-results.json"):
            for item in _load_findings(run_dir / fname):
                if item.get("domain") in ("uiux", "a11y"):
                    uiux_findings.append(item)
                else:
                    qa_findings.append(item)

        for item in _load_findings(run_dir / "mobile-results.json"):
            if item.get("domain") in ("uiux", "a11y"):
                uiux_findings.append(item)
            else:
                qa_findings.append(item)

        uiux_findings.extend(_load_findings(run_dir / "uiux-results.json"))
        uiux_findings.extend(_load_findings(run_dir / "copy-results.json"))

    label = project_name or run_dir.parent.parent.name
    qa_html = run_dir / "qa-report.html"
    qa_pdf = run_dir / "qa-report.pdf"
    uiux_html = run_dir / "uiux-report.html"
    uiux_pdf = run_dir / "uiux-report.pdf"

    qa_html.write_text(
        _render_html(
            f"QA Engineering Report — {label}",
            f"Run: {run_dir.name} (Functional, API, Security, Mobile, Code, AI)",
            qa_findings,
            run_dir=run_dir,
            audit_gate=audit_gate,
            false_positives=qa_fps,
        ),
        encoding="utf-8",
    )
    uiux_html.write_text(
        _render_html(
            f"UI/UX, Copy & Accessibility Report — {label}",
            f"Run: {run_dir.name} (Multi-Viewport Layout, Spelling & WCAG 2.2 AA)",
            uiux_findings,
            run_dir=run_dir,
            audit_gate=audit_gate,
            false_positives=uiux_fps,
        ),
        encoding="utf-8",
    )

    qa_pdf_ok = _html_to_pdf(qa_html, qa_pdf) if render_pdf else False
    uiux_pdf_ok = _html_to_pdf(uiux_html, uiux_pdf) if render_pdf else False

    all_findings = sort_findings(qa_findings + uiux_findings)
    qa_sum = summarize_findings(qa_findings)
    uiux_sum = summarize_findings(uiux_findings)
    overall_sum = summarize_findings(all_findings)

    blockers = [f for f in all_findings if f.get("status") in ("FAIL", "BLOCKED") and f.get("severity") in ("CRITICAL", "HIGH")]
    md_lines = [
        f"# Release Readiness & QA Summary — {label}",
        "",
        f"**Verdict:** `{overall_sum['verdict']}` | **Run:** `{run_dir.name}` | **Checks:** {overall_sum['total']} ({overall_sum['statuses']['PASS']} PASS, {overall_sum['statuses']['FAIL']} FAIL, {overall_sum['statuses']['BLOCKED']} BLOCKED)",
        "",
        "## Scoreboard",
        "",
        "| Suite | Verdict | Critical | High | Warning | Pass / Total |",
        "|---|---|---:|---:|---:|---:|",
        f"| Functional / API / Security / Code / AI | `{qa_sum['verdict']}` | {qa_sum['defectSeverities']['CRITICAL']} | {qa_sum['defectSeverities']['HIGH']} | {qa_sum['defectSeverities']['WARNING']} | {qa_sum['statuses']['PASS']} / {qa_sum['total']} |",
        f"| UI/UX & WCAG 2.2 AA | `{uiux_sum['verdict']}` | {uiux_sum['defectSeverities']['CRITICAL']} | {uiux_sum['defectSeverities']['HIGH']} | {uiux_sum['defectSeverities']['WARNING']} | {uiux_sum['statuses']['PASS']} / {uiux_sum['total']} |",
        "",
    ]

    if blockers:
        md_lines.extend(["## Top Blockers & High-Severity Defects", ""])
        for b in blockers[:15]:
            md_lines.append(
                f"- **[{b['severity']}] {b['id']} ({b['domain']})** — {b['title']}: {b['actual']}"
            )
    else:
        md_lines.append("## Top Blockers\n\n- None detected in executed scope.")

    if audit_gate:
        md_lines.extend(
            [
                "",
                "## Two-Subagent Quality Gate",
                f"- **Defect Verifier (`qa-defect-verifier`)**: {audit_gate.get('confirmedDefects', 0)} confirmed, "
                f"{audit_gate.get('falsePositivesFiltered', 0)} false positive(s) filtered, "
                f"{audit_gate.get('needsHumanReview', 0)} needing human review",
                f"- **Rating Auditor (`qa-rating-auditor`)**: {len(audit_gate.get('severityRecalibrations', []))} severity recalibration(s), "
                f"verdict consistent = `{audit_gate.get('verdictConsistent', True)}`",
            ]
        )

    md_lines.extend(
        [
            "",
            "## Artifacts",
            f"- Main QA HTML: `{qa_html.name}`" + (f" | PDF: `{qa_pdf.name}`" if qa_pdf_ok else ""),
            f"- UI/UX HTML: `{uiux_html.name}`" + (f" | PDF: `{uiux_pdf.name}`" if uiux_pdf_ok else ""),
        ]
    )

    summary_md = run_dir / "summary.md"
    summary_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    digest = build_triage_digest(run_dir)

    return {
        "verdict": overall_sum["verdict"],
        "qaSummary": qa_sum,
        "uiuxSummary": uiux_sum,
        "overallSummary": overall_sum,
        "uniqueRootCauseClusters": digest["uniqueRootCauseClusters"],
        "files": {
            "qaHtml": str(qa_html),
            "qaPdf": str(qa_pdf) if qa_pdf_ok else None,
            "uiuxHtml": str(uiux_html),
            "uiuxPdf": str(uiux_pdf) if uiux_pdf_ok else None,
            "summaryMd": str(summary_md),
            "triageDigestJson": str(run_dir / "triage-digest.json"),
        },
    }
