# Security

This document lists the security controls SensorSense has in the code today and the ones an
operator must provide. **SensorSense is not certified** under ISO/IEC 27001, SOC 2 or any other
scheme. Certification audits an organisation's processes, not a code base. The control list
below is meant as input for such an audit; it is not evidence that one was passed.

## Reporting a vulnerability

Report it privately to the maintainers. Please do not open a public issue. Include the
version (`GET /health`), the steps to reproduce it, and the impact.

## Controls in the code

| Area | Control | Where |
|---|---|---|
| Sign-on | OIDC access tokens (`Authorization: Bearer`). Each request checks the signature against the issuer's JWKS, plus `iss`, `aud`, `exp` (30 s leeway) and `sub`. Off by default. A half-configured setup refuses to start (fails closed). | `services/common/auth.py`, `services/common/app_factory.py` |
| Browser sign-in | Authorization code flow with PKCE (S256) and a `state` check. There is no client secret in the browser. | `frontend/src/app/auth.ts` |
| Roles | `viewer` can read and ask the assistant. `engineer` can make every other change. `admin` can create and delete assets. The highest role in the token's roles claim applies. A token with no SensorSense role gets 403. | `auth.required_role` |
| Tenancy | Each asset has an `org_id`. Users see only their own organisation's assets. Another organisation's asset answers 404, the same as an unknown asset. The assistant's tools apply the same check. Asset names are unique per organisation. | `auth.owns`, `assets/repository.py`, `assistant/tools.py` |
| Audit | An append-only audit log, with no update or delete code path. With sign-on on, the actor is the identity from the token, never a name typed in a request. | `services/audit` |
| Raw data | Raw readings are never changed. Invalid readings are flagged in a separate table, with who, why and when. | `services/field` |
| Input validation | Every request body is checked by a pydantic schema (from the contract). Errors are returned as RFC 7807 problems. Uploaded photos are checked by magic bytes (JPEG, PNG or WebP) and a size limit (`SENSORSENSE_PHOTO_MAX_MB`). Their file names come from the server. | `contracts/`, `services/field/service.py` |
| Secrets | Secrets come only from the environment (SMTP password, webhook URL, `ANTHROPIC_API_KEY`). The REST connector resolves `env:NAME` references. No secret is in the repository or in config files. | `notify/`, `ingest/` |
| Serialisation | No pickle. Fitted models are stored as JSON and NumPy arrays. | `modelstore/` |
| Assistant | Report text written by the assistant passes a numbers guard: if it adds or changes figures, the template text is kept. Assistant output is labelled for review. | `reports/llm.py` |
| Supply chain | CI runs `pip-audit` and `npm audit --omit=dev --audit-level=critical` (shipped packages) on every push. | `.github/workflows/ci.yml` |

## What the operator must provide

- **TLS:** put the gateway behind a TLS-terminating proxy. The app itself serves plain HTTP.
- **Sign-on:** turn it on in every shared deployment:
  - `SENSORSENSE_AUTH=oidc`;
  - `SENSORSENSE_OIDC_ISSUER`, `SENSORSENSE_OIDC_AUDIENCE` and `SENSORSENSE_OIDC_CLIENT_ID`;
  - optional: `SENSORSENSE_OIDC_JWKS_URL`, `SENSORSENSE_OIDC_ROLES_CLAIM` (default `roles`;
    dotted paths such as `realm_access.roles` work), `SENSORSENSE_OIDC_ORG_CLAIM` (default
    `org`), `SENSORSENSE_OIDC_ALGORITHMS` (default `RS256`) and `SENSORSENSE_OIDC_SCOPE`.
- **Identity provider:**
  - register a public client (SPA) with the redirect URI `https://<host>/auth/callback`;
  - issue the app roles `viewer`, `engineer` and `admin`;
  - for multi-tenancy, add an organisation claim.
- **Organisation assignment:** existing assets and users without an organisation claim belong
  to the organisation `default`. Move an asset with `UPDATE asset SET org_id = '<org>' WHERE
  id = '<asset>'`.
- **Network exposure:** the gateway has no rate limiting. Limit request rates at the proxy.
- **CORS:** `SENSORSENSE_CORS_ORIGINS` defaults to the Vite dev server. Set it to your own
  origin, or leave it empty, in production.
- **Backups:** back up the database and the folders for reports, photos and models.
- **Process controls:** access reviews, incident response, change management, staff training,
  supplier assessments and risk assessment. These are organisational controls that any
  certification audits, and the software cannot provide them.

## Known limits

- **Access token storage:** the token is kept in the tab's `sessionStorage`, so an XSS bug could
  read it. There is no refresh token: when a token expires, the user signs in again. The offline
  field queue survives this, because it is stored in IndexedDB.
- **Tools that bypass sign-on:** the MCP server and the CLI run locally against the database
  and do not check tokens. Do not expose them on a network.
- **Stored files:** generated reports and inspection photos are not deleted automatically.
  Set a retention policy on those folders.
- **Dependency advisories:** react-router 6 has open advisories rated up to high (a ReDoS in
  route matching, and open redirects through user-controlled `<Link>` targets). The fix
  needs the v7 upgrade. SensorSense builds no navigation target from user input. Dev-only
  tooling (vite, esbuild, vitest) also has advisories; it does not ship in the build.
- **Encryption at rest:** encrypting stored data is left to the database and the disk.
