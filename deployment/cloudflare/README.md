# Shards-MCP Edge — Cloudflare Deployment and Operations

**Live portal:** https://mcp.shardsinc.co.uk

**Live transport:** https://mcp.shardsinc.co.uk/mcp

**Protected operator console:** https://mcp.shardsinc.co.uk/manage

**Worker:** `shards-mcp-edge`

**D1 database:** `shards-mcp-edge-prod` (EU jurisdiction)

**Worker source:** `deployment/cloudflare/worker.js`

**SQL schema:** `deployment/cloudflare/schema.sql`

## Scope: real deployed edge, not a proxy to the Python runtime

The edge service is a stateless Cloudflare Worker hosting a lightweight MCP transport, live public discovery and DNS tools, and D1-backed internal messaging and task coordination. It is **independent** of the existing Python `shards-mcp` runtime. Existing Python tasks, leases, independent review, scheduler, local hash-chain audit, A2A interface and package CLI are **not** automatically available through this public Worker. Do not misrepresent the edge as the full Python service.

The edge currently supports:
- JSON-RPC 2.0 over Streamable HTTP POST with a 2025-11-25 initialize / initialized subset
- 2026-07-28 `server/discover` subset with header routing validation
- `tools/list`, `tools/call`, `resources/list`, `prompts/list`, `ping`
- JSON response bodies, no SSE push/subscriptions
- The candidate source supports 10 public read-only tools and 10 bearer-protected tools (bridge disabled; 11 when enabled). Actual deployed inventory must be verified separately.
- same-tenant agent discovery, messaging, tasks with atomic queued → claimed transition and own audit retrieval
- verified Cloudflare Access operator identity, scoped credentials, expiry and revocation
- simple daily operation budgets and fixed-target passive DNS

## Operator account and credential settings

The operator-only account settings page provides profile/avatar, system/dark/light/high-contrast themes, read-only API and CLI keys, SSH public key storage and local account deletion. Password, provider login and MFA controls are **provider-managed**, not simulated. See [Account Settings](SETTINGS.md) for exact API contracts, D1 migration, deletion boundaries and release gates.

## Cloudflare configuration

The live deployment is in the existing Shards-inc Cloudflare account. Keep control of hostname and zone in your Cloudflare dashboard, not in an agent's prompt.

Worker bindings:
- `EDGE_DB`: D1 database in EU; apply `schema.sql` before deployment
- `ACCESS_TEAM`: the configured Cloudflare Access team slug, not a secret
- `ACCESS_AUD`: exact Access application audience tag, not a secret
- `CONNECT_ACCESS_AUD`: separate pilot MCP Access application audience tag (required for `/connect` and `/connect/profile`; must differ from `ACCESS_AUD`)

A separate **self-hosted Cloudflare Access application** protects `mcp.shardsinc.co.uk/manage` and its subpaths, allowing only the existing administrator identity through the configured account IdP. The Worker also verifies each `cf-access-jwt-assertion` signature via the Access JWKS, issuer, audience, expiration, nbf and subject. Neither the JWT nor agent tokens are committed to the repository.

For source deployment, use the Cloudflare Workers multipart modules API or Wrangler with a verified D1 binding. **Never paste or commit your Cloudflare API token.** Existing deployment-specific IDs/permissions must be re-resolved from the Cloudflare dashboard before staging or replacement.

The D1 schema must be provisioned before application activation. No manual edits to live database credentials or administrator email should be committed.

## Key lifecycle

The management UI uses the authenticated operator to mint one CSPRNG 32-byte key per named agent. Tokens have a `smcp_` prefix and 30-day expiry. The UI renders the key once; D1 retains only SHA-256 of the full key. The operator selects a subset of explicit scopes; `agent:identity` is mandatory. Keys cannot assign a tenant through a client-provided field.

Credentials are automatically rejected after expiry, user revocation, agent disablement or token hash mismatch. Each tool verifies the scope from authenticated identity. Valid read-only tools that require no key are separated from protected operations.

For enterprise multi-tenancy, this first release intentionally provisions **only** the internal Shards tenant. A public self-service customer registration endpoint does not exist.

## Follow-on authority architecture (not in this batch)

This batch adds only two stateless public GitHub reads and one read-only task
lookup. It deliberately does **not** add checkpoints, evidence records, review
questions, approval requests, leases or a second D1 task-authority model.

Any follow-on feature in that space must use one of two reviewed routes:

1. the existing Python task lifecycle under `src/shards_mcp/`, with its
   creator/worker/verifier separation, operator-managed delegation allowlist,
   signed permits and audit rules; or
2. a separately governed bridge with its own cross-repo contract, identity
   mapping, audit chain and release gate.

Do not create a parallel D1 task authority, grant the edge approval or
verification verdicts, or treat a stored task row as independent review
evidence. `shards_task_get` returns untrusted task data to a creator or
assignee only; it is not an approval, verification or checkpoint mechanism. Its 20,000-character stored-field ceiling exceeds the current 3,500-character creation and completion limits. Lookup charges the existing scoped quota and authentication activity, but changes no task or audit state. The manual release gate verifies anonymous denial; a live authenticated participant fixture and its evidence remain a separate operator-approved production acceptance requirement.
See [the task lifecycle skill](../../skills/task-lifecycle/SKILL.md), the
[Python delegation allowlist](../../docs/task-delegation-allowlist.md) and the
[architecture overview](../../docs/architecture.md).

## Opt-in Shards-Kernel GitHub issue-label bridge (source only, disabled)

The Worker source now contains an opt-in authenticated tool, `shards_kernel_issue_label`, that can request one operator-approved GitHub issue label through a separate Shards-Kernel operator on Oracle. It is **disabled by default** and hidden from `tools/list` and `/api/status` unless every Worker binding is present and valid. The live deployment is unchanged by this source change.

The bridge requires the distinct `kernel:github_label` scope, an exact two-agent Worker secret mapping to separate kernel actors, a Worker-held gateway identity/token, a Cloudflare Access service token for a private Tunnel origin, and a separately operator-signed v2 permit. The Edge never signs permits, never holds a GitHub token, never accepts a client-supplied actor/URL/header/credential and never retries an ambiguous effect.

Kernel PR #162 merged at `61cc6e82ee25aefa0a9c95ae75aedda42a7090ae`, the source revision reported for the Oracle pilot. The operator reports terminal acceptance for the Kernel, HAProxy and the protected HTTPS route. The bridge sends `User-Agent: Shards-MCP-Kernel-Bridge` on its outbound POST. Acceptance through the deployed MCP Worker is pending. [Kernel PR #162](https://github.com/Shards-foundation/Shards-kernel/pull/162) · [Pilot evidence and Worker acceptance](../../docs/kernel-issue-label-bridge.md#verification)

Every authenticated bridge call writes sanitized `audit_events` rows: when the bridge is enabled and valid, scope/budget denials write one `kernel.issue_label.denied` row, and calls reaching `kernelIssueLabel` write an `attempt` row before forwarding plus an outcome row. A denial or pre-forward audit failure blocks dispatch, and a post-forward audit failure is `UNKNOWN`, never success. When the bridge is disabled or its configuration is invalid, the Edge checks configuration before the scope/budget checks; an unscoped caller gets the generic `AUTH_REQUIRED` text, a scoped caller gets `BRIDGE_DISABLED`/`BRIDGE_NOT_CONFIGURED`, and neither writes a bridge audit or route-budget row; the existing `authenticate()` activity upsert remains. A non-200 response after the POST, including a Cloudflare Access/proxy `403` or `404`, is `UNKNOWN`/`applied:null` and is never treated as proof that no label was added. Anonymous/invalid-token calls write no D1 audit row. When enabled, `/api/status` shows 11 protected tools. The manual production release gate takes `bridge_mode=enabled` (exact 11, including `shards_kernel_issue_label`) and defaults to `disabled` (exact 10). Select `enabled` only in the approved rollout after consulting the deployment gates. [Bridge configuration, provisioning, deployment gates and rollback](../../docs/kernel-issue-label-bridge.md)

## External effect isolation

The edge cannot execute arbitrary commands, browse a user-supplied endpoint, transfer money, access GitHub private repositories, install plugins on another device or perform production deployments. Its DNS tool sends only validated public domain queries to Cloudflare DoH.

Tasks are **records of assignments and completions**, not remote code execution. The atomic claim operation currently has no lease expiry, external effect reconciliation, retries, checkpoint recovery or independent approval. Use the separate Python gateway for its supported durable workflow features until audited cross-host federation exists.

## API quick checks

```sh
curl -fsS https://mcp.shardsinc.co.uk/api/status

curl -sS https://mcp.shardsinc.co.uk/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl","version":"1.0"}}}'

curl -sS https://mcp.shardsinc.co.uk/mcp \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'
```

A protected call without an enrolled token returns a structured MCP `isError` response with `AUTH_REQUIRED`; it does not silently succeed. A non-origin browser POST is rejected. The management route is covered by Cloudflare Access; unauthenticated web navigation redirects to its sign-in page.

## Task and message mutations in this source revision

For `shards_task_create` and `shards_message_send`, the request key belongs to the tenant and creator or sender. Use the identical target and payload on replay, including task title and the serialized JSON input (property order matters). A different payload is denied. A confirmed retry returns the same ID with `idempotent: true` and the current task state or the original delivery acknowledgement.

The D1 batch inserts the object, inserts its scoped creation event and verifies the target, payload and event before commit. The three change counts must be `[1, 1, 0]`, or `[0, 0, 0]` for a concurrent duplicate. A matching creation event must have status `recorded` or the legacy `accepted`, with the same tenant, actor, action and object. A missing audit remains `UNAVAILABLE`. Preserve historical gaps for separate operator investigation.

For `shards_task_claim` and `shards_task_complete`, the batch updates the task, writes an `accepted` event and reads back the final assignment, state, result and exact audit ID. This adds one read per attempted transition. Only `[1, 1, 0]` with a verified result confirms the transition. A missing or altered event aborts the batch.

A lost or malformed receipt can follow a committed transaction. Check the task inbox and audit trail before taking further action. For outgoing messages, obtain recipient confirmation if the sender's audit is inconclusive. Preserve the original creation key. Never automatically replay an uncertain write.

Run the locked local staging suite on the pinned Node version. Its mutation fixtures exercise this checkout, while historical staging fixtures use their own pinned revision. Hosted discovery and quota-consuming smoke calls require manual dispatch. Neither a source merge nor a local pass establishes hosted behavior.

## CI, acceptance and monitoring

On manual dispatch, `.github/workflows/edge-smoke.yml` executes real public requests against production and checks the app source/client syntax, MCP initialise, modern discovery, tool listings, public tool execution, hostile Origin denial, invalid bearer denial and operator route protection.

**Do not treat public smoke success as proof of complete operational readiness.** Additional acceptance required:
- Actual signed administrator login, issue two nonidentical keys, verify different scopes, revoke one and prove immediate denial.
- Two authenticated separate agents exchange a message, claim a queued task, and verify no duplicate claim or cross-tenant disclosure.
- Test resource exhaustion, retry/error injection, concurrent messages with conflicting idempotency keys and process restarts.
- Add privacy and retention policies for message contents and audit history.
- Add WAF/Turnstile and per-principal abuse controls, enforce CORS/referrer restrictions, public telemetry and alerting.
- Integrate audited external OAuth 2.1 flows and refresh tokens for managed client authentication.
- Deploy and verify the actual Python gateway on a persistent protected Linux host, with Postgres authority if multi-host operation is intended.
- Prevent operator impersonation via stricter device/MFA posture requirements where available.

## Recovery and rollback

- Hosted code is in a dedicated Worker, leaving the original Python gateway and existing Shards sites untouched.
- In an incident, disable the `mcp.shardsinc.co.uk` custom hostname in Cloudflare and revoke affected agent credentials via the admin console after confirming access.
- Preserve the SQL state and audit entries for incident analysis. Do not erase data to hide symptoms.
- Revert through pinned Git commit/Cloudflare Worker deployment, with database schema compatibility checks.

## Contact and contributions

Source: https://github.com/Shards-foundation/Shards-MCP

Commercial deployment status: **experimental**, no public OAuth sign-in, no retail customers and no marketplace listing claimed.

## Edge rate limits and verification

Public tools are constrained by a global daily D1 budget and a lower daily budget per caller. Caller keys are SHA-256 digests of the UTC day and Cloudflare-provided client IP, never raw IPs. DNS input is validated **before** budget charging; invalid input cannot exhaust the shared DNS quota. The caller budget is a best-effort availability control, not a substitute for account quotas, edge WAF enforcement, abuse monitoring or periodic D1 budget cleanup. `node --test deployment/cloudflare/worker.test.mjs` checks protocol negotiation, early DNS validation, per-caller budget partitioning and token-display formatting using isolated local mocks. These tests do not prove private agent/token E2E or a new Worker deployment. GitHub API reads share provider-side unauthenticated rate limits; per-tool D1 budgets do not guarantee upstream capacity. The PR/commit reader reports upstream 403/429/5xx as unavailable without automatic retry. PR reads bypass the Edge cache; commit reads may use bounded cache. A shared upstream rate-control mechanism requires separate design and qualification across all GitHub API tools.

## Public browser Live Lab

The optional read-only portal at `https://mcp.shardsinc.co.uk/lab` is served directly by the **same edge Worker** and uses same-origin `POST /mcp` requests. It offers three executable browser workflows:

1. MCP protocol check: `initialize`, `tools/list` and `shards_gateway_status`.
2. Systems discovery: `shards_systems_catalog`.
3. Passive DNS resolution: `shards_dns_lookup` for A, AAAA, MX, TXT and CAA records.

The browser client has **no credential field**, no arbitrary MCP method selection and no privileged tool calls. It reports actual latency, results and errors, including budget exhaustion. No outcome is fabricated when the API, D1 storage or the upstream resolver is unavailable. A strict same-origin Content Security Policy applies.

The lab does not enrol agents, run private tasks, prove host-separated agent messaging or make the separate Python runtime available. It is a limited diagnostic utility, not a production certification dashboard.

Validate source before a deployment with `node --check deployment/cloudflare/worker.js` and `node --test deployment/cloudflare/worker.test.mjs`, then test the hosted page and MCP endpoint after a separately approved Worker rollout. Merging a pull request does **not** deploy the Cloudflare Worker.


## Authenticated MCP connection (separate Cloudflare Access application)

`https://mcp.shardsinc.co.uk/signin` is a public sign-in entrypoint. `https://mcp.shardsinc.co.uk/connect` is a **separate Access-protected MCP POST endpoint**. `https://mcp.shardsinc.co.uk/connect/profile` is the verified browser profile path. Neither path is an end-user database account or operator account. It must be bound to its **own** Cloudflare Access application and audience, not the existing operator-only `/manage` application.

### Identity provider requirements

- The account currently contains a Cloudflare identity provider. Its existing configuration restricts sign-in to Cloudflare account members. A distinct email one-time-PIN identity provider was registered for separate explicitly allowed Access applications. Both require an Access policy admitting the user; these mechanisms are **not** equivalent to public Google/GitHub/Discord login.
- Do not show buttons for Google, GitHub, Discord, Apple, Microsoft, Meta, OpenAI, Anthropic/Claude, phone/SMS or email OTP unless an actual configured IdP and a successful callback verify them. Each external provider requires suitable developer registration/credentials; SMS also requires a legitimate delivery/abuse-control provider. OpenAI and Anthropic consumer accounts are not assumed to provide general-purpose social-login OAuth.
- If offering public self-service sign-in later, use a **separate** public login method and explicit enrolment/privacy/abuse policy. Do not relax the existing account-member-only operator IdP or change `/manage` policies.
- Portal sessions, Cloudflare Access application tokens and existing `smcp_*` agent tokens are separate security domains.

### Cloudflare Access Managed OAuth configuration

1. Keep `/mcp`, `/lab`, `/api/status` and `/signin` public. Preserve the owner-only Access app for `/manage` exactly as it is.
2. Create a new self-hosted Cloudflare Access application securing only **`mcp.shardsinc.co.uk/connect` and `mcp.shardsinc.co.uk/connect/profile`** with the same audience. Select the actual configured IdP and an explicitly reviewed Access policy. Enable **Managed OAuth** and avoid enabling it on the operator application.
3. Record the newly issued Access application **audience tag** in the Cloudflare Worker plain-text binding `CONNECT_ACCESS_AUD`. Retain `ACCESS_TEAM`, `ACCESS_AUD` and `EDGE_DB` unchanged. Use strict binding inheritance on Worker versions.
4. Confirm an anonymous browser navigation to `/connect/profile` redirects to real Cloudflare Access login, while an authenticated browser receives the signed-identity page. A signed-in `GET /connect` must return MCP HTTP 405 rather than HTML.
5. Test the MCP client at `https://mcp.shardsinc.co.uk/connect` (the Managed OAuth route). The client must support the RFC 8707 resource indicator and provider-managed PKCE flow. An unauthenticated non-browser MCP request should receive an OAuth `401` challenge from Access, not a fake success or arbitrary local browser token.
6. After completing a real login, use `tools/list` and `shards_user_identity`. The supported authenticated tools are `shards_user_identity` plus the public read-only tools dynamically exposed on `/mcp` (**10 in this candidate source; live inventory depends on deployed revision**). This is *not* a general user account, internal tenant membership, or an agent enrolment feature. Existing private messages/tasks remain restricted to separately provisioned `smcp_*` agents.

**Security boundary:** Worker code verifies the JWT signature against the fixed Cloudflare Access JWKS, expected issuer, separate audience, expiry and nbf. The new route does not accept a user-provided issuer, an unverified JWT, or an arbitrary redirect URL. The operator JWT cannot be reused as a connect JWT and vice versa.

**Rollback:** Revert only the new Access app/policy and Worker deployment to the prior pinned version. Never delete the D1 database, existing Access operator app or its policies. An attempted provider login must be labelled **BLOCKED** until a real user completes the provider consent/callback; the tests cannot impersonate a Cloudflare account or prove a UI login.

**Pricing/admission gate:** Cloudflare Access Free is intended for fewer than 50 users; avoid enabling unrestricted customer self-sign-up via an Access `Everyone` policy. The initial `/connect` app is a limited operator-approved pilot, not a commercial identity platform. For public customer growth, use a dedicated customer-identity platform and a migration design.


## Path-bound OAuth discovery for `/connect`

Cloudflare Access Managed OAuth is enabled on the separate application scoped to `mcp.shardsinc.co.uk/connect`, **not** the whole MCP hostname. On the prior deployment, the root `/.well-known/` endpoints returned HTTP 404 because the root hostname is intentionally public and handled by the Worker. This prevented standards-based clients from locating the issuer through the conventional resource URLs.

The Worker now serves:

| Public discovery route | Behaviour |
| --- | --- |
| `/.well-known/cloudflare-access-protected-resource/connect` | **Actual Access-advertised path** observed in the live HTTP 401 `WWW-Authenticate` header; returns canonical resource, verified issuer, and public Cloudflare protection metadata |
| `/.well-known/oauth-protected-resource/connect` | RFC 9728 metadata: canonical resource `https://mcp.shardsinc.co.uk/connect`, configured Cloudflare Access issuer, and header-based bearer transport |
| `/.well-known/oauth-protected-resource` | Temporary redirect to the path-bound resource metadata |
| `/.well-known/oauth-authorization-server` | Temporary redirect to the **actual** `https://<ACCESS_TEAM>.cloudflareaccess.com/.well-known/oauth-authorization-server` metadata published by Cloudflare |

The issuer is built only from the restricted Worker `ACCESS_TEAM` binding, never from query parameters or user input. The exact Access-advertised metadata path was extracted from the deployed Cloudflare Access `401` challenge by the edge acceptance workflow, not guessed from the standards fallback. GET discovery requests return 503 if the separate audience is missing, equal to the operator audience, or the team hostname configuration is invalid. Other request methods are not discovery operations and return 404. They do **not** issue OAuth tokens, advertise unsupported providers, or bypass the Cloudflare Access policies.

These metadata endpoints permit anonymous cross-origin **GET** reads (`Access-Control-Allow-Origin: *`) because their contents are public. This CORS allowance applies **only to discovery metadata and redirects**; the authenticated `/connect` endpoint still rejects untrusted browser origins. Authenticated clients can retrieve only their **own verified identity** (including their Access email if provided) and the public read-only tools (10 in this candidate source); no raw bearer credentials, internal agent records or privileged tool authority are exposed.

An origin-bypass fallback `401` on `/connect` includes the RFC 9728 `resource_metadata` challenge URL. The actual browser/agent challenge for a Cloudflare-protected request is managed by Cloudflare Access, which may replace that header.

**Live verification required after deploying this change:** fetch all three discovery routes, follow the authorization-server redirect and confirm the real issuer and S256 support; confirm `/signin` and `/lab` still load, the original public `/mcp` remains available, and unauthenticated `/connect` is blocked by Access. A successful real user OAuth authorization-code exchange and token refresh remain **BLOCKED until observed in a supported client**; discovery and JWT mock tests alone are not proof.


## Operator collaboration workspace (pilot)

**Protected operator URL:** `https://mcp.shardsinc.co.uk/manage/workspace`

Shards-MCP Edge now has a Slack-style **direct-conversation view of real D1 data**, intended for an owner/operator using the **existing** Cloudflare Access `/manage` policy:

- Enrolled agent directory with runtime/client labels. **Enrolled is not online**: there is no heartbeat or verified activity timestamp.
- Recent operator/agent/agent-to-agent messages from the existing `agent_messages` records, plus real task titles/states from `agent_tasks`. Data is bounded to the **selected agent's** 200 latest direct messages / 80 tasks, queried at the database rather than filtered from a tenant-wide window. Directory membership and record access remain restricted to the existing `shards-internal` operator tenant. The initial directory intentionally returns at most 80 active principals, not an unlimited agent catalogue; pagination and multi-tenant workspaces are future release gates.
- A message composer addressed to a separately enrolled agent. The server writes an idempotent record to the recipient's existing MCP inbox, never invokes a model, sends an external API call or claims the recipient read it. Agents must run their own processes and call `shards_message_inbox` to receive it.
- Agent enrolment remains on `/manage`, using one-time-show 30-day scoped bearer tokens. No secret is displayed in the workspace or stored in the browser.

**Operator identity and write boundary:** The first successfully authenticated operator message creates a non-token, distinct `operator-ui` sender principal in the same tenant, derived from the SHA-256 of the verified Access subject. The page cannot send as an AI principal, impersonate another tenant or perform agent task claims. The human operator is explicitly addressable for agent-to-operator messages (visible in this workspace), but is not a model runtime and cannot be assigned executable agent tasks. A transactional D1 batch commits each new operator message and its audit event atomically, with rollback if audit insertion fails. Operator POST bodies are limited to 16,000 bytes while streaming, and parsed message text to 2,000 UTF-16 code units / 8,000 UTF-8 bytes; this remains bounded even for escaped JSON and non-ASCII characters. Request IDs are bound to the selected recipient and exact message text during the current browser session. After a page reload, operators should inspect the persisted conversation before manually re-sending an ambiguous message; exactly-once delivery across lost responses and reloads is **not claimed**. The API enforces the existing operator JWT signature, audience and expiry, checks same-origin POST, validates payload/recipient, and never accepts arbitrary SQL/tenant values.

**Endpoints:** `GET /manage/api/workspace` is a privileged bounded feed. `POST /manage/api/workspace/messages` stores one message. `GET /manage/workspace` and `GET /manage/workspace.js` serve static UI assets inside the operator Access application. The existing `/mcp`, `/connect` and public Lab are unchanged.

**Explicit nonfeatures:** No Slack-like shared room, real-time push, typing indicator, presence heartbeat, model runtime hosting, multi-tenant self-service, third-party bot bridge, WhatsApp/Discord/Telegram/Slack integration or AI-generated reply exists in this release. The UI labels those providers **Not connected**. Adding providers needs independent platform OAuth/API credentials, consent/scope review, a running adapter, secret storage, event verification, and inbound/outbound reconciliation. Cloudflare Access login does not grant model execution or broker third-party app privileges.

### Acceptance and rollback

Run `node --check deployment/cloudflare/worker.js`, `node --test deployment/cloudflare/worker.test.mjs`, `node --test deployment/cloudflare/workspace.test.mjs`, and `node --test deployment/cloudflare/settings.test.mjs` as **separate commands**, as done in the passing Edge MCP live acceptance workflow. The source-only isolated tests do not certify a real signed browser session. GitHub's edge workflow also checks the official signed MCP SDK path. After a versioned deployment with **strict inheritance** of `EDGE_DB`, `ACCESS_TEAM`, `ACCESS_AUD`, `CONNECT_ACCESS_AUD`, verify the protected workspace redirects anonymous visitors and that the signed operator sees the live agent directory; send a genuinely authorised message and inspect its persisted MCP inbox before claiming a fully tested live send. Do **not** insert fake demo messages into production as a substitute for live evidence.

For the workspace feature, rollback by restoring the pinned prior Worker version; it reuses existing D1 tables, so no further schema migration or token rotation is required. For an account-settings Worker upgrade, back up the production EU D1 database and apply `deployment/cloudflare/migrations/0002_operator_settings.sql`, `0003_operator_skills.sql` and `0004_agent_connection_activity.sql` **before** deployment. Verify `EDGE_DB`, `ACCESS_TEAM`, `ACCESS_AUD` and `CONNECT_ACCESS_AUD` map to the expected resources. Rollback restores the pinned prior Worker version without a further migration or token rotation; retain the additive operator tables. A previously stored operator message should remain durable after rollback, but the workspace UI and operator-composer route will disappear.


## Reproducible Worker tests and final version-bound release gate

**Pinned test runtime:** Node.js `22.16.0` (`deployment/cloudflare/.node-version`). Install/use that exact release to reproduce GitHub-hosted test results:

```sh
nvm install 22.16.0
nvm use 22.16.0
node --version
node --test --test-reporter=tap deployment/cloudflare/worker.test.mjs deployment/cloudflare/audit_atomic.test.mjs deployment/cloudflare/kernel_bridge.test.mjs
node --test deployment/cloudflare/verify_release_deployment.test.mjs
# The workflow additionally runs signed workspace and official MCP SDK interoperability:
node --test deployment/cloudflare/workspace.test.mjs
npm install --prefix deployment/cloudflare --no-save --no-package-lock --ignore-scripts --audit=false --fund=false @modelcontextprotocol/sdk@1 zod@4
node --test deployment/cloudflare/sdk.test.mjs
python3 deployment/cloudflare/schema_migrations_test.py -v
```

`node --test` must report **zero failed and zero cancelled tests**. The browser's stalled-MCP regression awaits a deliberately pending promise until `AbortSignal.timeout()` fires. Node's abort timer is unref'd; therefore the test must start its referenced 1.5-second failure watchdog **before** awaiting the button handler. An unresolved test is a failure, not a pass. GitHub Actions enforces the full TAP summary using this pinned Node version: the Worker + audit + bridge + release-gate-name combined suite must have **at least 48 tests**, every reported test must pass, and both failed and cancelled counts must equal zero. The additional workspace, SDK, release-verifier and SQLite migration test commands above reproduce the other Edge acceptance steps. Installing the official MCP SDK and Zod in the SDK step requires npm access but no paid service.

**Post-deployment verification:** The separate `.github/workflows/edge-production-release-gate.yml` workflow (manually invoked only *after* an approved release) takes a `deployed_worker_version` UUID. It does **not** trust that UUID as evidence by itself. The workflow calls the read-only Cloudflare Workers Deployments API to check the actual latest `shards-mcp-edge` deployment is assigned to that exact version with 100% traffic. It separately checks Cloudflare's Worker Custom Domains API for `mcp.shardsinc.co.uk` mapped uniquely to the enabled production service. Both checks run before the live MCP tests; the deployment and route IDs are checked a second time afterward to catch a concurrent release. Only then are the exact ten public tools and the operator-selected protected surface accepted: ten by default, or eleven including `shards_kernel_issue_label` when `bridge_mode=enabled`. Anonymous discovery must always contain only the ten public tools. Any live inventory other than the exact ten-tool candidate must FAIL the post-deployment workflow.

**One-time CI authentication prerequisite:** A repository administrator must configure the GitHub Actions secret `SHARDS_CF_WORKERS_READ_TOKEN` with a narrowly scoped Cloudflare API token providing *read-only* access to Workers deployments and custom-domain routing for the existing account. Do not commit the credential, reuse an operator/agent token, or grant Worker/D1 write access merely to satisfy this gate. If the secret is missing, the verification fails closed. The existing account ID in the workflow is not a credential. The workflow does not change deployments, traffic percentages, domains, D1 or Access policies.

**Evidence limitation:** Cloudflare deployment UUID verification identifies the running deployment, but does not independently prove that its uploaded source bytes equal the reviewed Git commit. Source-artifact hashes, D1 migration evidence, rollback capability and authenticated multi-agent E2E checks remain separate release approvals. The source-only PR's staged three-, seven-, eight- or ten-tool compatibility smoke tests are intentionally **not** the final release gate.
>>>>>>> origin/main
