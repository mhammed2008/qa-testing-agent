"""API contract, OWASP passive security header/cookie/CORS, and AuthN/AuthZ boundary engine."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from qa_agent.core.auth import get_auth_headers_for_surface
from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.core.project import create_run_dir, load_config

LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Python traceback", re.compile(r"Traceback \(most recent call last\):", re.IGNORECASE)),
    ("SQL error leak", re.compile(r"(SQLSTATE\[|syntax error at or near|ORA-\d{4,5}|mysql_fetch)", re.IGNORECASE)),
    ("PHP/Laravel stack trace", re.compile(r"(Stack trace:\s*#\d+|Illuminate\\|Fatal error:)", re.IGNORECASE)),
    ("Node/Express stack trace", re.compile(r"at\s+[\w$.<>]+\s+\([^)]+\.js:\d+:\d+\)")),
)


def _expand_env(value: str) -> str:
    """Resolve ${ENV_VAR} placeholders from environment variables without storing secrets in files."""
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: os.environ.get(m.group(1), ""), value)


def _http_call(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: Any = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    req_headers = {"User-Agent": "qa-agent/1.0", "Accept": "application/json, text/plain, */*"}
    if headers:
        for k, v in headers.items():
            req_headers[k] = _expand_env(str(v))

    data_bytes: bytes | None = None
    if body is not None:
        if isinstance(body, (dict, list)):
            data_bytes = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        else:
            data_bytes = str(body).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            elapsed = int((time.monotonic() - start) * 1000)
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            cookies = resp.headers.get_all("Set-Cookie") or []
            return {
                "ok": True,
                "status": resp.status,
                "finalUrl": resp.geturl() or url,
                "headers": hdrs,
                "setCookies": cookies,
                "text": raw.decode("utf-8", errors="replace"),
                "durationMs": elapsed,
            }
    except urllib.error.HTTPError as err:
        raw = err.read() if err.fp else b""
        elapsed = int((time.monotonic() - start) * 1000)
        hdrs = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
        cookies = err.headers.get_all("Set-Cookie") if err.headers else []
        return {
            "ok": True,
            "status": err.code,
            "finalUrl": (err.geturl() if hasattr(err, "geturl") else None) or url,
            "headers": hdrs,
            "setCookies": cookies or [],
            "text": raw.decode("utf-8", errors="replace"),
            "durationMs": elapsed,
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": 0,
            "headers": {},
            "setCookies": [],
            "text": "",
            "error": str(exc),
            "durationMs": int((time.monotonic() - start) * 1000),
        }


def _probe_reflected_cors(url: str, timeout: float = 8.0) -> Finding | None:
    """Send a benign untrusted Origin header on read-safe GET to detect reflected-origin CORS + credentials."""
    probe_origin = "https://qa-untrusted-origin.invalid"
    res = _http_call("GET", url, headers={"Origin": probe_origin}, timeout=timeout)
    if not res.get("ok"):
        return None
    hdrs = res.get("headers", {})
    acao = hdrs.get("access-control-allow-origin", "").strip()
    acac = hdrs.get("access-control-allow-credentials", "").strip().lower()
    if acao == probe_origin and acac == "true":
        return Finding(
            id="SEC-CORS-REFLECT",
            domain="security",
            engine="api_security",
            title="Reflected arbitrary Origin in CORS with Allow-Credentials: true",
            severity="CRITICAL",
            status="FAIL",
            target=url,
            expected="Do not reflect arbitrary Origin headers when Access-Control-Allow-Credentials is true.",
            actual=f"Sent Origin='{probe_origin}' -> received ACAO='{acao}', ACAC='{acac}'.",
            remediation="Validate Origin against a strict server-side allowlist before echoing ACAO with credentials.",
        )
    return None


def _check_security_headers(
    url: str,
    res: dict[str, Any],
    idx_start: int,
    *,
    probe_cors: bool = True,
    timeout: float = 8.0,
    seen_defects: set[str] | None = None,
) -> list[Finding]:
    """Passive OWASP HTTP security header, cookie flag, and CORS checks (deduplicated per host defect key)."""
    findings: list[Finding] = []
    hdrs = res.get("headers", {})
    idx = idx_start
    parsed = urlparse(url)
    host_key = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"

    def _first_time(defect_key: str) -> bool:
        if seen_defects is None:
            return True
        if defect_key in seen_defects:
            return False
        seen_defects.add(defect_key)
        return True

    required_headers = [
        ("x-content-type-options", "nosniff", "WARNING", "Add X-Content-Type-Options: nosniff."),
        ("content-security-policy", None, "WARNING", "Define a Content-Security-Policy header."),
        ("x-frame-options", None, "WARNING", "Add X-Frame-Options: DENY/SAMEORIGIN or CSP frame-ancestors."),
    ]
    if url.lower().startswith("https://"):
        required_headers.append(
            ("strict-transport-security", "max-age=", "HIGH", "Enable HSTS (Strict-Transport-Security).")
        )

    for hdr_name, expected_sub, sev, remediation in required_headers:
        val = hdrs.get(hdr_name, "")
        if not val or (expected_sub and expected_sub.lower() not in val.lower()):
            if _first_time(f"{host_key}:hdr:{hdr_name}"):
                idx += 1
                findings.append(
                    Finding(
                        id=f"SEC-HDR-{idx:03d}",
                        domain="security",
                        engine="api_security",
                        title=f"Missing or weak security header: {hdr_name}",
                        severity=sev,
                        status="FAIL",
                        target=url,
                        expected=f"Header '{hdr_name}' present" + (f" containing '{expected_sub}'" if expected_sub else ""),
                        actual=f"Observed: '{val or '<missing>'}'",
                        remediation=remediation,
                    )
                )

    acao = hdrs.get("access-control-allow-origin", "").strip()
    acac = hdrs.get("access-control-allow-credentials", "").strip().lower()
    if acao in ("*", "null") and acac == "true":
        if _first_time(f"{host_key}:cors:wildcard"):
            idx += 1
            findings.append(
                Finding(
                    id=f"SEC-CORS-{idx:03d}",
                    domain="security",
                    engine="api_security",
                    title="Overly permissive CORS wildcard/null origin with credentials",
                    severity="CRITICAL",
                    status="FAIL",
                    target=url,
                    expected="Never combine Access-Control-Allow-Origin: * or null with Allow-Credentials: true.",
                    actual=f"ACAO='{acao}', ACAC='{acac}'",
                    remediation="Restrict Access-Control-Allow-Origin to an explicit allowlist.",
                )
            )

    SESSION_COOKIE_TOKENS = ("sid", "sess", "token", "jwt", "auth", "login", "user", "remember")
    JS_READABLE_CSRF_TOKENS = ("xsrf-token", "csrf-token", "csrftoken", "_csrf")
    for cookie in res.get("setCookies", []):
        parts = [p.strip() for p in cookie.split(";")]
        cookie_name = parts[0].split("=", 1)[0].strip() if parts else "unknown"
        c_low = cookie_name.lower()
        is_js_csrf_cookie = c_low in JS_READABLE_CSRF_TOKENS or "xsrf" in c_low
        attrs = {p.lower().split("=", 1)[0].strip() for p in parts[1:] if p}
        missing_flags: list[str] = []
        if "httponly" not in attrs and not is_js_csrf_cookie:
            missing_flags.append("HttpOnly")
        if url.lower().startswith("https://") and "secure" not in attrs:
            missing_flags.append("Secure")
        if "samesite" not in attrs:
            missing_flags.append("SameSite")
        if missing_flags and _first_time(f"{host_key}:cookie:{c_low}:{','.join(missing_flags)}"):
            is_sensitive_cookie = any(tok in c_low for tok in SESSION_COOKIE_TOKENS)
            if is_sensitive_cookie and ("HttpOnly" in missing_flags or "Secure" in missing_flags):
                c_sev = "HIGH"
            else:
                c_sev = "WARNING"
            idx += 1
            findings.append(
                Finding(
                    id=f"SEC-COOKIE-{idx:03d}",
                    domain="security",
                    engine="api_security",
                    title=f"Cookie '{cookie_name}' missing security flags: {', '.join(missing_flags)}",
                    severity=c_sev,
                    status="FAIL",
                    target=url,
                    expected="Session/auth cookies set HttpOnly, Secure (HTTPS), and SameSite.",
                    actual=f"Set-Cookie missing: {', '.join(missing_flags)}",
                    remediation="Set HttpOnly; Secure; SameSite=Lax (or Strict) on sensitive cookies.",
                )
            )

    if probe_cors and not (acao in ("*", "null") and acac == "true"):
        if seen_defects is None or f"{host_key}:cors:reflected" not in seen_defects:
            reflected = _probe_reflected_cors(url, timeout=timeout)
            if reflected is not None and _first_time(f"{host_key}:cors:reflected"):
                idx += 1
                reflected.id = f"SEC-CORS-{idx:03d}"
                findings.append(reflected)

    for leak_name, pattern in LEAK_PATTERNS:
        if pattern.search(res.get("text", "")):
            idx += 1
            findings.append(
                Finding(
                    id=f"SEC-LEAK-{idx:03d}",
                    domain="security",
                    engine="api_security",
                    title=f"Internal error/stack trace leaked ({leak_name})",
                    severity="HIGH",
                    status="FAIL",
                    target=url,
                    expected="Generic sanitized error responses without stack traces.",
                    actual=f"Matched {leak_name} in HTTP {res['status']} response body.",
                    remediation="Disable debug tracebacks in non-dev responses and return structured error codes.",
                )
            )
    return findings


def _load_openapi_get_scenarios(spec_path: Path) -> list[dict[str, Any]]:
    """Extract read-safe GET smoke contract checks from a JSON or YAML OpenAPI 3.x / Swagger 2.0 spec."""
    if not spec_path.exists():
        return []
    suffix = spec_path.suffix.lower()
    raw_text = spec_path.read_text(encoding="utf-8")
    if suffix == ".json":
        spec = json.loads(raw_text)
    elif suffix in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore

            spec = yaml.safe_load(raw_text) or {}
        except Exception:
            return []
    else:
        return []

    base_prefix = ""
    servers = spec.get("servers")
    if isinstance(servers, list) and servers and isinstance(servers[0], dict) and servers[0].get("url"):
        base_prefix = str(servers[0]["url"]).rstrip("/")
    elif spec.get("basePath"):
        base_prefix = str(spec["basePath"]).rstrip("/")

    scenarios: list[dict[str, Any]] = []
    idx = 0
    for path_key, ops in (spec.get("paths") or {}).items():
        if "{" in path_key:  # skip parameterized paths without sample IDs
            continue
        if isinstance(ops, dict) and "get" in ops:
            idx += 1
            full_path = f"{base_prefix}/{path_key.lstrip('/')}" if base_prefix else path_key
            scenarios.append(
                {
                    "id": f"OPENAPI-{idx:03d}",
                    "title": f"OpenAPI GET {path_key}",
                    "method": "GET",
                    "path": full_path,
                    "severity": "HIGH",
                    "expectStatus": [200, 204, 401, 403],
                }
            )
    return scenarios[:30]


def run_api_security_suite(
    project_dir: Path,
    *,
    run_dir: Path | None = None,
    spec_path: Path | None = None,
    check_security_headers: bool = True,
) -> dict[str, Any]:
    """Execute API contract, latency, OWASP security header, and AuthN/AuthZ boundary checks."""
    cfg = load_config(project_dir)
    base_url = cfg.get("baseUrl", "").strip()
    out_dir = run_dir or create_run_dir(project_dir)
    api_cfg = cfg.get("platforms", {}).get("api", {})
    timeout = float(api_cfg.get("timeoutSeconds", 12))
    max_latency_ms = int(api_cfg.get("maxLatencyMs", 2000))

    plan_file = project_dir / "plans" / "api-scenarios.json"
    roles: dict[str, dict[str, str]] = {}
    scenarios: list[dict[str, Any]] = []
    if plan_file.exists():
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        roles = dict(plan.get("roles", {})) if isinstance(plan, dict) else {}
        scenarios = plan.get("scenarios", []) if isinstance(plan, dict) else []

    # Seed token headers configured via `qa-agent auth --mode token` into default user/dashboard roles
    user_tok_hdrs = get_auth_headers_for_surface(project_dir, surface="user")
    dash_tok_hdrs = get_auth_headers_for_surface(project_dir, surface="dashboard")
    if user_tok_hdrs:
        roles.setdefault("user", user_tok_hdrs)
        roles.setdefault("authenticated", user_tok_hdrs)
    if dash_tok_hdrs:
        roles.setdefault("dashboard", dash_tok_hdrs)

    effective_spec = spec_path or (Path(cfg["openapiSpec"]) if cfg.get("openapiSpec") else None)
    if not scenarios and effective_spec:
        scenarios = _load_openapi_get_scenarios(effective_spec)

    disc_index_path = project_dir / "discovery" / "discovery-index.json"
    if not scenarios and disc_index_path.exists():
        disc = json.loads(disc_index_path.read_text(encoding="utf-8"))
        xhr_idx = 0
        for ep in disc.get("apiEndpoints", []):
            parts = str(ep).strip().split(None, 1)
            if len(parts) == 2 and parts[0].upper() == "GET":
                xhr_idx += 1
                scenarios.append(
                    {
                        "id": f"DISC-API-{xhr_idx:03d}",
                        "title": f"Discovered XHR GET {parts[1]}",
                        "method": "GET",
                        "path": parts[1],
                        "severity": "HIGH",
                        "expectStatus": [200, 204, 304, 401, 403],
                    }
                )
                if xhr_idx >= 20:
                    break

    if not scenarios and base_url:
        scenarios = [
            {
                "id": "API-HEALTH-001",
                "title": f"Base URL HTTP reachability & security headers ({base_url})",
                "method": "GET",
                "path": "/",
                "severity": "HIGH",
                "expectStatus": [200, 204, 301, 302],
            }
        ]

    findings: list[dict[str, Any]] = []
    sec_checked_urls: set[str] = set()
    sec_seen_defects: set[str] = set()
    sec_cors_probed_buckets: set[str] = set()
    sec_idx = 0

    for sc in scenarios:
        sid = str(sc.get("id", "API-001"))
        title = str(sc.get("title", sid))
        gql_cfg = sc.get("graphql") if isinstance(sc.get("graphql"), dict) else None
        method = "POST" if gql_cfg else str(sc.get("method", "GET")).upper()
        raw_path = str(sc.get("url") or sc.get("path") or ("/graphql" if gql_cfg else "/"))
        url = raw_path if raw_path.startswith("http") else urljoin(base_url + "/", raw_path.lstrip("/"))
        severity = str(sc.get("severity", "HIGH"))
        role_name = sc.get("role")
        headers = dict(roles.get(role_name, {})) if role_name else (dict(user_tok_hdrs) if user_tok_hdrs else {})
        headers.update(sc.get("headers", {}))
        req_body: Any = sc.get("body")
        if gql_cfg:
            req_body = {"query": str(gql_cfg.get("query", "{ __typename }"))}
            if gql_cfg.get("variables") is not None:
                req_body["variables"] = gql_cfg["variables"]

        res = _http_call(method, url, headers=headers, body=req_body, timeout=timeout)
        if not res["ok"]:
            findings.append(
                Finding(
                    id=sid,
                    domain="api",
                    engine="api_security",
                    title=title,
                    severity="WARNING",
                    status="INCONCLUSIVE",
                    target=f"{method} {url}",
                    expected=f"Reachable HTTP response ({sc.get('expectStatus', 200)})",
                    actual=f"Network/transport error (inconclusive): {res.get('error', 'unknown')}",
                    duration_ms=res["durationMs"],
                ).to_dict()
            )
            continue

        expected_statuses = sc.get("expectStatus", [200])
        if isinstance(expected_statuses, int):
            expected_statuses = [expected_statuses]

        errors: list[str] = []
        if res["status"] not in expected_statuses:
            errors.append(f"Expected status in {expected_statuses}, got {res['status']}")

        latency_budget = int(sc.get("maxLatencyMs", max_latency_ms))
        if res["durationMs"] > latency_budget:
            errors.append(f"Latency {res['durationMs']}ms exceeded budget {latency_budget}ms")

        parsed_json: Any = None
        if sc.get("expectJsonKeys") or sc.get("expectJsonEquals") or gql_cfg:
            try:
                parsed_json = json.loads(res["text"])
            except Exception:
                errors.append("Expected valid JSON response body, failed to parse JSON")

        if parsed_json is not None and isinstance(parsed_json, dict):
            for key in sc.get("expectJsonKeys", []):
                if key not in parsed_json:
                    errors.append(f"Missing expected JSON key '{key}'")
            for k, v in (sc.get("expectJsonEquals") or {}).items():
                if parsed_json.get(k) != v:
                    errors.append(f"Expected JSON '{k}' == {v!r}, got {parsed_json.get(k)!r}")
            if gql_cfg:
                if gql_cfg.get("forbidErrors", True) and parsed_json.get("errors"):
                    errors.append(f"GraphQL response returned errors: {str(parsed_json['errors'])[:140]}")
                if "data" not in parsed_json and not parsed_json.get("errors"):
                    errors.append("GraphQL response missing 'data' envelope")

        if gql_cfg and gql_cfg.get("checkIntrospectionDisabled") and str(cfg.get("environment", "staging")).lower() != "local":
            intro = _http_call(
                "POST",
                url,
                headers=headers,
                body={"query": "{ __schema { queryType { name } } }"},
                timeout=timeout,
            )
            if intro.get("ok") and intro.get("status") == 200 and '"__schema"' in intro.get("text", ""):
                findings.append(
                    Finding(
                        id=f"{sid}-GQL-INTROSPECTION",
                        domain="security",
                        engine="api_security",
                        title=f"GraphQL schema introspection exposed on {raw_path}",
                        severity="WARNING",
                        status="FAIL",
                        target=f"POST {url}",
                        expected="Disable GraphQL __schema introspection on non-local environments.",
                        actual="Introspection query returned __schema metadata.",
                        remediation="Disable GraphQL introspection in staging/production server config.",
                    ).to_dict()
                )

        if sc.get("forbidText"):
            for forbidden in sc["forbidText"]:
                if forbidden.lower() in res["text"].lower():
                    errors.append(f"Forbidden text '{forbidden}' leaked in response")

        # AuthN/AuthZ boundary matrix checks if specified on the scenario
        for auth_case in sc.get("authMatrix", []):
            arole = auth_case.get("role", "anonymous")
            aheaders = dict(roles.get(arole, {})) if arole != "anonymous" else {}
            aheaders.update(auth_case.get("headers", {}))
            ares = _http_call(method, url, headers=aheaders, body=sc.get("body"), timeout=timeout)
            aexp = auth_case.get("expectStatus", [401, 403])
            if isinstance(aexp, int):
                aexp = [aexp]
            if not ares["ok"]:
                findings.append(
                    Finding(
                        id=f"{sid}-AUTH-{arole.upper()}",
                        domain="security",
                        engine="api_security",
                        title=f"AuthZ boundary check inconclusive (network error) for role '{arole}' on {method} {raw_path}",
                        severity="WARNING",
                        status="INCONCLUSIVE",
                        target=f"{method} {url}",
                        expected=f"Role '{arole}' receives HTTP {aexp}",
                        actual=f"Network/transport error: {ares.get('error', 'unknown')}",
                        duration_ms=ares["durationMs"],
                    ).to_dict()
                )
            elif ares["status"] not in aexp:
                findings.append(
                    Finding(
                        id=f"{sid}-AUTH-{arole.upper()}",
                        domain="security",
                        engine="api_security",
                        title=f"AuthZ boundary violation for role '{arole}' on {method} {raw_path}",
                        severity="CRITICAL",
                        status="FAIL",
                        target=f"{method} {url}",
                        expected=f"Role '{arole}' receives HTTP {aexp}",
                        actual=f"Received HTTP {ares['status']} (accessible)",
                        remediation="Enforce server-side authentication and object-level authorization (RBAC/IDOR).",
                        duration_ms=ares["durationMs"],
                    ).to_dict()
                )
            else:
                findings.append(
                    Finding(
                        id=f"{sid}-AUTH-{arole.upper()}",
                        domain="security",
                        engine="api_security",
                        title=f"AuthZ boundary enforced for role '{arole}' on {method} {raw_path}",
                        severity="INFO",
                        status="PASS",
                        target=f"{method} {url}",
                        expected=f"HTTP {aexp}",
                        actual=f"HTTP {ares['status']}",
                        duration_ms=ares["durationMs"],
                    ).to_dict()
                )

        findings.append(
            Finding(
                id=sid,
                domain="api",
                engine="api_security",
                title=title,
                severity=severity if errors else "INFO",
                status="FAIL" if errors else "PASS",
                target=f"{method} {url}",
                expected=f"HTTP {expected_statuses} within {latency_budget}ms",
                actual="; ".join(errors) if errors else f"HTTP {res['status']} in {res['durationMs']}ms",
                duration_ms=res["durationMs"],
            ).to_dict()
        )

        final_url = res.get("finalUrl") or url
        if check_security_headers and final_url not in sec_checked_urls:
            sec_checked_urls.add(final_url)
            p_fin = urlparse(final_url)
            path_segs = [s for s in p_fin.path.strip("/").split("/") if s]
            cors_bucket = f"{p_fin.scheme.lower()}://{p_fin.netloc.lower()}/{'/'.join(path_segs[:2])}"
            has_cors_signal = any(
                k.startswith("access-control-") or (k == "vary" and "origin" in str(v).lower())
                for k, v in (res.get("headers") or {}).items()
            )
            should_probe_cors = method == "GET" and (has_cors_signal or cors_bucket not in sec_cors_probed_buckets)
            sec_cors_probed_buckets.add(cors_bucket)
            sec_hits = _check_security_headers(
                final_url,
                res,
                sec_idx,
                probe_cors=should_probe_cors,
                timeout=min(timeout, 8.0),
                seen_defects=sec_seen_defects,
            )
            sec_idx += len(sec_hits)
            findings.extend(f.to_dict() for f in sec_hits)

    payload = make_engine_payload(
        engine="api_security",
        domain="api",
        target=base_url or str(effective_spec or ""),
        findings=findings,
    )
    (out_dir / "api-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
