# Shards MCP — Operator Account Settings

**Scope:** The existing single-operator Cloudflare Access application at https://mcp.shardsinc.co.uk/manage. This is not a public multi-user identity product.

**Document status:** recovered and reconciled against the current `worker.js`, `schema.sql` and migrations during the PR #35/main reconciliation. Every route, limit and token format below is taken from the source in this branch; none of it is evidence that a deployment exists.

## Implemented features — live verification pending

**Release status: BLOCKED for production until the EU D1 migrations, signed operator session, real credential issuance/use/revocation and rollback gates have been evidenced.** Source tests do not prove a deployed feature.

| Section | Implemented in source (not independently live-verified) |
| --- | --- |
| Profile | Editable full name, provider-supplied identity email (read-only), local avatar upload |
| Avatar | Mobile resize to 96×96, magic-header validation, max 24,000 bytes decoded, D1 persistence |
| Appearance | System, dark, light and high-contrast modes persisted per account |
| Password / login methods | Cloudflare Access provider-managed; no fictitious password reset or social linking |
| 2FA | Managed by the IdP, **not confirmed/enrolled by Shards** |
| API/CLI credentials | 256-bit independent keys, single-use plaintext reveal, SHA-256 hash storage, read-only `account:read` scope, 30/90-day expiry and revocation |
| Connections | Actual owner-issued agent credentials and last authenticated MCP activity; no invented online status |
| SSH keys | Ed25519 public-key upload, fingerprint, list and removal; **does not grant host SSH login** |
| Skills | Per-operator SKILL.md registry: Markdown upload, public GitHub import, and read-only Shards catalogue browse; imported text is never executed |
| Delete account | Typed confirmation; local profile/SSH/skill deletion, owned key revocation, issued agent disabling and tombstone, preserving audit/history and external Cloudflare identity |

## Routes

Every account settings API is protected by the **operator** Cloudflare Access JWT audience, signature, issuer, subject and expiry. The Connect-app audience cannot be substituted. Mutations enforce same-origin JSON and bounded bodies.

### Account

- **GET /manage/api/account** — profile (including `revision`), provider-owned security descriptions, owned keys/SSH records and agent connection summaries; no bearer plaintext. Returns `connections.online_state: "not_tracked"` and the `limits` object.
- **PUT /manage/api/account/profile** — `full_name`, `theme` and a validated `avatar_data` URI or null, plus the caller's `revision`. Email cannot be overwritten. Bounded at 50,000 bytes.
- **POST /manage/api/account/keys** — `kind` (`api`/`cli`), `label`, `expires_days` (30 or 90 only) and a `request_id` idempotency key. Plaintext issued once only with fixed `account:read` scope. Replaying a `request_id` returns `409` with the existing key id and no plaintext.
- **DELETE /manage/api/account/keys/{id}** — revoke one owned key.
- **POST /manage/api/account/ssh** — `label` and an OpenSSH Ed25519 public key; no private key material accepted.
- **DELETE /manage/api/account/ssh/{id}** — remove one owned public key.
- **DELETE /manage/api/account** — confirmation text `DELETE MY SHARDS ACCOUNT`; transactional local deletion and owned-key/agent revocation. Repeating the call with the same confirmation on an already-deleted account returns `200` with `{deleted: true, idempotent: true, identity_provider_deleted: false, history_retained: true}`. Any other request against a deleted account returns `410`.
- **GET /v1/account/whoami** — bearer `smcp_api_` or `smcp_cli_` key, read-only identity response, updates `last_used_at` and writes a `key_used` audit row in one D1 batch; refuses expired/revoked keys and any scope other than `account:read`.

### Skills

- **GET /manage/api/skills** — every skill the caller has stored (Markdown uploads and GitHub imports alike), newest first, capped at 100, with the `limit`.
- **POST /manage/api/skills** — Markdown upload; `name`, optional `description`, `content` (20–65,000 code points).
- **GET /manage/api/skills/{id}** — one owned skill including content, marked `execution: "not_authorised"`.
- **DELETE /manage/api/skills/{id}** — remove one owned skill.
- **GET /manage/api/skills/catalog** — read-only browse of `Shards-foundation/shards-skills`, 24 items per page, with curated core workflows merged in.
- **POST /manage/api/skills/import** — import a public `github.com/.../blob/.../SKILL.md` URL; the raw file is fetched with a 65,000-byte cap and a 10-second timeout.

### Pages

`/manage/settings`, `/manage/settings.js`, `/manage/skills.js`, `/manage/connect-agents` and `/manage/connect-agents.js` are served inside the operator Access application.

## Credential format and limits

- Account key format: `smcp_` + `api` or `cli` + `_` + 64 lowercase hex characters (32 random bytes). Only the SHA-256 digest is stored; the listed `prefix` is the first 19 characters.
- Account keys are **not** agent tokens. They cannot enrol agents, send messages, execute agent tools or obtain shell access. `whoami` reports `can_call_agent_tools: false`.
- Active key cap: 50 per owner (enforced in SQL inside the insert, not only in the pre-check). SSH public key cap: 100. Skill cap: 100. Avatar cap: 24,000 decoded bytes.
- Agent tool credentials are separate, scope-selectable and issued on `/manage`; they are not interchangeable with account keys.

## Deployment / acceptance gates

1. Review the exact PR head, tests and independent security reviews. Retain the old deployed Worker version for rollback.
2. Back up the current EU D1 database and confirm recovery.
3. Apply the additive migrations to the existing Shards MCP D1 in order. Each only creates tables and indexes; none edits existing messages/tasks/agents:
   - `migrations/0002_operator_settings.sql` — `operator_accounts`, `operator_api_keys`, `operator_ssh_keys`
   - `migrations/0003_operator_skills.sql` — `operator_skills`
   - `migrations/0004_agent_connection_activity.sql` — `agent_connection_activity`
4. Verify tables and the current separate operator/Connect audience bindings.
5. Upload the exact reviewed Cloudflare Worker version with strict inheritance of `EDGE_DB`, `ACCESS_TEAM`, `ACCESS_AUD` and `CONNECT_ACCESS_AUD`.
6. Test that anonymous account APIs deny access, a real signed session can save profile/theme, issue and use a real read-only key, revoke it and observe denial. Also check `/mcp`, `/signin`, `/lab` and `/api/status`.
7. Do not delete a real account during a smoke test. Roll back the Worker to the pinned version if a regression occurs. Keep the new D1 tables to avoid destroying user data.

## Connection activity semantics

`agent_connection_activity` records `first_authenticated_at`, `last_authenticated_at` and `last_operation` when an agent token authenticates against `/mcp`. A receipt proves that a scoped token was used; it is **not** proof of process uptime, presence or the provenance of the caller's software. The account settings UI labels online state as unknown for this reason.

## Explicit product boundaries

The operator Cloudflare Access session duration is provider-configured and has not been independently verified for this release. Password updates, MFA enrolment, and Google/GitHub/Apple/Microsoft/Meta/Discord/OpenAI/Claude account linking require real IdP configuration and consent; they cannot be safely simulated by switches in the website. Email OTP alone is not proof of two-factor authentication. The current settings do not provide a public tenant signup system, active SSH login, server credentials management for external providers, browser device/session revocation, or complete third-party integrations.

**Account deletion removes Shards-owned local records and revokes owned Shards credentials, but does not remove an external Cloudflare identity or historical organisation audit/messages.** The local account tombstone prevents subsequent Shards operator-management API access.
