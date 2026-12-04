# Security review (Phase 8, 30-11-2026)

Scope: backend API (Django/DRF), frontend SPA, production web server config, dependencies. The review is against OWASP Top 10 and the requirements in PROMPT.md §7.

## How it was checked

1. **Automated sweep tests** (`apps/core/tests/test_security_sweep.py`, run in CI with the rest of the suite). For every parameter-free GET endpoint under `/api/v1/` (more than 100):
   - an anonymous caller is refused (401/403), except health, login and the public careers/offer pages;
   - an admin of **another tenant** sees none of the tenant's employee ids or codes;
   - an **employee** with self-service rights sees no other employee's id, except on the company directory endpoints (org chart, celebrations);
   - responses carry `Cache-Control: no-store`, a deny-all CSP and `nosniff`;
   - money in report JSON is never a float.
2. **Static analysis:** ruff's flake8-bandit rules (`S`) over all non-test code found nothing. Grep for `mark_safe`, `|safe`, raw SQL, `.extra()`, `AllowAny`, `csrf_exempt` and class-level `queryset` on tenant viewsets turned up the items listed under Findings.
3. **Deploy checks:** `manage.py check --deploy` with production settings. The only remaining warning is HSTS preload (see below).
4. **Dependencies:** `npm audit --omit=dev`.
5. **Manual review** of authentication, file handling, exports and the new report and search endpoints.

## Controls in place

| Area | Control |
|---|---|
| Authentication | Login throttled (10/min), lockout after 5 failures for 15 min, password validators, optional TOTP. Access token is held in memory only. The refresh token is an HttpOnly, Secure, SameSite=Strict cookie scoped to `/api/v1/auth/`. Users can see their sessions and devices. |
| Authorisation | Module permissions with scope (own / team / department / branch / company). Company-level endpoints set `min_scope` (D-033). Reports need team scope or wider (D-052). Tenant scoping comes from the default manager. Querysets are built per request (D-019). |
| PII | PAN, Aadhaar, bank account, UAN and ESI IP number are encrypted at rest with a blind index for lookups. They are masked in API responses and reports without `view_sensitive`, and unmasked viewing or export is audited. |
| Files | Uploads are content-sniffed (PDF/image/Office) with size limits. Storage is private, served by pre-signed URLs (`AWS_QUERYSTRING_EXPIRE`, default 300 s). |
| Audit | Append-only audit log (database trigger refuses UPDATE/DELETE): who, what, before/after, IP, request id. Report exports and unmasked PII are audited. |
| Transport and headers | HSTS (1 year, subdomains), secure cookies, SSL redirect, X-Frame-Options DENY. API responses: no-store, CSP `default-src 'none'; frame-ancestors 'none'`. SPA: strict CSP (self only), Permissions-Policy and COOP via nginx. |
| CSRF/CORS | API uses bearer tokens. The refresh cookie is SameSite=Strict and the refresh call needs a custom header. CORS allows only listed origins, and CSRF trusted origins come from the environment. |
| Abuse | Public endpoints (careers, offer response, sign-up) are throttled. Sign-up creates nothing until the email is verified, gives the same answer for existing emails, and can be turned off (`SIGNUP_ENABLED`, D-057). Search and report previews are bounded (search needs at least 2 characters and returns 8 results per group; previews show 500 rows; PDFs are capped at 3,000 rows). |
| Secrets | None in the repository. Production refuses to start without encryption keys. |

## Findings

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | API responses with salary and PII data had no cache directives, so browsers and proxies could keep them. | Medium | **Fixed**: `ApiSecurityHeadersMiddleware` adds no-store, CSP and nosniff. |
| 2 | The production web image used nginx's default config: no security headers, no SPA fallback (deep links 404), no `/api` proxy. | Medium | **Fixed**: `frontend/nginx/default.conf.template`. |
| 3 | OpenAPI schema and docs were served to anonymous users. | Low | **Fixed**: production requires a signed-in user. |
| 4 | Post-login redirect followed the `from` path without validation (open-redirect pattern; React Router advisory GHSA-wrjc-x8rr-h8h6). | Low | **Fixed**: `safeRedirect` accepts same-site paths only. |
| 5 | zod < 4.6.6: memory exhaustion on oversized constrained collections (GHSA-mrhx-c7xc-m3w5, high). Used for browser-side form validation only. | Low in this app | **Fixed**: upgraded to 4.6.7. |
| 6 | React Router 6.x advisories: SSR hydration constructor injection (not applicable, no SSR) and open redirect via backslash (mitigated by #4; the app never navigates to input-derived URLs). | Low | **Accepted** until the React Router 7 upgrade (tracked as follow-up). |
| 7 | Run progress updated inside the run's transaction, so the UI could not see it. A requirement gap, not a vulnerability. | — | **Fixed** (D-054). |
| 7b | "Process" endpoint queued the background task before saving the run's "processing" status; a fast worker's result could be overwritten (run stuck in "processing"). Integrity issue, not a vulnerability. | — | **Fixed**, with regression test. |
| 8 | Letter templates render admin-authored HTML (`{{ body\|safe }}` after a restricted, autoescaped render). Where the PDF backend is unavailable the stored letter is HTML. It is opened from the storage origin (pre-signed URL, separate from the app origin), so a malicious template cannot read the app's session. | Low | **Accepted**: templates need `letter.edit`; preview is sandboxed (D-041). Production uses PDF. |
| 9 | HSTS preload not set. | Info | **Operator decision**: preload commits the whole domain to HTTPS. |
| 10 | Raw SQL in `subordinate_ids` (recursive CTE). | Info | Parameterised; no change. |
| 11 | Class-level `queryset` on `TenantViewSet` and `StateViewSet`. | Info | Not tenant-owned data (platform tenants, reference states); no change. |

## Recommended for operations

- Run `pip-audit` / `npm audit` in CI. Rotate `FIELD_ENCRYPTION_KEYS` with the multi-key support (newest key first).
- Keep `S3_SIGNED_URL_TTL` short, and put the S3 bucket behind a separate domain from the app.
- Configure Celery workers with `--max-tasks-per-child` to bound memory when rendering large PDF batches.
