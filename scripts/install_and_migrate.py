#!/usr/bin/env python3
"""Install qa-testing-suite Antigravity plugin, install qa-agent CLI, and safely archive loose QA skills."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_SRC = REPO_ROOT / "plugin"
GEMINI_CONFIG = Path.home() / ".gemini" / "config"
PLUGIN_DST = GEMINI_CONFIG / "plugins" / "qa-testing-suite"
SKILLS_DIR = GEMINI_CONFIG / "skills"

# Exact allowlist of the 49 consolidated loose QA skills.
# Non-QA skills (faster-agent, ui_ux_design, ui-ux-pro-max, feature-screenshot-cataloger,
# cloud-security-compliance, app-replicator, etc.) are NEVER touched.
QA_SKILLS_TO_ARCHIVE: tuple[str, ...] = (
    # qa-start (12)
    "platform-qa-engineer",
    "qa-project-context",
    "qa-code-intelligence",
    "requirements-testing-review",
    "requirements-test-coverage-mapper",
    "verifying-acceptance-criteria",
    "test-strategy",
    "test-planning",
    "test-planning-documentation",
    "risk-based-testing",
    "test-design-techniques",
    "ai-test-generation",
    # qa-web-uiux (8)
    "playwright-automation",
    "agentic-browser-testing",
    "exploratory-testing",
    "cross-browser-testing",
    "selector-drift-recovery",
    "visual-testing",
    "functional-testing",
    "manual-testing",
    # qa-api-security (8)
    "api-testing",
    "contract-testing",
    "integration-testing",
    "authn-authz-testing",
    "security-testing",
    "database-testing",
    "test-data-management",
    "handling-sensitive-test-data",
    # qa-code-regression (8)
    "unit-testing",
    "comprehensive-feature-testing",
    "coverage-analysis",
    "smoke-sanity-testing",
    "regression-testing",
    "test-case-management",
    "test-suite-curation",
    "test-reliability",
    # qa-a11y-perf (3)
    "accessibility-testing",
    "performance-testing",
    "observability-testing",
    # qa-cloud-mobile-ai (3)
    "mobile-testing",
    "ai-system-testing",
    "testing-agent-skills",
    # qa-triage-report (7)
    "bug-reproduction",
    "bug-reporting",
    "ai-bug-triage",
    "qa-metrics",
    "release-readiness",
    "communicating-quality-findings",
    "qa-report-humanizer",
)


def install_plugin(*, dry_run: bool, install_cli: bool) -> dict[str, object]:
    """Sync plugin/ bundle to ~/.gemini/config/plugins/qa-testing-suite and optionally pip install -e ."""
    actions: list[str] = []
    if not (PLUGIN_SRC / "plugin.json").exists():
        raise FileNotFoundError(f"Plugin manifest missing at {PLUGIN_SRC / 'plugin.json'}")

    if install_cli:
        cmd = [sys.executable, "-m", "pip", "install", "-e", str(REPO_ROOT), "--no-build-isolation", "--no-deps"]
        actions.append(f"CLI install: {' '.join(cmd)}")
        if not dry_run:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                # Fallback to standard editable install if build isolation needed
                fallback = [sys.executable, "-m", "pip", "install", "-e", str(REPO_ROOT)]
                proc2 = subprocess.run(fallback, capture_output=True, text=True, check=False)
                if proc2.returncode != 0:
                    raise RuntimeError(f"pip install failed:\n{proc.stderr}\n{proc2.stderr}")

    actions.append(f"Sync plugin: {PLUGIN_SRC} -> {PLUGIN_DST}")
    if not dry_run:
        if PLUGIN_DST.exists():
            shutil.rmtree(PLUGIN_DST)
        shutil.copytree(PLUGIN_SRC, PLUGIN_DST)

    return {"installedPlugin": str(PLUGIN_DST), "actions": actions}


def archive_old_skills(*, dry_run: bool) -> dict[str, object]:
    """Move the exact 49 loose QA skill directories into a timestamped backup folder."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    archive_dir = GEMINI_CONFIG / f"skills_archive_qa_{ts}"
    moved: list[str] = []
    missing: list[str] = []

    for name in QA_SKILLS_TO_ARCHIVE:
        src = SKILLS_DIR / name
        if src.exists() and src.is_dir():
            moved.append(name)
            if not dry_run:
                archive_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(archive_dir / name))
        else:
            missing.append(name)

    if not dry_run and moved:
        manifest = {
            "archivedAt": datetime.now(timezone.utc).isoformat(),
            "sourceDir": str(SKILLS_DIR),
            "archiveDir": str(archive_dir),
            "movedCount": len(moved),
            "moved": moved,
            "notPresent": missing,
        }
        (archive_dir / "migration-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return {
        "dryRun": dry_run,
        "archiveDir": str(archive_dir),
        "movedCount": len(moved),
        "moved": moved,
        "alreadyAbsent": missing,
    }


def rollback_skills(archive_dir: Path, *, dry_run: bool) -> dict[str, object]:
    """Restore archived QA skills back to ~/.gemini/config/skills/."""
    if not archive_dir.exists():
        raise FileNotFoundError(f"Archive directory not found: {archive_dir}")
    restored: list[str] = []
    skipped: list[str] = []
    for entry in sorted(archive_dir.iterdir()):
        if not entry.is_dir():
            continue
        dst = SKILLS_DIR / entry.name
        if dst.exists():
            skipped.append(entry.name)
            continue
        restored.append(entry.name)
        if not dry_run:
            shutil.move(str(entry), str(dst))
    return {"dryRun": dry_run, "restoredCount": len(restored), "restored": restored, "skippedExisting": skipped}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="Install qa-agent CLI and sync qa-testing-suite plugin")
    parser.add_argument("--skip-cli", action="store_true", help="Sync plugin only without pip install -e .")
    parser.add_argument("--archive-old-skills", action="store_true", help="Archive the 49 loose QA skills safely")
    parser.add_argument("--rollback", type=Path, default=None, help="Restore archived skills from a backup directory")
    parser.add_argument("--dry-run", action="store_true", help="Preview actions without modifying disk")
    args = parser.parse_args()

    out: dict[str, object] = {"dryRun": args.dry_run}
    if args.rollback:
        out["rollback"] = rollback_skills(args.rollback, dry_run=args.dry_run)
    if args.install:
        out["install"] = install_plugin(dry_run=args.dry_run, install_cli=not args.skip_cli)
    if args.archive_old_skills:
        out["archive"] = archive_old_skills(dry_run=args.dry_run)

    if not (args.install or args.archive_old_skills or args.rollback):
        parser.print_help()
        return 2

    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
