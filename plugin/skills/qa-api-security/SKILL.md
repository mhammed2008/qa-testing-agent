---
name: qa-api-security
description: REST and GraphQL API testing, OpenAPI contract verification, integration and database integrity checks, authentication/authorization (JWT, OAuth2, RBAC, IDOR/BOLA), OWASP Top 10 security testing, and safe synthetic test data management. Use when testing APIs, auth flows, backend contracts, databases, or security headers.
---

# QA API, Auth, Database & Security Testing

Verify API contracts, authentication/authorization boundaries, database invariants, and OWASP security posture safely using `qa-agent api` and synthetic test data.

## 1. Executable API & AuthZ Suite (`plans/api-scenarios.json`)
Define role headers using `${ENV_VAR}` placeholders (never commit or hardcode tokens/passwords):
```json
{
  "version": 3,
  "roles": {
    "userA": { "Authorization": "Bearer ${QA_USER_A_TOKEN}" },
    "userB": { "Authorization": "Bearer ${QA_USER_B_TOKEN}" },
    "admin": { "Authorization": "Bearer ${QA_ADMIN_TOKEN}" }
  },
  "scenarios": [
    {
      "id": "API-001",
      "title": "User A can read own profile; anonymous & User B blocked",
      "method": "GET",
      "path": "/api/users/101",
      "role": "userA",
      "expectStatus": 200,
      "expectJsonKeys": ["id", "email"],
      "maxLatencyMs": 1200,
      "authMatrix": [
        { "role": "anonymous", "expectStatus": [401, 403] },
        { "role": "userB", "expectStatus": [403, 404] }
      ]
    }
  ]
}
```
Run contract + passive OWASP header/cookie/CORS/leak checks:
```powershell
qa-agent api --project qa-projects/<slug> [--spec path/to/openapi.json]
```

## 2. Security & AuthN/AuthZ Checklist
Consult [references/owasp-api-checklist.md](./references/owasp-api-checklist.md). Always verify:
- **Broken Object Level Authorization (IDOR/BOLA)**: Replay object IDs across tenant/user boundaries via `authMatrix`.
- **AuthN & Session Hygiene**: Expired/tampered JWT rejection, `HttpOnly`/`Secure`/`SameSite` cookies, CSRF protection, password-reset token expiry.
- **Passive OWASP Checks (Always Safe)**: Security headers (`CSP`, `HSTS`, `X-Content-Type-Options`, `X-Frame-Options`), CORS wildcard+credentials misconfig, stack trace / SQL error leaks.
- **Active Security Scans**: Require explicit written scope/authorization and non-production target before running fuzzing or DAST tools.

## 3. Database, Contract & Sensitive Test Data Rules
- **Contracts**: Validate producer responses against OpenAPI/JSON schemas; flag breaking removals, type changes, or undocumented 5xx codes.
- **Database Integrity**: Test forward + rollback migrations, foreign keys/unique constraints, transaction rollbacks, and multi-tenant query scoping.
- **PII Safety**: Never copy raw production PII into fixtures, traces, or HAR files. Use deterministic synthetic factories and strip `Authorization`/`Cookie` headers from shared logs.
