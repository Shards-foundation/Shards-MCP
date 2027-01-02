# Shards-MCP Cookbook — repeatable safe recipes

These recipes operate on a **local test gateway only** unless explicitly identified as read-only for HTTPS. Replace example IDs with actual IDs; use separate least-privilege tokens. Never copy production secrets into shell history, issues or model prompts.

## Recipe A — enrol and verify a read-only agent

Operator on gateway host:

```bash
mkdir -p "$HOME/.config/shards"
chmod 700 "$HOME/.config/shards"
shards-mcp-admin register --name doctor --provider cli \
  --scope agent:read \
  --token-file "$HOME/.config/shards/doctor.token"
shards-mcp-doctor --url http://127.0.0.1:8787 \
  --token-file "$HOME/.config/shards/doctor.token" --protocol both --json
```

Success: read-only identity displayed; no task modifications. If agent registration refuses a pre-existing file, **do not overwrite**; choose a new protected path.

## Recipe B — create and process one deterministic task

1. Register **creator** (`task:create` + `task:read`), **worker** (`agent:heartbeat` + `task:read` + `task:claim` + `task:update` + `checkpoint:write`) and **verifier** (`task:verify` + `task:read`) using the host CLI.
2. The operator stores each credential in a different permission-restricted file and knows the **creator and worker** IDs returned by registration. Set `SHARDS_CREATOR_AGENT_ID` and `SHARDS_WORKER_AGENT_ID` to those exact IDs, then grant that pair through the **local operator-only** CLI before submitting work:
 
```bash
shards-mcp-admin delegation-grant --creator "$SHARDS_CREATOR_AGENT_ID" --assignee "$SHARDS_WORKER_AGENT_ID"
shards-mcp-admin delegation-list
```

3. Creator submits via authenticated REST with its own credential (all example variables must be set in a protected interactive shell):

```bash
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $SHARDS_CREATOR_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"assignee\":\"$SHARDS_WORKER_AGENT_ID\",\"payload\":{\"action\":\"echo\",\"data\":\"hello\"},\"idempotency_key\":\"local-demo-001\"}" \
  http://127.0.0.1:8787/v1/tools/task_create
```

4. Worker process uses only `SHARDS_AGENT_TOKEN` (the worker's token) and `SHARDS_GATEWAY_URL`:

```bash
shards-worker --once
```

5. **Only task creator or assignee** (or the host operator) can inspect this task via `task_get`. A verifier with `task:read` alone cannot call `task_get` on another principal's task; the gateway returns `NOT_FOUND`. The worker's successful report remains `reported`.
6. The operator must explicitly classify the **real** creator, worker and verifier identities by independently established control relationship, and assign the reported task to the verifier **before** it can be approved. Obtain the actual task ID from the creation response and set the following variables in the protected operator shell (these examples are deliberately not real IDs):

```bash
SHARDS_TASK_ID="tsk_REPLACE_WITH_REAL_TASK_ID"
SHARDS_VERIFIER_AGENT_ID="agt_REPLACE_WITH_VERIFIER_ID"
shards-mcp-admin controller-set --agent-id "$SHARDS_CREATOR_AGENT_ID" --domain creator-control-a
shards-mcp-admin controller-set --agent-id "$SHARDS_WORKER_AGENT_ID" --domain worker-control-b
shards-mcp-admin controller-set --agent-id "$SHARDS_VERIFIER_AGENT_ID" --domain reviewer-control-c
shards-mcp-admin verifier-assign --task-id "$SHARDS_TASK_ID" --verifier "$SHARDS_VERIFIER_AGENT_ID"
```

7. Arrange a separately authorised result/evidence handoff to that operator-assigned reviewer. The reference worker does **not** automatically deliver that handoff, and no scope granted in step 1 authorises messaging: a `message_send` handoff additionally needs a sender holding `message:send` and the reviewer holding `message:read`, which the operator must grant explicitly. If those scopes are not granted, use a trusted out-of-band review channel instead. The reviewer must establish expected versus actual behaviour independently, not simply trust the worker's claim, then call `task_verify` with the exact task ID, approval decision and meaningful evidence. Until then the task remains `reported`. Control-domain labels are operator assertions, not proof of independent humans; see [the verifier policy](verifier-control-domains.md).

## Recipe C — diagnose without mutation

```bash
shards-mcp-doctor --protocol legacy --token-file "$HOME/.config/shards/doctor.token" --json
shards-mcp-doctor --protocol modern --token-file "$HOME/.config/shards/doctor.token" --json
```

Do not replace a failing modern check with silent legacy success. Record server identity, scope differences and redacted latency.

## Recipe D — preserve a portable backup

```bash
mkdir -p "$HOME/.config/shards/backups"
chmod 700 "$HOME/.config/shards/backups"
shards-mcp-admin backup --output "$HOME/.config/shards/backups/demo.sqlite"
shards-mcp-admin verify-snapshot --input "$HOME/.config/shards/backups/demo.sqlite"
```

The backup command requires the gateway's **real** operator-admin configuration; each output filename must be new. A local snapshot is not disaster recovery. Transfer encrypted off-host via your approved process and rehearse an offline restore.

## Recipe E — handle expired work

Run `shards-scheduler --once` (operator-only) to quarantine expired leases. Inspect downstream effects and review task audit/checkpoints. Only call `task_reconcile` when evidence supports `external_effects_checked=true`. Do **not** auto-retry an uncertain external trade, deployment or payment. If evidence is inconclusive, leave task blocked.

## Recipe F — revoke compromised identity

```bash
shards-mcp-admin revoke ACTUAL_AGENT_ID
```

Test old token denied; replace connector configuration, investigate data exposure and record audit. Never remove database rows to hide a compromise.

See [skills](../skills/README.md) for operator checklists, [demo](demo.md) for a self-contained test and [spec](specification.md) for supported contracts.
