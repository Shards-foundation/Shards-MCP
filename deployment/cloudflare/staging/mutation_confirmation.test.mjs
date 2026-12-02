import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import {Miniflare, createFetchMock} from 'miniflare';

const tenant = 'shards-internal';
const sender = 'hermes-local-agent';
const recipient = 'openclaw-local-agent';
const foreign = 'foreign-local-agent';
const created = '2026-12-02T00:00:00.000Z';
const message = {recipient_agent_id: recipient, body: 'Synthetic handoff', request_id: 'local-interop-request'};
const task = {assignee_agent_id: recipient, title: 'Synthetic task', input: {review: true}, request_id: message.request_id};
const scopes = JSON.stringify(['agent:identity', 'message:send', 'message:read', 'task:create', 'task:claim', 'task:complete']);
const worker = await readFile(new URL('../worker.js', import.meta.url), 'utf8');
const schema = await readFile(new URL('../schema.sql', import.meta.url), 'utf8');

// This wrapper runs only in Miniflare. The Worker still executes its own D1 statements.
const instrumentedWorker = worker.replace('export default {async fetch(', 'const edge = {async fetch(') + String.raw`
export default {
  async fetch(request, env) {
    const db = env.EDGE_DB;
    const fault = request.headers.get('x-local-fault');
    let receipt;
    const EDGE_DB = {
      prepare(sql) {
        if (fault === 'audit-row-mismatch' && sql.startsWith('INSERT INTO audit_events'))
          sql = sql.replace('matched.id=?', 'matched.id=? AND 0');
        return db.prepare(sql);
      },
      async batch(statements) {
        const rows = await db.batch(statements);
        receipt = rows.map(row => row.meta.changes);
        if (fault === 'lost-receipt') throw Error('Synthetic lost D1 response after commit');
        if (fault === 'missing-audit-receipt') return [rows[0], {meta: rows[1].meta}];
        return rows;
      }
    };
    const response = await edge.fetch(request, {...env, EDGE_DB});
    if (receipt) response.headers.set('x-local-d1-changes', JSON.stringify(receipt));
    return response;
  }
};
`;

async function runtime(t) {
  const fetchMock = createFetchMock();
  fetchMock.disableNetConnect();
  const mf = new Miniflare({
    modules: true, script: instrumentedWorker, compatibilityDate: '2025-06-18',
    d1Databases: ['EDGE_DB'], d1Persist: false, fetchMock
  });
  t.after(async () => {
    try { await mf.dispose(); }
    finally { await fetchMock.close(); }
  });
  const db = await mf.getD1Database('EDGE_DB');
  for (const sql of schema.replace(/^--.*$/gm, '').split(';').map(sql => sql.trim()).filter(Boolean))
    await db.prepare(sql).run();
  await db.prepare('INSERT INTO tenants(id,display_name,created_at) VALUES(?,?,?)').bind('foreign-tenant', 'Foreign fixture', created).run();
  const credentials = new Map();
  for (const [index, id] of [sender, recipient, foreign].entries()) {
    const token = 'smcp_' + String(index + 1).repeat(64);
    credentials.set(id, token);
    await db.prepare('INSERT INTO agents(id,tenant_id,name,client,scopes,created_by,created_at) VALUES(?,?,?,?,?,?,?)')
      .bind(id, id === foreign ? 'foreign-tenant' : tenant, id, 'test', scopes, 'fixture', created).run();
    await db.prepare('INSERT INTO access_tokens(id,token_sha256,agent_id,created_at,expires_at) VALUES(?,?,?,?,?)')
      .bind('local-key-' + index, createHash('sha256').update(token).digest('hex'), id, created, '2099-12-01T00:00:00.000Z').run();
  }
  async function call(actor, name, args = {}, fault = '') {
    const response = await mf.dispatchFetch('https://mcp.shardsinc.co.uk/mcp', {
      method: 'POST',
      headers: {'content-type': 'application/json', authorization: 'Bearer ' + credentials.get(actor), 'x-local-fault': fault},
      body: JSON.stringify({jsonrpc: '2.0', id: 1, method: 'tools/call', params: {name, arguments: args}})
    });
    assert.equal(response.status, 200);
    return {result: (await response.json()).result, changes: JSON.parse(response.headers.get('x-local-d1-changes'))};
  }
  const auditRows = async () => (await db.prepare('SELECT tenant_id,agent_id,action,object_id,status,created_at FROM audit_events ORDER BY object_id,action').all()).results;
  const counts = async () => [
    await db.prepare('SELECT count(*) AS n FROM agent_messages').first('n'),
    await db.prepare('SELECT count(*) AS n FROM agent_tasks').first('n'),
    (await auditRows()).length
  ];
  return {db, call, auditRows, counts};
}

const toolError = (response, text) => {
  assert.equal(response.result.isError, true);
  assert.deepEqual(response.result.content, [{type: 'text', text}]);
};
const unconfirmed = 'UNAVAILABLE: Atomic mutation or audit unconfirmed';
const unavailable = 'UNAVAILABLE: Atomic mutation or audit unavailable';

test('each independent sender commits one inbox row and one correctly bound audit', async t => {
  const {call, auditRows, counts} = await runtime(t);
  const directions = [[sender, recipient], [recipient, sender]];
  const evidence = [];
  for (const [from, to] of directions) {
    const args = {...message, recipient_agent_id: to};
    const response = await call(from, 'shards_message_send', args);
    const inbox = await call(to, 'shards_message_inbox');
    const [item] = inbox.result.structuredContent.messages;
    assert.equal(inbox.result.structuredContent.messages.length, 1);
    assert.equal(item.sender_id, from);
    evidence.push({from, item, response, args});
  }
  for (const {from, item, response, args} of evidence) {
    assert.deepEqual(response.changes, [1, 1], JSON.stringify({mcp: response.result.content, persisted: await counts()}));
    assert.equal(response.result.isError, false);
    assert.deepEqual(response.result.structuredContent, {id: item.id, delivered: true, idempotent: false});
    const audit = (await auditRows()).find(row => row.object_id === item.id);
    assert.ok(audit);
    assert.deepEqual(audit, {
      tenant_id: tenant, agent_id: from, action: 'shards_message_send',
      object_id: item.id, status: 'recorded', created_at: new Date(audit.created_at).toISOString()
    });
    const replay = await call(from, 'shards_message_send', args);
    assert.deepEqual(replay.result.structuredContent, {id: item.id, delivered: true, idempotent: true});
    toolError(await call(from, 'shards_message_send', {...args, body: 'Changed'}), 'DENIED: Idempotency key conflict');
  }
  toolError(await call(foreign, 'shards_message_send', message), 'DENIED: Recipient not enrolled in this tenant');
  assert.deepEqual((await call(foreign, 'shards_message_inbox')).result.structuredContent.messages, []);
  assert.deepEqual(await counts(), [2, 0, 2]);
});

test('task creation and owner-scoped transitions produce distinct audit records', async t => {
  const {call, auditRows, counts} = await runtime(t);
  const responses = await Promise.all([call(sender, 'shards_task_create', task), call(sender, 'shards_task_create', task)]);
  assert.ok(responses.every(response => response.result.isError === false), JSON.stringify(responses));
  const first = responses.find(response => !response.result.structuredContent.idempotent);
  const duplicate = responses.find(response => response.result.structuredContent.idempotent);
  assert.deepEqual(first?.changes, [1, 1]);
  const id = first.result.structuredContent.id;
  assert.equal(duplicate?.result.structuredContent.id, id);
  if (duplicate.changes) assert.deepEqual(duplicate.changes, [0, 0]);
  toolError(await call(sender, 'shards_task_claim', {task_id: id}), 'DENIED: Task unavailable, already claimed or not assigned');
  const claimed = await call(recipient, 'shards_task_claim', {task_id: id});
  assert.deepEqual(claimed.changes, [1, 1]);
  assert.equal(claimed.result.structuredContent.state, 'claimed');
  const completed = await call(recipient, 'shards_task_complete', {task_id: id, result: {done: true}});
  assert.deepEqual(completed.changes, [1, 1]);
  assert.equal(completed.result.structuredContent.state, 'completed');
  const replay = await call(sender, 'shards_task_create', task);
  assert.deepEqual(replay.result.structuredContent, {id, state: 'completed', idempotent: true});
  assert.deepEqual((await auditRows()).map(({tenant_id, agent_id, action, object_id, status}) => [tenant_id, agent_id, action, object_id, status]), [
    [tenant, recipient, 'shards_task_claim', id, 'accepted'],
    [tenant, recipient, 'shards_task_complete', id, 'accepted'],
    [tenant, sender, 'shards_task_create', id, 'recorded']
  ]);
  assert.deepEqual(await counts(), [0, 1, 3]);
});

test('mutation errors, audit errors and a missing audit match roll back', async t => {
  const {db, call, counts} = await runtime(t);
  await db.prepare("CREATE TRIGGER reject_message BEFORE INSERT ON agent_messages BEGIN SELECT RAISE(ABORT, 'local mutation failure'); END").run();
  toolError(await call(sender, 'shards_message_send', message), unavailable);
  assert.deepEqual(await counts(), [0, 0, 0]);
  await db.prepare('DROP TRIGGER reject_message').run();

  await db.prepare("CREATE TRIGGER reject_audit BEFORE INSERT ON audit_events BEGIN SELECT RAISE(ABORT, 'local audit failure'); END").run();
  toolError(await call(sender, 'shards_message_send', message), unavailable);
  toolError(await call(sender, 'shards_task_create', task), unavailable);
  assert.deepEqual(await counts(), [0, 0, 0]);
  await db.prepare('DROP TRIGGER reject_audit').run();
  toolError(await call(sender, 'shards_message_send', message, 'audit-row-mismatch'), unavailable);
  assert.deepEqual(await counts(), [0, 0, 0]);
});

test('lost or malformed receipts stay unavailable until the same key proves a commit', async t => {
  const {call, counts} = await runtime(t);
  for (const [fault, error] of [['lost-receipt', unavailable], ['missing-audit-receipt', unconfirmed]]) {
    const args = {...message, request_id: 'local-' + fault};
    const response = await call(sender, 'shards_message_send', args, fault);
    assert.deepEqual(response.changes, [1, 1]);
    toolError(response, error);
    const replay = await call(sender, 'shards_message_send', args);
    assert.equal(replay.result.isError, false);
    assert.equal(replay.result.structuredContent.idempotent, true);
    assert.equal(replay.changes, null);
  }
  assert.deepEqual(await counts(), [2, 0, 2]);
});

test('an old mutation without the matching creation audit stays unconfirmed', async t => {
  const {db, call, counts} = await runtime(t);
  const id = 'local-historical-message';
  await db.prepare('INSERT INTO agent_messages(id,tenant_id,sender_id,recipient_id,body,created_at,request_key) VALUES(?,?,?,?,?,?,?)')
    .bind(id, tenant, sender, recipient, message.body, created, message.request_id).run();
  toolError(await call(sender, 'shards_message_send', message), unconfirmed);
  const audit = db.prepare("INSERT INTO audit_events(id,tenant_id,agent_id,action,object_id,status,created_at) VALUES(?,?,?,'shards_message_send',?,?,?)");
  await audit.bind('local-wrong-actor-audit', tenant, recipient, id, 'accepted', created).run();
  await audit.bind('local-replay-audit', tenant, sender, id, 'idempotent', created).run();
  toolError(await call(sender, 'shards_message_send', message), unconfirmed);
  await audit.bind('local-creation-audit', tenant, sender, id, 'accepted', created).run();
  const replay = await call(sender, 'shards_message_send', message);
  assert.deepEqual(replay.result.structuredContent, {id, delivered: true, idempotent: true});
  assert.deepEqual(await counts(), [1, 0, 3]);
});
