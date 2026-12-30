"""Isolated per-project QA workspace initialization and configuration manager (schema v3)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def slugify(value: str) -> str:
    """Convert a project name or URL into a safe lowercase directory slug."""
    cleaned = re.sub(r"^https?://", "", value.strip().lower())
    cleaned = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    return cleaned[:64] or "qa-project"


def utc_run_id() -> str:
    """Return a UTC timestamped run identifier."""
    return datetime.now(timezone.utc).strftime("run-%Y%m%d-%H%M%S")


def default_config(
    project_slug: str,
    base_url: str = "",
    repo_path: str | None = None,
    mobile_repo_path: str | None = None,
    openapi_spec: str | None = None,
    apk_path: str | None = None,
    dashboard_url: str = "",
    env: str = "staging",
    captcha_mode: str = "passive-verify",
) -> dict[str, Any]:
    """Create schema v3 unified project configuration (including optional Admin/Merchant Dashboard + Cross-Surface sync)."""
    return {
        "version": 3,
        "project": project_slug,
        "baseUrl": base_url.rstrip("/") if base_url else "",
        "dashboardUrl": dashboard_url.rstrip("/") if dashboard_url else "",
        "repoPath": str(Path(repo_path).resolve()) if repo_path else None,
        "mobileRepoPath": str(Path(mobile_repo_path).resolve()) if mobile_repo_path else None,
        "apkPath": str(Path(apk_path).resolve()) if apk_path else None,
        "openapiSpec": openapi_spec,
        "environment": env,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "discovery": {
            "maxPages": 25,
            "maxDepth": 3,
            "maxDynamicPages": 20,
            "exploreSpaTabs": True,
            "sameOriginOnly": True,
            "timeoutMs": 15000,
        },
        "platforms": {
            "web": {
                "enabled": bool(base_url or dashboard_url),
                "browsers": ["chromium"],
                "viewports": [
                    {"name": "desktop", "width": 1440, "height": 900},
                    {"name": "tablet", "width": 768, "height": 1024},
                    {"name": "mobile", "width": 390, "height": 844},
                ],
            },
            "dashboard": {
                "enabled": bool(dashboard_url),
                "verifyUserWeb": bool(dashboard_url and base_url),
                "verifyUserMobile": bool(dashboard_url and apk_path),
                "propagationTimeoutMs": 8000,
                "rollbackAfterTest": True,
            },
            "android": {
                "enabled": bool(apk_path),
                "maxScreens": 12,
                "avd": None,
                "gpuMode": "swiftshader_indirect",
            },
            "api": {
                "enabled": bool(base_url or openapi_spec),
                "timeoutSeconds": 12,
                "checkSecurityHeaders": True,
                "maxLatencyMs": 2000,
            },
            "codebase": {
                "enabled": bool(repo_path),
                "framework": "auto",
                "coverage": False,
            },
            "a11y": {
                "enabled": bool(base_url),
                "wcagLevel": "AA",
            },
            "copySpelling": {
                "enabled": True,
                "language": "en",
            },
            "aiSystem": {
                "enabled": True,
                "scanUntrustedOutputs": True,
            },
            "cloud": {
                "provider": "testmu-ai",
                "enabled": False,
                "requireConfirmation": True,
            },
        },
        "auth": {
            "storageStatePath": "auth-state.json",
            "dashboardStorageStatePath": "auth-dashboard.json",
            "roles": [],
        },
        "captcha": {
            "mode": captcha_mode,
            "notes": "Never bypass or solve CAPTCHAs. Use passive-verify, staging-test-key, or hitl-pause.",
        },
        "safety": {
            "syntheticDataOnly": True,
            "productionWrites": False,
            "destructiveActions": False,
            "realPayments": False,
            "externalMessages": False,
            "activeSecurityScans": False,
            "loadTests": False,
        },
        "execution": {
            "visualMode": True,
            "browserChannel": "chrome",
            "slowMoMs": 350,
            "maxRetries": 1,
            "preservePreviousRuns": True,
            "screenshotOnFailure": True,
        },
    }


def init_project(
    workspace: Path,
    name: str,
    base_url: str = "",
    repo_path: str | None = None,
    mobile_repo_path: str | None = None,
    openapi_spec: str | None = None,
    apk_path: str | None = None,
    dashboard_url: str = "",
    env: str = "staging",
    captcha_mode: str = "passive-verify",
) -> dict[str, Any]:
    """Initialize or update an isolated QA project directory under workspace/qa-projects/<slug>/."""
    slug = slugify(name)
    project_dir = workspace.resolve() / "qa-projects" / slug
    for rel in (
        "discovery/ui-snapshots",
        "discovery/dashboard-snapshots",
        "discovery/mobile-screens",
        "plans",
        "scripts",
        "baselines",
        "runs",
    ):
        (project_dir / rel).mkdir(parents=True, exist_ok=True)

    config_path = project_dir / "config.json"
    if not config_path.exists():
        cfg = default_config(slug, base_url, repo_path, mobile_repo_path, openapi_spec, apk_path, dashboard_url, env, captcha_mode)
    else:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        cfg["version"] = 3
        if base_url:
            cfg["baseUrl"] = base_url.rstrip("/")
            cfg.setdefault("platforms", {}).setdefault("web", {})["enabled"] = True
            cfg.setdefault("platforms", {}).setdefault("api", {})["enabled"] = True
            cfg.setdefault("platforms", {}).setdefault("a11y", {})["enabled"] = True
        if dashboard_url:
            cfg["dashboardUrl"] = dashboard_url.rstrip("/")
            cfg.setdefault("platforms", {}).setdefault("web", {})["enabled"] = True
            dash_plat = cfg.setdefault("platforms", {}).setdefault("dashboard", {})
            dash_plat["enabled"] = True
            dash_plat["verifyUserWeb"] = bool(cfg.get("baseUrl"))
            dash_plat["verifyUserMobile"] = bool(cfg.get("apkPath") or apk_path)
            cfg.setdefault("auth", {}).setdefault("dashboardStorageStatePath", "auth-dashboard.json")
        if repo_path:
            cfg["repoPath"] = str(Path(repo_path).resolve())
            cfg.setdefault("platforms", {}).setdefault("codebase", {})["enabled"] = True
        if mobile_repo_path:
            cfg["mobileRepoPath"] = str(Path(mobile_repo_path).resolve())
        if apk_path:
            cfg["apkPath"] = str(Path(apk_path).resolve())
        if cfg.get("apkPath"):
            and_plat = cfg.setdefault("platforms", {}).setdefault("android", {})
            and_plat["enabled"] = True
            and_plat.setdefault("gpuMode", "swiftshader_indirect")
            if cfg.get("dashboardUrl"):
                cfg.setdefault("platforms", {}).setdefault("dashboard", {})["verifyUserMobile"] = True
        if openapi_spec:
            cfg["openapiSpec"] = openapi_spec
            cfg.setdefault("platforms", {}).setdefault("api", {})["enabled"] = True

    config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    # Seed empty plan templates if absent so users/agents have valid schemas immediately.
    scenarios_path = project_dir / "plans" / "scenarios.json"
    if not scenarios_path.exists():
        scenarios_path.write_text(json.dumps({"version": 3, "scenarios": []}, indent=2), encoding="utf-8")

    api_scenarios_path = project_dir / "plans" / "api-scenarios.json"
    if not api_scenarios_path.exists():
        api_scenarios_path.write_text(
            json.dumps({"version": 3, "roles": {}, "scenarios": []}, indent=2),
            encoding="utf-8",
        )

    cross_surface_path = project_dir / "plans" / "cross-surface-scenarios.json"
    if not cross_surface_path.exists():
        cross_surface_path.write_text(
            json.dumps({"version": 3, "scenarios": []}, indent=2),
            encoding="utf-8",
        )

    gitignore_path = project_dir / ".gitignore"
    if not gitignore_path.exists():
        gitignore_path.write_text("auth-*.json\nauth-state.json\n.auth-secrets.json\nruns/*/traces/\n", encoding="utf-8")

    return {
        "status": "ok",
        "project": slug,
        "projectDir": str(project_dir),
        "configPath": str(config_path),
        "folders": {
            "discovery": str(project_dir / "discovery"),
            "plans": str(project_dir / "plans"),
            "scripts": str(project_dir / "scripts"),
            "baselines": str(project_dir / "baselines"),
            "runs": str(project_dir / "runs"),
        },
    }


def load_config(project_dir: Path) -> dict[str, Any]:
    """Load config.json from an initialized QA project directory (auto-enabling android when apkPath is set unless explicitly disabled)."""
    config_path = project_dir / "config.json"
    if not config_path.exists():
        raise FileNotFoundError(f"QA project config not found: {config_path}")
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    if cfg.get("apkPath"):
        and_cfg = cfg.setdefault("platforms", {}).setdefault("android", {})
        and_cfg.setdefault("gpuMode", "swiftshader_indirect")
        if not and_cfg.get("explicitlyDisabled", False):
            and_cfg["enabled"] = True
    return cfg


def create_run_dir(project_dir: Path, run_id: str | None = None) -> Path:
    """Create a fresh timestamped run directory with evidence subfolders."""
    rid = run_id or utc_run_id()
    run_dir = project_dir / "runs" / rid
    for rel in ("screenshots/functional", "screenshots/uiux", "screenshots/cross-surface", "traces", "logs"):
        (run_dir / rel).mkdir(parents=True, exist_ok=True)
    return run_dir
