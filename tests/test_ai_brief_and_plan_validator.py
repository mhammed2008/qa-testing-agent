"""Tests for v2.2.0 AI-First Semantic Brief (`ai-architect-brief.md`), Pre-Flight Plan Validator (`validate-plan`), and Ultra-Compact Triage Brief (`ai-triage-brief.md`)."""

from __future__ import annotations

import json
from pathlib import Path

from qa_agent.cli import main
from qa_agent.core.ai_brief import build_ai_architect_brief, validate_ai_test_plan
from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.core.project import init_project
from qa_agent.core.triage import build_triage_digest


def test_ai_architect_brief_compresses_roles_terms_chrome_and_preconditions(tmp_path: Path) -> None:
    info = init_project(
        tmp_path,
        name="smart-shop",
        base_url="https://shop.example.com",
        dashboard_url="https://shop.example.com/admin/dashboard",
        env="staging",
    )
    pdir = Path(info["projectDir"])
    u_snaps = pdir / "discovery" / "ui-snapshots"
    d_snaps = pdir / "discovery" / "dashboard-snapshots"
    u_snaps.mkdir(parents=True, exist_ok=True)
    d_snaps.mkdir(parents=True, exist_ok=True)

    user_pages = []
    for idx, (rpath, heading, extra_btn) in enumerate(
        [
            ("/ar", "Gaming Consoles & Controllers", "Explore Deals"),
            ("/ar/products", "All Electronics Catalog", "Grid View"),
            ("/ar/product/pro-controller-x99", "Pro Wireless Controller X99", "Add to Cart"),
            ("/ar/cart", "Your Shopping Cart", "Clear Cart"),
        ]
    ):
        rel = f"discovery/ui-snapshots/u-{idx}.json"
        (pdir / rel).write_text(
            json.dumps(
                {
                    "url": f"https://shop.example.com{rpath}",
                    "path": rpath,
                    "title": heading,
                    "identityCues": ["Customer: Omar Ali", "My Orders"],
                    "headings": [{"tag": "h1", "text": heading}],
                    "forms": [
                        {
                            "submitText": "Search",
                            "inGlobalChrome": True,
                            "fields": [{"tag": "input", "type": "search", "placeholder": "Search catalog...", "inGlobalChrome": True}],
                        }
                    ],
                    "standaloneInputs": [],
                    "buttons": [
                        {"text": "Currency USD", "type": "button", "inGlobalChrome": True},
                        {"text": extra_btn, "type": "button", "inGlobalChrome": False},
                    ],
                }
            ),
            encoding="utf-8",
        )
        user_pages.append({"url": f"https://shop.example.com{rpath}", "path": rpath, "status": 200, "snapshot": rel})

    dash_rel = "discovery/dashboard-snapshots/d-0.json"
    (pdir / dash_rel).write_text(
        json.dumps(
            {
                "url": "https://shop.example.com/admin/departments",
                "path": "/admin/departments",
                "title": "Manage Departments",
                "identityCues": ["Admin: Root Operator"],
                "tables": [{"headers": ["ID", "Name", "Items Count"], "rowCount": 4}],
                "tabs": [{"text": "Active Departments"}],
                "switches": [{"label": "Show Promo Strip", "id": "promo-strip", "checked": True}],
                "forms": [
                    {
                        "submitText": "Save Department",
                        "fields": [{"tag": "input", "type": "text", "label": "Admin Barcode Override"}],
                    }
                ],
                "buttons": [{"text": "Bulk Stock Override", "type": "button"}],
            }
        ),
        encoding="utf-8",
    )

    (pdir / "discovery" / "discovery-index.json").write_text(
        json.dumps(
            {
                "pages": user_pages,
                "dashboardPages": [{"url": "https://shop.example.com/admin/departments", "path": "/admin/departments", "status": 200, "snapshot": dash_rel}],
                "apiEndpoints": ["GET /api/v1/catalog"],
                "domainIntelligence": {
                    "crossSurfaceEntityGuidance": [
                        {
                            "entity": "Department",
                            "suitability": "composite_requires_children",
                            "qaStrategy": "COMPOSITE PRECONDITION: Empty Department with 0 items will not appear to customers.",
                        }
                    ],
                    "routes": {"apiRoutesSample": [{"method": "GET", "path": "/api/v1/admin/orders", "authType": "bearer_token"}]},
                },
            }
        ),
        encoding="utf-8",
    )

    brief = build_ai_architect_brief(pdir)
    md_path = pdir / "discovery" / "ai-architect-brief.md"
    assert md_path.exists()
    md_text = md_path.read_text(encoding="utf-8")
    assert md_path.stat().st_size < 8000  # Ultra-compact (< ~2,000 tokens)
    assert "Customer: Omar Ali" in md_text
    assert "Admin: Root Operator" in md_text
    assert "Pro Wireless Controller X99" in md_text
    assert "Currency USD" in brief["globalChromeTestOnce"]["buttons"]
    assert "Department" in md_text

    # Test validate_ai_test_plan catching:
    #  (a) Admin URL & Admin-only control inside Customer `scenarios.json`
    #  (b) Repetitive step (>= 4 times)
    #  (c) Empty composite Department creation in `cross-surface-scenarios.json`
    (pdir / "plans" / "scenarios.json").write_text(
        json.dumps(
            {
                "version": 3,
                "autoSynthesized": False,
                "scenarios": [
                    {
                        "id": "BAD-ROLE-001",
                        "title": "Customer accidentally navigates to admin & fills admin-only field",
                        "steps": [
                            {"action": "goto", "url": "/admin/departments"},
                            {"action": "fill", "target": {"by": "label", "value": "Admin Barcode Override"}, "value": "999"},
                        ],
                    },
                    *[
                        {
                            "id": f"LOOP-{i}",
                            "title": f"Repeat search {i}",
                            "steps": [
                                {"action": "goto", "url": "/ar"},
                                {"action": "fill", "target": {"by": "placeholder", "value": "Search catalog..."}, "value": "Gaming"},
                            ],
                        }
                        for i in range(1, 5)
                    ],
                ],
            }
        ),
        encoding="utf-8",
    )
    (pdir / "plans" / "cross-surface-scenarios.json").write_text(
        json.dumps(
            {
                "version": 3,
                "scenarios": [
                    {
                        "id": "XSURF-TRAP-001",
                        "title": "Create empty Department and expect on storefront",
                        "dashboardSteps": [
                            {"action": "goto", "url": "https://shop.example.com/admin/departments"},
                            {"action": "fill", "target": {"by": "label", "value": "Department Name"}, "value": "Empty {{RUN_TOKEN}}"},
                        ],
                        "verifyUserWeb": [{"action": "goto", "url": "https://shop.example.com/ar"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    lint_bad = validate_ai_test_plan(pdir)
    assert lint_bad["valid"] is True
    warn_blob = " | ".join(lint_bad["warnings"]).lower()
    assert "admin dashboard url" in warn_blob
    assert "admin barcode override" in warn_blob
    assert "repetitive step" in warn_blob
    assert "composite entity route" in warn_blob

    # Now replace with a clean, AI-curated semantic journey plan and verify `validate-plan` passes with 0 warnings
    # AND `plan-status --enable-writes` preserves AI-curated scenarios (`autoSynthesized: false`)!
    (pdir / "plans" / "scenarios.json").write_text(
        json.dumps(
            {
                "version": 3,
                "autoSynthesized": False,
                "scenarios": [
                    {
                        "id": "JOURNEY-CATALOG-CART-001",
                        "title": "Search real item 'Pro Wireless Controller X99', open detail, add to cart & verify",
                        "steps": [
                            {"action": "goto", "url": "/ar"},
                            {"action": "fill", "target": {"by": "placeholder", "value": "Search catalog..."}, "value": "Controller"},
                            {"action": "goto", "url": "/ar/product/pro-controller-x99"},
                            {"action": "click", "target": {"by": "role", "role": "button", "value": "Add to Cart"}},
                        ],
                    },
                    {
                        "id": "CUST-RBAC-002",
                        "title": "RBAC Isolation: Customer attempting /admin/departments is blocked/redirected",
                        "steps": [
                            {"action": "goto", "url": "/admin/departments"},
                            {"action": "assert_not_text", "contains": "Bulk Stock Override"},
                        ],
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (pdir / "plans" / "cross-surface-scenarios.json").write_text(
        json.dumps(
            {
                "version": 3,
                "scenarios": [
                    {
                        "id": "XSURF-PROMO-001",
                        "title": "Toggle Promo Strip in Admin Dashboard -> verify on Storefront -> rollback",
                        "dashboardSteps": [
                            {"action": "goto", "url": "https://shop.example.com/admin/departments"},
                            {"action": "toggle_switch", "target": {"by": "label", "value": "Show Promo Strip"}, "checked": False},
                        ],
                        "verifyUserWeb": [{"action": "goto", "url": "https://shop.example.com/ar"}],
                        "cleanupDashboardSteps": [
                            {"action": "goto", "url": "https://shop.example.com/admin/departments"},
                            {"action": "toggle_switch", "target": {"by": "label", "value": "Show Promo Strip"}, "checked": True},
                        ],
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    lint_clean = validate_ai_test_plan(pdir)
    assert lint_clean["valid"] is True
    assert lint_clean["warnings"] == []
    assert lint_clean["aiCurationRecommended"] is False

    # Enabling writes via CLI must NOT overwrite AI-curated `scenarios.json`!
    assert main(["plan-status", "--project", str(pdir), "--enable-writes", "--record-edit", "Enabled writes"]) == 0
    preserved_ids = [s["id"] for s in json.loads((pdir / "plans" / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]]
    assert preserved_ids == ["JOURNEY-CATALOG-CART-001", "CUST-RBAC-002"]


def test_ai_triage_brief_is_ultra_compact_for_subagents(tmp_path: Path) -> None:
    run_dir = tmp_path / "run-compact"
    run_dir.mkdir(parents=True)
    findings = [
        Finding(
            id=f"WEB-ERR-{i:03d}",
            domain="web",
            engine="web_runner",
            title=f"Asset HTTP 503 on '/route-{i}'",
            severity="CRITICAL",
            status="FAIL",
            target=f"https://shop.example.com/route-{i}",
            expected="Zero 5xx",
            actual=f"503 on https://shop.example.com/assets/chunk-{i}.js",
            evidence=f"screenshots/functional/WEB-ERR-{i:03d}.png",
        ).to_dict()
        for i in range(1, 51)
    ]
    (run_dir / "web-results.json").write_text(
        json.dumps(make_engine_payload(engine="web_runner", domain="web", target="https://shop.example.com", findings=findings)),
        encoding="utf-8",
    )

    digest = build_triage_digest(run_dir)
    brief_md = run_dir / "ai-triage-brief.md"
    assert brief_md.exists()
    assert digest["uniqueRootCauseClusters"] == 1
    assert brief_md.stat().st_size < 2000  # < 500 tokens for 50 findings!
    text = brief_md.read_text(encoding="utf-8")
    assert "CLUST-" in text
    assert "×50" in text
