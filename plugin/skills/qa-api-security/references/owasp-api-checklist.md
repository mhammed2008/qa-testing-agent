# OWASP API & AuthN/AuthZ Verification Checklist

## Always-Safe Passive Checks (Enabled by Default in `qa-agent api`)
- `X-Content-Type-Options: nosniff` present
- `Content-Security-Policy` present
- `X-Frame-Options` (or CSP `frame-ancestors`) present
- `Strict-Transport-Security` present on HTTPS origins
- No `Access-Control-Allow-Origin: *` combined with `Access-Control-Allow-Credentials: true`
- Session/auth `Set-Cookie` headers enforce `HttpOnly`, `Secure` (HTTPS), and `SameSite`
- Error responses (`4xx`/`5xx`) never leak stack traces, SQL errors, framework versions, or file paths

## Controlled Staging Checks (Synthetic Accounts + `${ENV_VAR}` Tokens)
- **BOLA / IDOR**: User B requesting User A's resource ID returns `403` or `404`
- **BFLA**: Standard user calling admin endpoint returns `403`
- **AuthN**: Missing, expired, or tampered JWT/session returns `401`
- **Mass Assignment**: Extra `role: "admin"` or `is_verified: true` fields in POST/PATCH are ignored or rejected
- **Rate Limiting & Pagination**: Unbounded `limit=999999` or rapid auth retries are capped
