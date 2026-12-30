"""Tests for v2.0.0 Zero-Token Codebase Domain Intelligence, Origin Security Deduplication, and Root-Cause Cluster Triage."""

from __future__ import annotations

import json
from pathlib import Path

from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.core.project import create_run_dir, init_project
from qa_agent.core.triage import build_triage_digest
from qa_agent.engines.api_security import run_api_security_suite
from qa_agent.engines.audit_gate import apply_subagent_audits
from qa_agent.engines.auto_planner import synthesize_blackbox_plan
from qa_agent.engines.code_intelligence import analyze_repositories


def test_code_intelligence_detects_composite_visibility_preconditions_and_blocks_naive_empty_sync(tmp_path: Path) -> None:
    """Verify static domain intelligence detects parent entities requiring active children and prevents broken empty-parent sync tests."""
    backend = tmp_path / "backend_repo"
    (backend / "app" / "Models").mkdir(parents=True)
    (backend / "app" / "Services").mkdir(parents=True)
    (backend / "routes").mkdir(parents=True)
    (backend / "public").mkdir(parents=True)

    # Composite container entity requiring >= 1 active child item (e.g. Department -> Items)
    (backend / "app" / "Models" / "Department.php").write_text(
        """<?php
namespace App\\Models;
use Illuminate\\Database\\Eloquent\\Model;

class Department extends Model
{
    protected $fillable = ['name', 'slug', 'is_active', 'is_featured'];

    public function items()
    {
        return $this->hasMany(CatalogItem::class);
    }

    public static function getPublicTree()
    {
        $rows = static::query()->where('is_active', true)->where('is_featured', true)->withCount('items')->get();
        return $rows->filter(fn ($d) => (int) $d->items_count > 0)->values();
    }
}
""",
        encoding="utf-8",
    )

    # Self-contained entity with simple publish flag (Announcement)
    (backend / "app" / "Models" / "Announcement.php").write_text(
        """<?php
namespace App\\Models;
use Illuminate\\Database\\Eloquent\\Model;

class Announcement extends Model
{
    protected $fillable = ['title', 'body', 'is_published'];

    public function scopeVisible($query)
    {
        return $query->where('is_published', true);
    }
}
""",
        encoding="utf-8",
    )

    # Cache & observer signals
    (backend / "app" / "Services" / "CatalogCacheService.php").write_text(
        """<?php
namespace App\\Services;
use Illuminate\\Support\\Facades\\Cache;
use App\\Models\\Department;

class CatalogCacheService
{
    public function warm()
    {
        return Cache::remember('public_departments', 600, function () {
            return Department::query()->whereHas('items')->get();
        });
    }

    public function clearCatalogCache(): void
    {
        Cache::forget('public_departments');
    }
}
""",
        encoding="utf-8",
    )

    # Sanctum Bearer API route
    (backend / "routes" / "api.php").write_text(
        """<?php
use Illuminate\\Support\\Facades\\Route;

Route::middleware('auth:sanctum')->group(function () {
    Route::get('/v1/orders', 'OrderController@index');
});
""",
        encoding="utf-8",
    )
    (backend / "public" / "sw.js").write_text("self.addEventListener('fetch', () => {});\n", encoding="utf-8")

    # Mobile app repository consuming backend API endpoints
    mobile = tmp_path / "mobile_repo"
    (mobile / "lib").mkdir(parents=True)
    (mobile / "pubspec.yaml").write_text("name: sample_mobile\n", encoding="utf-8")
    (mobile / "lib" / "catalog_api.dart").write_text(
        """class CatalogApi {
  Future<void> load(dynamic dio) async {
    await dio.get('/api/v1/departments');
    await dio.get('/api/v1/announcements');
  }
}
""",
        encoding="utf-8",
    )

    info = init_project(
        tmp_path,
        name="domain-intel-suite",
        base_url="http://127.0.0.1:9100",
        dashboard_url="http://127.0.0.1:9100/admin",
        repo_path=str(backend),
        mobile_repo_path=str(mobile),
        env="local",
    )
    pdir = Path(info["projectDir"])
    disc_dir = pdir / "discovery"

    intel = analyze_repositories([backend, mobile], discovery_dir=disc_dir)
    assert (disc_dir / "domain-intelligence.json").exists()
    md_text = (disc_dir / "domain-intelligence.md").read_text(encoding="utf-8")
    assert "Department" in md_text
    assert "Announcement" in md_text

    guidance_by_entity = {g["entity"]: g for g in intel["crossSurfaceEntityGuidance"]}
    assert guidance_by_entity["Department"]["suitability"] == "composite_requires_children"
    assert guidance_by_entity["Announcement"]["suitability"] == "self_contained_with_flags"

    rule_types = {r["ruleType"] for r in intel["visibilityRules"] if r["entity"] == "Department"}
    assert "non_empty_relation_required" in rule_types
    assert "active_or_published_flag" in rule_types

    api_routes = intel["routes"]["apiRoutesSample"]
    assert any(r["path"] == "/api/v1/orders" and r["authType"] == "bearer_token" for r in api_routes)
    assert any("/api/v1/departments" in ep for ep in intel["routes"]["mobileClientEndpoints"])
    assert any("server_cache" in sig for sig in intel["propagationAndCacheSignals"])

    # Verify auto_planner embeds preconditions in project-understanding.md and skips naive empty-Department sync
    dash_snaps = disc_dir / "dashboard-snapshots"
    dash_snaps.mkdir(parents=True, exist_ok=True)
    for slug_name, path_url, btn_label in (
        ("departments", "http://127.0.0.1:9100/admin/departments", "Save Department"),
        ("announcements", "http://127.0.0.1:9100/admin/announcements", "Save Announcement"),
    ):
        (dash_snaps / f"{slug_name}.json").write_text(
            json.dumps(
                {
                    "url": path_url,
                    "title": slug_name.title(),
                    "tables": [{"headers": ["ID", "Name"], "rowCount": 2}],
                    "tabs": [],
                    "switches": [],
                    "forms": [
                        {
                            "submitText": btn_label,
                            "fields": [{"tag": "input", "type": "text", "name": "title", "label": "Title", "required": True}],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

    (disc_dir / "discovery-index.json").write_text(
        json.dumps(
            {
                "pages": [{"url": "http://127.0.0.1:9100/", "status": 200, "forms": 0, "buttons": 1}],
                "dashboardPages": [
                    {
                        "url": "http://127.0.0.1:9100/admin/departments",
                        "path": "/admin/departments",
                        "snapshot": "discovery/dashboard-snapshots/departments.json",
                        "status": 200,
                        "forms": 1,
                        "tables": 1,
                    },
                    {
                        "url": "http://127.0.0.1:9100/admin/announcements",
                        "path": "/admin/announcements",
                        "snapshot": "discovery/dashboard-snapshots/announcements.json",
                        "status": 200,
                        "forms": 1,
                        "tables": 1,
                    },
                ],
                "apiEndpoints": [],
                "domainIntelligence": intel,
                "openQuestions": [],
                "approvalsNeeded": [],
            }
        ),
        encoding="utf-8",
    )

    synthesize_blackbox_plan(pdir, overwrite=True)
    understanding_md = (pdir / "plans" / "project-understanding.md").read_text(encoding="utf-8")
    assert "Domain Entity Visibility Preconditions & Business Invariants" in understanding_md
    assert "Department" in understanding_md

    cross_plan = json.loads((pdir / "plans" / "cross-surface-scenarios.json").read_text(encoding="utf-8"))
    sync_titles = [s["title"] for s in cross_plan["scenarios"] if s["id"].startswith("XSURF-SYNC-")]
    assert any("/admin/announcements" in t for t in sync_titles)
    assert not any("/admin/departments" in t for t in sync_titles)


def test_origin_security_header_deduplication_preserves_cors_and_cookie_detection(
    tmp_path: Path, fixture_server: str
) -> None:
    """Verify 8 API scenarios on the same host emit at most 1 finding per missing security header while still catching CORS & cookie flaws."""
    info = init_project(tmp_path, name="dedup-sec", base_url=fixture_server)
    pdir = Path(info["projectDir"])

    scenarios = [
        {"id": f"API-HEALTH-{i:02d}", "title": f"Health {i}", "method": "GET", "path": f"/api/health?probe={i}", "expectStatus": 200}
        for i in range(1, 7)
    ]
    scenarios.append(
        {
            "id": "API-CORS-07",
            "title": "Wildcard CORS + weak cookie + stack trace endpoint",
            "method": "GET",
            "path": "/api/insecure-cors",
            "expectStatus": 500,
        }
    )
    (pdir / "plans" / "api-scenarios.json").write_text(
        json.dumps({"version": 1, "roles": {}, "scenarios": scenarios}, indent=2),
        encoding="utf-8",
    )

    run_dir = create_run_dir(pdir, "run-sec-dedup")
    res = run_api_security_suite(pdir, run_dir=run_dir)
    sec_hdr_titles = [f["title"] for f in res["findings"] if str(f["id"]).startswith("SEC-HDR-")]
    # Each missing header name on the host must appear at most once (zero duplicate header spam across 7 URLs!)
    assert len(sec_hdr_titles) == len(set(sec_hdr_titles))

    fail_titles = " | ".join(f["title"].lower() for f in res["findings"] if f["status"] == "FAIL")
    assert "cors wildcard" in fail_titles
    assert "cookie" in fail_titles
    assert "stack trace" in fail_titles or "traceback" in fail_titles


def test_triage_digest_clustering_and_cluster_level_subagent_audit_gate(tmp_path: Path) -> None:
    """Verify 43 repetitive non-PASS findings collapse into 3 clusters and clusterId audits expand losslessly across all members."""
    run_dir = tmp_path / "run-cluster-test"
    run_dir.mkdir(parents=True)

    web_findings = [
        Finding(
            id=f"WEB-PASS-{i:03d}",
            domain="web",
            engine="web_runner",
            title=f"Page {i} rendered",
            severity="INFO",
            status="PASS",
            target=f"https://staging.example.com/page-{i}",
            expected="HTTP 200",
            actual="HTTP 200",
        ).to_dict()
        for i in range(1, 6)
    ]
    for i in range(1, 26):
        web_findings.append(
            Finding(
                id=f"WEB-503-{i:03d}",
                domain="web",
                engine="web_runner",
                title=f"Static asset 5xx on 'route-{i}'",
                severity="CRITICAL",
                status="FAIL",
                target=f"https://staging.example.com/route-{i}",
                expected="Zero HTTP 5xx asset responses",
                actual=f"HTTP 503 on https://staging.example.com/build/assets/chunk-{i}.js in 410ms",
                evidence=f"screenshots/functional/WEB-503-{i:03d}.png",
            ).to_dict()
        )
    (run_dir / "web-results.json").write_text(
        json.dumps(make_engine_payload(engine="web_runner", domain="web", target="https://staging.example.com", findings=web_findings)),
        encoding="utf-8",
    )

    api_findings = []
    for i in range(1, 16):
        api_findings.append(
            Finding(
                id=f"API-AUTH-FP-{i:03d}",
                domain="api",
                engine="api_security",
                title=f"Admin API v1 endpoint 'endpoint-{i}'",
                severity="HIGH",
                status="FAIL",
                target=f"GET https://staging.example.com/api/v1/admin/item-{i}",
                expected="HTTP [200]",
                actual="Expected status in [200], got 401",
            ).to_dict()
        )
    for i in range(1, 4):
        api_findings.append(
            Finding(
                id=f"API-SLOW-{i:03d}",
                domain="api",
                engine="api_security",
                title=f"Catalog search 'query-{i}'",
                severity="HIGH",
                status="FAIL",
                target=f"GET https://staging.example.com/api/search?q={i}",
                expected="HTTP [200] within 2000ms",
                actual=f"Latency {2300 + i * 50}ms exceeded budget 2000ms",
            ).to_dict()
        )
    (run_dir / "api-results.json").write_text(
        json.dumps(make_engine_payload(engine="api_security", domain="api", target="https://staging.example.com", findings=api_findings)),
        encoding="utf-8",
    )

    digest = build_triage_digest(run_dir)
    assert digest["nonPassFindingsTotal"] == 43
    assert digest["uniqueRootCauseClusters"] == 3
    assert (run_dir / "triage-digest.json").stat().st_size < 12_000

    clusters_by_engine = {(c["engine"], c["count"]): c["clusterId"] for c in digest["clusters"]}
    cid_503 = clusters_by_engine[("web_runner", 25)]
    cid_401_fp = clusters_by_engine[("api_security", 15)]
    cid_slow = clusters_by_engine[("api_security", 3)]

    # Subagents write just 3 cluster-level decisions & 1 cluster-level rating adjustment instead of 43 duplicate items!
    (run_dir / "verification-audit.json").write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "auditor": "qa-defect-verifier",
                "decisions": [
                    {"clusterId": cid_503, "verificationStatus": "CONFIRMED", "reason": "Real HTTP 503 JS chunk storm."},
                    {"clusterId": cid_401_fp, "verificationStatus": "FALSE_POSITIVE", "reason": "Sanctum Bearer API tested with web session cookie."},
                    {"clusterId": cid_slow, "verificationStatus": "CONFIRMED", "reason": "Valid 200 response above 2000ms threshold."},
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (run_dir / "rating-audit.json").write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "auditor": "qa-rating-auditor",
                "mathValid": True,
                "validatedVerdict": "NO-GO",
                "adjustments": [
                    {
                        "clusterId": cid_slow,
                        "originalSeverity": "HIGH",
                        "validatedSeverity": "WARNING",
                        "reason": "Latency-only budget overrun on HTTP 200 calibrated to WARNING.",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    audited = apply_subagent_audits(run_dir)
    assert len(audited["falsePositives"]) == 15
    assert len(audited["auditGate"]["severityRecalibrations"]) == 3
    assert audited["summary"]["total"] == 33  # 5 PASS + 25 CRITICAL + 3 WARNING (15 FP excluded!)
    assert audited["summary"]["statuses"]["PASS"] == 5
    assert audited["summary"]["statuses"]["FAIL"] == 28
    assert audited["summary"]["defectSeverities"]["WARNING"] == 3
    assert audited["summary"]["verdict"] == "NO-GO"
