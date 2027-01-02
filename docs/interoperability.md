# Shards-MCP interoperability and ChatGPT plugin gate

Shards-MCP is a governed communication gateway, not an OAuth identity provider
or a general-purpose shell executor. All tools run in the authenticated context
of an enrolled agent.

## Supported entry points

| Interface | Client type | Contract |
| --- | --- | --- |
| POST /mcp | Streamable HTTP MCP clients | MCP 2025-11-25 legacy and 2026-07-28 stateless tool-server subsets |
| shards-mcp-stdio | Local desktop and CLI MCP clients | Scoped token, forwarding to the gateway |
| POST /v1/tools/{name} | REST automation, reference worker | Same Shards policy and scopes |
| /a2a/agents/{id} | Delegating agents | Opt-in text-only A2A v1.0 subset |

The **agent_identity** tool returns the current principal's agent_id,
effective scopes and role (operator or agent). It does not return credentials,
enrol other agents or change permissions. Every authenticated agent may call it.

MCP exposes tools to an AI runtime; A2A delegates work between agents. These
interfaces must not be confused with unrestricted tool execution.

## HTTP protocol boundary and version support

The gateway supports two explicit wire eras on the same authenticated /mcp
endpoint: the established MCP 2025-11-25 handshake-based tool-server subset
and a stateless MCP 2026-07-28 tool-server subset. This is **not** a claim of
complete conformance to all optional MCP facilities or to other AI platforms.

For modern 2026 requests, clients omit initialize and initialized. Instead,
each POST MUST carry MCP-Protocol-Version: 2026-07-28, Mcp-Method: <method>,
and Mcp-Name: <tool> on tools/call. The JSON params._meta MUST include
io.modelcontextprotocol/protocolVersion: 2026-07-28 and an object
io.modelcontextprotocol/clientCapabilities. Header/body mismatches fail with
HTTP 400 and JSON-RPC -32020. Unsupported versions fail with -32022 listing
both supported revisions. Modern results contain resultType: complete and
the server identity in _meta. server/discover advertises only static tools.

Legacy 2025-11-25 requests continue to use initialize, notifications/initialized,
tools/list and tools/call. An absent version header remains accepted **only**
for the legacy path, preserving backward compatibility with earlier local
clients. Explicitly modern request metadata without a matching modern header
is rejected. Newer revisions and duplicate version headers fail closed.

**Modern scope limitations:** Only server/discover, tools/list and tools/call
are supported, with the same Shards permissions and audited dispatcher.
There is no resources/prompts subsystem, request-streaming, subscriptions/listen,
multi-round-trip elicitation, or MCP Tasks extension. The Shards domain task
tools are not the separate MCP Tasks extension. The pinned official Python
MCP SDK clients (2.0.0 and 2.3.0) are tested with both the legacy path and,
through `mode="auto"`, the 2026-07-28 tool subset, alongside dedicated
direct-HTTP security contract tests. These establish a narrow tool-server
interop envelope, **not** full 2026-era conformance certification.

HTTP POST requests with ambiguous duplicate Content-Length or Authorization
headers are rejected. Duplicate Origin headers are rejected even when the
first one appears allowlisted. Both HTTP and stdio also enforce a fixed
128-level JSON nesting limit before parsing, independent of interpreter
recursion behaviour. A string containing brackets does not consume this
structural depth budget. HTTP JSON payload bytes are strictly decoded as
UTF-8 before scanning; UTF-16/UTF-32 JSON bodies are refused rather than
allowing Python's byte-input JSON auto-detection to bypass depth checks. Payloads containing duplicate JSON object keys
are rejected rather than allowing last-key-wins ambiguity. JSON-RPC request
IDs must be a scalar string or number; null, booleans, arrays and objects
are invalid. notifications/initialized must not carry a request ID.

The dedicated protocol-hardening regressions run in regular CI discovery,
alongside the official MCP SDK interoperability test. This does not replace
real public HTTPS and OAuth interoperability testing.

## Cancellation semantics across clients

The scoped MCP/REST **task_cancel** tool requires task:cancel and lets the
original task creator or the operator cancel a queued task. The underlying
SQLite transaction serializes cancellation against worker claim; exactly one
operation can succeed. Repeated cancellation through MCP/REST is idempotent
and does not generate extra audit entries.

A2A v1 CancelTask accepts an id for a task routed to that A2A agent. It
requires task:cancel plus task:read, returns a Task with
TASK_STATE_CANCELED, and returns the protocol TaskNotCancelableError (-32002)
if the task was already cancelled or has been claimed. GetTask preserves
that terminal state. An unrelated agent cannot cancel another creator's task
and an id for a different A2A target is not accessible.

**This is queue cancellation, not execution cancellation.** Once a task is
running, reporting a successful cancellation would be unsafe: the worker may
already have called external systems. A failed, reported or completed task
is likewise not cancellable. Expired running leases remain blocked until the
operator reconciles potential external effects. No rollback is implied.

The concurrency and HTTP cancellation regression suite is included in CI
test discovery on all supported Python versions.

## Run the end-to-end checks

~~~bash
python -m pip install -e '.[oauth]' 'mcp==2.0.0'
python -m unittest discover -s tests -p 'test_gateway_e2e.py' -v
python -m unittest discover -s tests -v
~~~

The E2E suite opens real loopback HTTP connections and checks:

1. MCP initialize, ping, scoped discovery and identity.
2. Sender-to-recipient durable messaging, idempotency and recipient isolation.
3. Shared event publication and cursor polling.
4. A worker in a **separate Python process** claiming, checkpointing and
   reporting an assigned task via REST.
5. Denial of creator self-verification, followed by independent reviewer
   attestation and successful task completion.
6. Audit hash verification and state persistence through gateway restart.
7. A **separate stdio bridge process** checking tool visibility, scope denial
   and token revocation.

GitHub Actions runs this contract explicitly on Python 3.11, 3.12 and 3.13.
The existing official MCP SDK, OAuth JWT, concurrency and HTTP regression tests
also run in CI.

These are local functional E2E checks, not proof of a public, deployed,
production-certified integration.

## Desktop and CLI MCP clients

For a local gateway, have the operator register a separate agent for the IDE
with `shards-mcp-admin register --token-file` as described in the
[onboarding guide](agent-onboarding.md). Keep that file in a private directory
outside the project. A client that supports the `mcpServers` format can launch
the installed bridge with this configuration. Replace both absolute paths with
paths on the machine running the IDE.

```json
{
  "mcpServers": {
    "shards": {
      "command": "/absolute/path/to/venv/bin/shards-mcp-stdio",
      "env": {
        "SHARDS_GATEWAY_URL": "http://127.0.0.1:8787",
        "SHARDS_AGENT_TOKEN_FILE": "/absolute/path/to/ide-agent.token"
      }
    }
  }
}
```

Place the scoped file on the machine that runs the client, not on the gateway
host, and keep it outside the project workspace so it is never committed or
copied into a container image. The bridge reads the credential at startup;
restart it after replacing the file.

Credential-file support is deliberately narrow:

| Requirement | Enforced by |
| --- | --- |
| POSIX runtime with `O_NOFOLLOW` | The loader fails closed on any other platform, including Windows |
| Regular file, not a symlink or FIFO | Refused atomically at open time, not by a prior path check |
| Owner-only permissions (no group/world bits) | Refused when `st_mode & 0o077` is set |
| Owned by the current user | Refused when `st_uid` differs from the effective user |
| At most 4096 bytes, printable ASCII, one optional LF or CRLF | Refused otherwise |
| Exactly one credential source | Explicit selector plus `SHARDS_AGENT_TOKEN` or `SHARDS_AGENT_TOKEN_FILE` is refused |
| Not the bootstrap credential | The file must not resolve to `SHARDS_ADMIN_TOKEN_FILE` and must not equal a configured administrator secret |

The bootstrap-credential check is a client-side safeguard: it recognises only
administrator secrets configured in that process's environment. It cannot
identify an arbitrary bootstrap secret it was never shown, so the gateway
continues to enforce authority server-side and the operator must still issue a
distinct, narrowly scoped credential per client.

Windows ACLs are not inspected, so file credentials are unsupported there: a
client must use its own secret store with `SHARDS_AGENT_TOKEN`, or run the
bridge on a POSIX host. The path itself is not a confidentiality control;
treat the configured path as metadata that may appear in client configuration
and process listings.

After connecting, run `tools/list` and call `agent_identity`. Check the returned
agent ID and scopes against the registration receipt. Individual clients may
use different configuration formats.

## Scoped dual-protocol connection diagnostic

`shards-mcp-doctor --protocol legacy --json` tests the 2025-11-25
initialize/initialized and read-only identity lifecycle (default mode).
`shards-mcp-doctor --protocol modern --json` independently sends
2026-07-28 `server/discover`, `tools/list` and `tools/call` requests with
matching per-request metadata and HTTP routing headers. It verifies the
modern server advertises itself, that discovery and tool listing use
`cacheScope: private` with `ttlMs: 0`, and that the identity tool returns a
least-privilege enrolled agent.

`shards-mcp-doctor --protocol both --json` runs both contracts and refuses to
report success if principal identity, scopes or visible tool names disagree.
It never substitutes legacy compatibility for a failed modern check.
All modes use only scoped agent credentials, make no domain-state writes,
reject remote plaintext and cross-origin redirects, and cannot authenticate
with the bootstrap operator token. The report never contains an access token.

These diagnostics can also check remote HTTPS endpoints with a pre-provisioned
agent bearer token, but do **not** initiate OAuth authorization-code login,
refresh or public ChatGPT App Directory validation.

## Scoped A2A v1.0 read-only connection diagnostic

Use shards-a2a-doctor against an enrolled target agent to test the
authenticated Agent Card and the read-only GetTask JSON-RPC error
contract without creating any task:

~~~bash
shards-a2a-doctor --target-agent agt_REPLACE_WITH_ENROLLED_ID \
  --url http://127.0.0.1:8787 --token-file "$HOME/.config/shards/reader.token" --json
~~~

This verifies the caller is a scoped agent through the existing read-only MCP agent_identity contract, then requires agent:read and task:read on that credential;
it rejects admin tokens, non-loopback HTTP, redirects and malformed
response envelopes, missing bearer security requirements and invalid JSON-RPC error messages. The random GetTask probe must return task-not-found
rather than a successful task response or permission error. The
diagnostic cannot prove SendMessage/CancelTask, streaming, multi-turn
interoperability or full protocol conformance.

See [A2A read-only diagnostic](a2a-doctor.md) and the dedicated loopback
E2E suite (test_a2a_doctor.py), run on Python 3.11–3.15 in CI.

## ChatGPT / Codex remote plugin requirements

OpenAI's current guidance requires a stable publicly reachable **HTTPS**
Streamable HTTP endpoint (normally ending in /mcp) for public submission.
Authenticated plugins need a compatible OAuth 2.1 sign-in flow.

Shards-MCP currently verifies externally issued signed OAuth JWTs, maps a
verified subject to an enrolled Shards agent, and publishes OAuth protected
resource metadata. It is **not** an OAuth authorization server.

Before claiming compatibility with a live ChatGPT plugin:

1. Deploy /mcp behind a trusted TLS reverse proxy and retain private-only
   access to bootstrap secrets, metrics and administrative provisioning.
2. Configure a compatible OAuth authorization server; validate discovery,
   PKCE, consent, token exchange, audience, expiry and key rotation against
   the real client. Register the signed subject out-of-band with Shards.
3. Confirm the protected-resource metadata, WWW-Authenticate challenge and
   that supported scopes describe gateway-eligible permissions. OAuth grants
   are always intersected with agent enrolment scopes, never operator *.
4. Connect an actual ChatGPT or Codex client and validate tool discovery,
   read and write actions, denials, latency, reconnect and token refresh.
5. Verify monitoring, incident response and rollback; complete security and
   privacy documentation and publication review.

No publicly deployed endpoint, live identity provider, or successful ChatGPT
client connection is claimed here. A local test or temporary tunnel is not
evidence of public plugin readiness.

## Fail-closed properties to preserve

- Invalid/revoked credentials and wrong-audience tokens must be rejected.
- An OAuth scope claim cannot elevate beyond agent enrolment.
- Creator and worker may not approve their own task result.
- Expired leases are quarantined pending explicit external-effect reconciliation.
- Stdio stdout is JSON-RPC only; secrets must never enter model transcripts.
- Operator-only tools remain hidden and inaccessible to scoped agents.

See SECURITY.md, deploy/README.md and docs/roadmap.md for remaining gates.
