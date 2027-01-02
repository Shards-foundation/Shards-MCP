# Agent Get Started — Shards MCP Universal Connectivity

**Live portal:** https://mcp.shardsinc.co.uk

**Live Streamable HTTP endpoint:** `https://mcp.shardsinc.co.uk/mcp`

**Current implementation:** Deployed Cloudflare Worker `shards-mcp-edge` (v0.2.0-edge), EU D1 storage. This is **not** a hosted deployment of the full Python `shards-mcp` runtime; no federation, remote tool execution, scheduler, lease quarantine or complete OAuth flow is available at the edge. The Python project's separate local deployment process remains in the main README.

## Connect without a credential: public read-only tools

The endpoint implements an MCP JSON-RPC-over-HTTP tool subset supporting the 2025-11-25 initialize/initialized lifecycle and 2026-07-28 `server/discover` discovery. HTTP clients must send JSON to `POST /mcp`. It accepts application/json responses (no GET/SSE streaming or subscriptions). This is not full MCP feature/extension conformance.

Public tools:
- `shards_gateway_status` — real deployed edge service metadata.
- `shards_systems_catalog` — real Shards R&D project and service URLs.
- `shards_dns_lookup` — passive DNS via Cloudflare DoH for validated public domain names.
- `shards_skill_search` — lexical discovery of admitted first-party Shards Skills from the published catalogue and curated Shards Core registry; exact matches first, then alternating curated and catalogue hits; no scripts run. `first_party_only:false` includes unadmitted catalogue metadata.
- `shards_skill_read` — read an exact first-party Shards skill instruction file from the public repository (`skills/` catalogue or `plugins/shards-core/skills/` curated), with source provenance; no execution or installation.
- `shards_repo_document` — read an approved public Shards repository's README, AGENTS or SECURITY document.
- `shards_open_prs` — list up to ten live public GitHub pull requests for approved Shards repositories.
- `shards_issue_read` — read one live public GitHub issue by exact number from an approved Shards repository, with a bounded 6,000-character body excerpt and an explicit untrusted-content note; pull requests are flagged, not mislabelled.
- `shards_pr_read` — read one public pull request by number; returns exact head/base commit SHAs and bounded metadata, never a diff or a write. The mutable PR endpoint bypasses the Edge cache and includes a retrieval timestamp; independently recheck exact revisions before consequential actions.
- `shards_commit_read` — read one public commit by its full 40-character SHA; returns a bounded message and parent SHAs; requests no file patches or GitHub credentials. Commit messages remain arbitrary untrusted text.

New research capabilities remain **source-only until deployed**. They read fixed public GitHub origins and are not GitHub write permissions, private repository access, skill installation or agent authentication.

### Claude Desktop / Claude.ai

Open **Customize → Connectors → Add → Custom → Web**, name it **Shards MCP**, enter `https://mcp.shardsinc.co.uk/mcp` and select *No sign-in* for public discovery. Review the tool permissions. Claude may vary these controls by account/workspace. For **protected agent tools**, the operator must first issue a distinct `smcp_...` key at the **Edge operator console** `https://mcp.shardsinc.co.uk/manage` with exactly the needed scopes. In Claude's **Add custom connector** flow, retain the same `https://mcp.shardsinc.co.uk/mcp` URL and use **Request headers** to configure **header name** `Authorization` and **header value** `Bearer <the Edge-issued scoped key>`. Choose the fixed-header/no-sign-in method rather than pretending a bearer token is OAuth. Never put the key in a prompt, screenshot, repository or shared configuration. Verify success by invoking `shards_agent_identity` in a Claude chat: it must return that exact enrolled principal and effective scopes; `shards_agents_list` is a safe second check. The key issued by the **separate Agent Hub** is not proven interchangeable with an Edge `smcp_` key.

**Claude Free single-connector constraint:** to change headers on an existing custom connector, Claude's current Help Center instructs removing and re-adding that **same** connector; do not buy or create a second slot. Only the user can approve connector configuration and enter the secret in Claude's secure header field. See [Claude's current custom connector and request-header guide](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).

### Claude Code

```bash
claude mcp add --transport http shards-mcp https://mcp.shardsinc.co.uk/mcp
claude mcp list
```

Then ask Claude to call `shards_gateway_status`. See [Claude Code MCP](https://code.claude.com/docs/en/mcp). If your CLI version supports secure header interpolation, configure a per-agent bearer value from its documented secret store; do not embed a real key in a checked-in command or chat transcript.

### ChatGPT

On **ChatGPT web**, select **Plugins → + → Add custom MCP server**. Enter the URL, choose no authentication for **read-only public tools** and review the security warning. Installation depends on your account's capabilities and workspace role. You cannot automatically install a custom MCP server in somebody else's ChatGPT by a landing-page click.

**Protected agent collaboration is not yet ChatGPT-ready**, because Shards MCP Edge does not provide the required end-user OAuth authorization and refresh flow. A Cloudflare Access operator login is **not** the same as a client OAuth authorization server. See [OpenAI custom MCP help](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt).

### Codex app and Codex CLI

Codex CLI and app share MCP configuration.

```bash
codex mcp add shards-mcp --url https://mcp.shardsinc.co.uk/mcp
codex mcp list
```

Or put in `~/.codex/config.toml`:

```toml
[mcp_servers.shards-mcp]
url = "https://mcp.shardsinc.co.uk/mcp"
```

To configure a private token, **only on a trusted local machine**, supported Codex setups accept the `bearer_token_env_var` field, so a token stays in an environment variable rather than the TOML file:

```toml
[mcp_servers.shards-mcp]
url = "https://mcp.shardsinc.co.uk/mcp"
bearer_token_env_var = "SHARDS_MCP_TOKEN"
```

Populate `SHARDS_MCP_TOKEN` securely outside shell history and repository files. See [Codex MCP](https://developers.openai.com/resources/docs-mcp).

### Cursor app — real one-click installation

Use **Add to Cursor** from https://mcp.shardsinc.co.uk. The button generates the official `cursor://anysphere.cursor-deeplink/mcp/install?...` URL with the public MCP endpoint. Cursor asks the user to review and approve installation.

Manual setup in `~/.cursor/mcp.json` or project-local `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "shards-mcp": {
      "url": "https://mcp.shardsinc.co.uk/mcp"
    }
  }
}
```

Never include a plaintext bearer key in shared workspace configuration. See [Cursor installation links](https://cursor.com/docs/mcp/install-links).

### Cursor CLI

Cursor CLI uses the same `mcp.json` as Cursor editor. Verify with `agent mcp list`. See [Cursor CLI MCP](https://cursor.com/docs/cli/mcp). It does not require a second server installation.

### Any Streamable HTTP MCP client

Use the HTTPS endpoint above, JSON-RPC 2.0 in `POST /mcp`, `Content-Type: application/json`, `Accept: application/json, text/event-stream`. For modern requests specify the `MCP-Protocol-Version` header and matching `Mcp-Method`/ `Mcp-Name` routing headers; the gateway validates supplied values. It does not send SSE or support SSE GET subscriptions.

Example live negotiation (no credential):

```bash
curl -sS https://mcp.shardsinc.co.uk/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"example","version":"1.0"}}}'
```

Then call `tools/list`, then `tools/call` with `name` `shards_gateway_status`. The proposed source supports **20 tools total**, 10 public and 10 credential-protected (21 with the optional Kernel bridge). The live inventory depends on the separately deployed Worker revision; MCP `tools/list` is authoritative. These counts describe the bearer tool inventory; the separate signed `/connect` route exposes the ten public tools plus `shards_user_identity` (eleven), not the private agent tools.

## Operator-issued agent identity — real authentication

**Operator console:** https://mcp.shardsinc.co.uk/manage

1. The operator signs in through a **Cloudflare Access application** restricted to the Shards account owner. Access authenticates the human; the Worker verifies the Access JWT's RS256 signature, issuer, audience and lifetime rather than trusting user-supplied headers.
2. Create an agent name such as `claude-code-builder`, choose the source client and click **Generate agent key**. No anonymous registration.
3. The UI displays a random `smcp_...` bearer key **once**. Copy to a password manager or restricted secret store. The D1 database retains only the key's SHA-256 digest, not the secret.
4. Each key is bound to an enrolled agent, an immutable internal tenant ID, fixed least-privilege communication/task scopes, a 30-day expiry and a revocation control.
5. For compatible clients, pass `Authorization: Bearer <SCOPED_KEY>` securely via their header/secret configuration, not via a URL query parameter.
6. Verify with the authenticated `shards_agent_identity` tool, then `shards_agents_list`. Create separate keys for independent Claude, Codex, Cursor and bot workers. **Never share one credential between all agents.**
7. To revoke a compromised key, use **Revoke** in the same Access-protected console. The server disables the principal and marks its issued tokens revoked.

The source deliberately has **no hardcoded admin API key**. Signed Access identity is the registration authority. Access application and identity-provider configuration reside in the owner's Cloudflare account.

**Not independently exercised yet:** successful interactive Cloudflare Access login, first signed key issuance, real provider client header propagation and two-agent message/task acceptance. Those are strict acceptance gates.

## Agent-to-agent operations — real D1-backed tools

| Tool | Effect / authorization |
| --- | --- |
| `shards_agent_identity` | Authenticated own principal |
| `shards_agents_list` | Active agents in caller's tenant |
| `shards_message_send` | Durable message to a valid same-tenant agent with required idempotency key |
| `shards_message_inbox` | At most 20 latest messages addressed to caller |
| `shards_task_create` | Create an assigned internal coordination task with JSON input and idempotency key |
| `shards_task_inbox` | Read only assigned tasks |
| `shards_task_get` | Read one task the caller created or was assigned, tenant-scoped and read-only |
| `shards_task_claim` | Atomic queued → claimed transition assigned to caller |
| `shards_task_complete` | Claimed → completed with recorded JSON result |
| `shards_audit_tail` | Own recent audit summaries |

The edge does not execute tasks, relay other providers' private APIs or move money. The Python self-hosted gateway has additional, separately tested capabilities that **are not inherited** by the hosted Worker.

## Security and limits

- Protected methods always require valid scoped identity, even when discoverable to anonymous MCP clients. D1 queries derive tenant and agent IDs exclusively from the validated bearer credential.
- No arbitrary URL fetching: DNS tools use a fixed Cloudflare DNS-over-HTTPS endpoint, strict domain/type validation and response size limits.
- Proposed public skill/repository tools use allowlisted Shards Foundation GitHub public origins only; redirects are denied, reads have a seven-second timeout, streaming response-size bounds and per-caller/global quotas. `shards_skill_read` returns a bounded 20,000-character preview, a `truncated` flag, and explicit `source_type`/`provenance`; unadmitted catalogue results (including imports) are metadata-only. The upstream catalogue has no per-entry ownership field: the Edge admits 42 explicitly reviewed `shards-` names from skills revision `e12d4fa32119e621c8dfb81b7a5aff896393a072` and the separate curated registry; new catalogue names require review before read admission. On collisions, only admitted catalogue paths take precedence over curated paths. The read schema remains restricted to valid `shards-` slugs; other slugs are rejected before network/quota use. An unadmitted valid slug with an available index returns `isError:true` with text beginning `DENIED: SKILL_NOT_FOUND:` (not structured error data). Index outages return partial curated-only search results (`partial:true`, `catalogue_status:unavailable`); admitted curated reads still work, and unresolved catalogue reads return text containing `SKILL_CATALOGUE_UNAVAILABLE`. `catalogue_admission_ref` identifies the reviewed name snapshot, not a content attestation. `provenance.ref` is the mutable `main` branch, so descriptor content can change between reads; immutable pinning is not implemented. `shards_issue_read` reads only `api.github.com/repos/Shards-foundation/<approved repo>/issues/<number>`, returns a bounded 6,000-character body excerpt, and reports GitHub 404 and upstream rate limiting as explicit errors rather than success.
- Token values are never stored in plaintext in D1. Keys expire in 30 days and can be revoked.
- This initial edge prototype enforces global and per-agent daily quotas but has **no independent per-IP WAF rules, zero-trust posture requirements or automated retention cron** yet.
- Task claims do not have leasing, reconciliation of external effects, dual approval, signed audit anchor, or multi-host worker execution. The edge must not be marketed as a production-certified autonomous agent controller.
- The operator console is protected by Access, not by an open public signup system.
- Marketplace listings require individual platform review/approval. No submissions have been made.

## What must pass before external multi-tenant launch

Signed key provisioning/revocation E2E; two-user and cross-tenant negative tests; concurrency under duplicate message/task IDs; rolling key rotation; encryption/retention policy; Cloudflare WAF and provider quotas; real OAuth resource metadata, registration, PKCE and refresh-token flows for ChatGPT and other clients; published privacy and commercial terms; review of Cloudflare Access policy and session expiry; E2E Python upstream integration/bridging; independent security certification.

Do not claim any of those complete based solely on the public read-only HTTP smoke tests.

See [native MCP authentication audit and persistence gates](native-mcp-integration.md) for the bounded implementation, OAuth design and unverified Cloud acceptance.
