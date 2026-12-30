"""Interactive QA Plan & Roadmap Governance Gate (PENDING_APPROVAL -> EDITED -> APPROVED | DECLINED).

Enforces human-in-the-loop sign-off, tracks plan hashes across iterative edits, records answered
clarifying/approval questions, and gates `qa-agent run` unless approved or `--auto-approve` is passed.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from qa_agent.core.models import utc_now_iso
from qa_agent.core.project import load_config

APPROVAL_FILENAME = "plan-approval.json"
VALID_PLAN_STATUSES = ("PENDING_APPROVAL", "EDITED", "APPROVED", "DECLINED")

TRACKED_PLAN_FILES = (
    "qa-roadmap.md",
    "test-plan.md",
    "scenarios.json",
    "api-scenarios.json",
    "cross-surface-scenarios.json",
)


def approval_file_path(project_dir: Path) -> Path:
    return project_dir / "plans" / APPROVAL_FILENAME


def compute_plan_hash(project_dir: Path) -> str:
    """Compute a deterministic SHA-256 digest over active plan scenarios and roadmap files."""
    plans_dir = project_dir / "plans"
    h = hashlib.sha256()
    found_any = False
    for fname in ("scenarios.json", "api-scenarios.json", "cross-surface-scenarios.json"):
        fpath = plans_dir / fname
        if fpath.exists():
            found_any = True
            h.update(fname.encode("utf-8"))
            h.update(b"\0")
            # Normalize JSON whitespace so formatting tweaks don't invalidate hashes
            try:
                parsed = json.loads(fpath.read_text(encoding="utf-8"))
                h.update(json.dumps(parsed, sort_keys=True).encode("utf-8"))
            except Exception:
                h.update(fpath.read_bytes())
            h.update(b"\0")
    return h.hexdigest()[:16] if found_any else "empty"


def load_plan_approval(project_dir: Path) -> dict[str, Any]:
    """Load plan-approval.json or return an uninitialized default state."""
    path = approval_file_path(project_dir)
    if not path.exists():
        return {
            "version": 1,
            "status": "UNPLANNED",
            "planHash": compute_plan_hash(project_dir),
            "revision": 0,
            "createdAt": None,
            "updatedAt": None,
            "approvedAt": None,
            "declinedAt": None,
            "notes": "",
            "answeredQuestions": {},
            "editHistory": [],
        }
    data = json.loads(path.read_text(encoding="utf-8"))
    return data


def _update_markdown_status_banner(md_path: Path, new_status: str, revision: int, notes: str = "") -> None:
    """Update the plan approval status line in test-plan.md or qa-roadmap.md if present."""
    if not md_path.exists():
        return
    text = md_path.read_text(encoding="utf-8")
    note_suffix = f" — *{notes}*" if notes else ""
    replacement = f"- **Approval Status**: `{new_status}` (Revision {revision}){note_suffix}"
    if re.search(r"(?m)^- \*\*Approval Status\*\*:.*$", text):
        updated = re.sub(r"(?m)^- \*\*Approval Status\*\*:.*$", lambda _m: replacement, text, count=1)
        md_path.write_text(updated, encoding="utf-8")


def init_or_refresh_plan_approval(
    project_dir: Path,
    *,
    open_questions: list[dict[str, Any]] | None = None,
    approvals_needed: list[dict[str, Any]] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Initialize or update plan-approval.json after `qa-agent plan` runs."""
    plans_dir = project_dir / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    existing = load_plan_approval(project_dir)
    now = utc_now_iso()
    new_hash = compute_plan_hash(project_dir)

    prev_revision = int(existing.get("revision") or 0)
    prev_status = str(existing.get("status") or "UNPLANNED")
    prev_hash = str(existing.get("planHash") or "")

    if prev_revision == 0:
        status = "PENDING_APPROVAL"
        revision = 1
    elif prev_status == "APPROVED" and prev_hash == new_hash:
        status = "APPROVED"
        revision = prev_revision
    else:
        status = "PENDING_APPROVAL"
        revision = prev_revision + 1

    state: dict[str, Any] = {
        "version": 1,
        "status": status,
        "planHash": new_hash,
        "revision": revision,
        "createdAt": existing.get("createdAt") or now,
        "updatedAt": now,
        "approvedAt": existing.get("approvedAt") if status == "APPROVED" else None,
        "declinedAt": None,
        "notes": notes or existing.get("notes", ""),
        "openQuestionsCount": len(open_questions or []),
        "approvalsNeededCount": len(approvals_needed or []),
        "answeredQuestions": existing.get("answeredQuestions", {}),
        "editHistory": existing.get("editHistory", []),
    }
    approval_file_path(project_dir).write_text(json.dumps(state, indent=2), encoding="utf-8")
    _update_markdown_status_banner(plans_dir / "test-plan.md", status, revision, state["notes"])
    _update_markdown_status_banner(plans_dir / "qa-roadmap.md", status, revision, state["notes"])
    return state


def approve_plan(
    project_dir: Path,
    *,
    notes: str = "",
    answers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Mark the current QA Roadmap & Test Plan as APPROVED by the user."""
    plans_dir = project_dir / "plans"
    if not (plans_dir / "scenarios.json").exists() and not (plans_dir / "test-plan.md").exists():
        raise FileNotFoundError(f"Cannot approve missing test plan in {plans_dir}. Run `qa-agent plan` first.")

    state = load_plan_approval(project_dir)
    now = utc_now_iso()
    cur_hash = compute_plan_hash(project_dir)
    rev = max(1, int(state.get("revision") or 1))

    if answers:
        merged_ans = dict(state.get("answeredQuestions") or {})
        merged_ans.update(answers)
        state["answeredQuestions"] = merged_ans

    state.update(
        {
            "version": 1,
            "status": "APPROVED",
            "planHash": cur_hash,
            "revision": rev,
            "createdAt": state.get("createdAt") or now,
            "updatedAt": now,
            "approvedAt": now,
            "declinedAt": None,
            "notes": notes or "Approved by user.",
        }
    )
    approval_file_path(project_dir).write_text(json.dumps(state, indent=2), encoding="utf-8")
    _update_markdown_status_banner(plans_dir / "test-plan.md", "APPROVED", rev, state["notes"])
    _update_markdown_status_banner(plans_dir / "qa-roadmap.md", "APPROVED", rev, state["notes"])
    return state


def decline_plan(project_dir: Path, *, notes: str = "") -> dict[str, Any]:
    """Mark the current QA Roadmap & Test Plan as DECLINED by the user, blocking execution."""
    plans_dir = project_dir / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    state = load_plan_approval(project_dir)
    now = utc_now_iso()
    rev = max(1, int(state.get("revision") or 1))
    state.update(
        {
            "version": 1,
            "status": "DECLINED",
            "planHash": compute_plan_hash(project_dir),
            "revision": rev,
            "createdAt": state.get("createdAt") or now,
            "updatedAt": now,
            "approvedAt": None,
            "declinedAt": now,
            "notes": notes or "Declined by user.",
        }
    )
    approval_file_path(project_dir).write_text(json.dumps(state, indent=2), encoding="utf-8")
    _update_markdown_status_banner(plans_dir / "test-plan.md", "DECLINED", rev, state["notes"])
    _update_markdown_status_banner(plans_dir / "qa-roadmap.md", "DECLINED", rev, state["notes"])
    return state


def apply_plan_edits(
    project_dir: Path,
    *,
    summary: str,
    exclude_pattern: str | None = None,
    domains: list[str] | None = None,
    allow_writes: bool | None = None,
    answers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Apply user-requested scope/scenario edits, log revision history, and set status to EDITED (awaiting approval)."""
    cfg = load_config(project_dir)
    plans_dir = project_dir / "plans"
    changes_made: list[str] = []

    if allow_writes is not None:
        cfg.setdefault("safety", {})["allowWrites"] = bool(allow_writes)
        changes_made.append(f"safety.allowWrites={bool(allow_writes)}")

    if domains:
        wanted = {d.strip().lower() for d in domains if d.strip()}
        plat = cfg.setdefault("platforms", {})
        mapping = {
            "web": "web",
            "dashboard": "dashboard",
            "sync": "dashboard",
            "cross_surface": "dashboard",
            "uiux": "a11y",
            "a11y": "a11y",
            "mobile": "android",
            "android": "android",
            "apk": "android",
            "api": "api",
            "code": "codebase",
            "codebase": "codebase",
            "copy": "copySpelling",
            "ai": "aiSystem",
        }
        enabled_keys = {mapping[w] for w in wanted if w in mapping}
        if "uiux" in wanted and cfg.get("baseUrl"):
            enabled_keys.add("web")
        for key in ("web", "dashboard", "android", "api", "codebase", "a11y", "aiSystem"):
            is_on = key in enabled_keys
            plat.setdefault(key, {})["enabled"] = is_on
            if key == "android":
                plat[key]["explicitlyDisabled"] = not is_on
        changes_made.append(f"domains={sorted(wanted)}")

    if changes_made:
        (project_dir / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    if exclude_pattern:
        rx = re.compile(exclude_pattern, re.IGNORECASE)
        for fname, url_keys in (
            ("scenarios.json", ("module", "title")),
            ("api-scenarios.json", ("path", "url", "title")),
            ("cross-surface-scenarios.json", ("title", "id")),
        ):
            fpath = plans_dir / fname
            if not fpath.exists():
                continue
            raw = json.loads(fpath.read_text(encoding="utf-8"))
            items = raw.get("scenarios", [])
            kept = []
            removed = 0
            for sc in items:
                hay = " ".join(str(sc.get(k, "")) for k in url_keys)
                for st in sc.get("steps", []):
                    hay += " " + str(st.get("url", ""))
                if rx.search(hay):
                    removed += 1
                else:
                    kept.append(sc)
            if removed:
                raw["scenarios"] = kept
                fpath.write_text(json.dumps(raw, indent=2), encoding="utf-8")
                changes_made.append(f"removed {removed} scenario(s) matching {exclude_pattern!r} from {fname}")

    state = load_plan_approval(project_dir)
    now = utc_now_iso()
    rev = int(state.get("revision") or 1) + 1
    if answers:
        merged_ans = dict(state.get("answeredQuestions") or {})
        merged_ans.update(answers)
        state["answeredQuestions"] = merged_ans
        changes_made.append(f"recorded {len(answers)} answer(s)")

    history = list(state.get("editHistory") or [])
    history.append(
        {
            "revision": rev,
            "editedAt": now,
            "summary": summary,
            "appliedChanges": changes_made,
        }
    )
    state.update(
        {
            "version": 1,
            "status": "EDITED",
            "planHash": compute_plan_hash(project_dir),
            "revision": rev,
            "createdAt": state.get("createdAt") or now,
            "updatedAt": now,
            "approvedAt": None,
            "declinedAt": None,
            "notes": summary,
            "editHistory": history,
        }
    )
    approval_file_path(project_dir).write_text(json.dumps(state, indent=2), encoding="utf-8")
    _update_markdown_status_banner(plans_dir / "test-plan.md", "EDITED (Awaiting Re-Approval)", rev, summary)
    _update_markdown_status_banner(plans_dir / "qa-roadmap.md", "EDITED (Awaiting Re-Approval)", rev, summary)
    return state


def get_plan_status(project_dir: Path) -> dict[str, Any]:
    """Inspect plan approval status, drift detection, scenario counts, and pending questions/approvals."""
    plans_dir = project_dir / "plans"
    state = load_plan_approval(project_dir)
    live_hash = compute_plan_hash(project_dir)
    recorded_hash = str(state.get("planHash") or "")
    status = str(state.get("status") or "UNPLANNED")
    hash_drifted = bool(status == "APPROVED" and recorded_hash and live_hash != recorded_hash)
    effective_status = "EDITED" if hash_drifted else status

    web_count = 0
    if (plans_dir / "scenarios.json").exists():
        web_count = len(json.loads((plans_dir / "scenarios.json").read_text(encoding="utf-8")).get("scenarios", []))
    api_count = 0
    if (plans_dir / "api-scenarios.json").exists():
        api_count = len(json.loads((plans_dir / "api-scenarios.json").read_text(encoding="utf-8")).get("scenarios", []))
    cross_count = 0
    if (plans_dir / "cross-surface-scenarios.json").exists():
        cross_count = len(json.loads((plans_dir / "cross-surface-scenarios.json").read_text(encoding="utf-8")).get("scenarios", []))

    open_questions: list[dict[str, Any]] = []
    approvals_needed: list[dict[str, Any]] = []
    disc_path = project_dir / "discovery" / "discovery-index.json"
    if disc_path.exists():
        disc = json.loads(disc_path.read_text(encoding="utf-8"))
        open_questions = disc.get("openQuestions", [])
        approvals_needed = disc.get("approvalsNeeded", [])

    return {
        "project": project_dir.name,
        "status": effective_status,
        "approved": effective_status == "APPROVED",
        "hashDriftedSinceApproval": hash_drifted,
        "planHash": live_hash,
        "revision": state.get("revision", 0),
        "approvedAt": state.get("approvedAt"),
        "declinedAt": state.get("declinedAt"),
        "notes": state.get("notes", ""),
        "webScenariosCount": web_count,
        "apiScenariosCount": api_count,
        "crossSurfaceScenariosCount": cross_count,
        "openQuestions": open_questions,
        "approvalsNeeded": approvals_needed,
        "answeredQuestions": state.get("answeredQuestions", {}),
        "editHistory": state.get("editHistory", []),
        "files": {
            "projectUnderstanding": str(plans_dir / "project-understanding.md") if (plans_dir / "project-understanding.md").exists() else None,
            "qaRoadmap": str(plans_dir / "qa-roadmap.md") if (plans_dir / "qa-roadmap.md").exists() else None,
            "testPlan": str(plans_dir / "test-plan.md") if (plans_dir / "test-plan.md").exists() else None,
            "approvalFile": str(approval_file_path(project_dir)),
        },
    }


def check_plan_approved(project_dir: Path) -> tuple[bool, dict[str, Any]]:
    """Return (is_approved, status_report) for gating `qa-agent run`."""
    report = get_plan_status(project_dir)
    return bool(report["approved"]), report
