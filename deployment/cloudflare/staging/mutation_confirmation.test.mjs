import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import {BASE_PRIVATE_NAMES, PUBLIC_NAMES} from '../release_gate_names.mjs';
import {Miniflare, createFetchMock} from 'miniflare';

const tenant = 'shards-internal';
const sender = 'hermes-local-agent';
const recipient = 'openclaw-local-agent';
const foreign = 'foreign-local-agent';
const created = '2026-12-02T00:00:00.000Z';
const message = {recipient_agent_id: recipient, body: 'Synthetic handoff', request_id: 'local-interop-request'};
const task = {assignee_agent_id: recipient, title: 'Synthetic task', input: {review: true}, request_id: message.request_id};
const scopes = JSON.stringify(['agent:identity', 'agent:list', 'task:read', 'message:send', 'message:read', 'task:create', 'task:claim', 'task:complete']);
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
        if (fault === 'task-lookup' && sql.startsWith('SELECT id,title,input_json,state,creator_id,assignee_id,created_at'))
          throw Error('D1_ERROR: local task lookup private canary');
        if (fault === 'eligibility' && sql.startsWith('SELECT id,scopes'))
          throw Error('D1_ERROR: local private eligibility canary');
        if (fault === 'audit-row-mismatch' && sql.startsWith('INSERT INTO audit_events'))
          sql = sql.replace('matched.id=?', 'matched.id=? AND 0');
        return db.prepare(sql);
      },
      async batch(statements) {
        const rows = await db.batch(statements);
        receipt = rows.map(row => row.meta.changes);
        if (fault === 'lost-receipt') throw Error('Synthetic lost D1 response after commit');
        if (fault === 'missing-audit-receipt') return [rows[0], {meta: rows[1].meta}, rows[2]];
        if (fault === 'missing-proof') return [rows[0], rows[1], {success: true, results: []}];
        if (fault === 'bad-proof-meta') rows[2].meta.changes = 1;
        if (fault === 'wrong-transition') rows[0].results[0].id = 'wrong-task';
        return rows;
      }
    };
    const response = await edge.fetch(request, {...env, EDGE_DB});
    if (receipt) response.headers.set('x-local-d1-changes', JSON.stringify(receipt));
    return response;
  }
};
`;

async function runtime(t, additionalAgents = []) {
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
  for (const [index, id] of [sender, recipient, foreign, ...additionalAgents].entries()) {
    const token = 'smcp_' + String(index + 1).repeat(64);
    credentials.set(id, token);
    await db.prepare('INSERT INTO agents(id,tenant_id,name,client,scopes,created_by,created_at) VALUES(?,?,?,?,?,?,?)')
      .bind(id, id === foreign ? 'foreign-tenant' : tenant, id, 'test', scopes, 'fixture', created).run();
    await db.prepare('INSERT INTO access_tokens(id,token_sha256,agent_id,created_at,expires_at) VALUES(?,?,?,?,?)')
      .bind('local-key-' + index, createHash('sha256').update(token).digest('hex'), id, created, '2099-12-01T00:00:00.000Z').run();
  }
  async function rpc(actor, method, params = {}, fault = '') {
    const response = await mf.dispatchFetch('https://mcp.shardsinc.co.uk/mcp', {
      method: 'POST',
      headers: {'content-type': 'application/json', 'x-local-fault': fault,
        ...(actor ? {authorization: 'Bearer ' + credentials.get(actor)} : {})},
      body: JSON.stringify({jsonrpc: '2.0', id: 1, method, params})
    });
    return response;
  }
  async function call(actor, name, args = {}, fault = '') {
    const response = await rpc(actor, 'tools/call', {name, arguments: args}, fault);
    assert.equal(response.status, 200);
    return {result: (await response.json()).result, changes: JSON.parse(response.headers.get('x-local-d1-changes'))};
  }
  const auditRows = async () => (await db.prepare('SELECT tenant_id,agent_id,action,object_id,status,created_at FROM audit_events ORDER BY object_id,action').all()).results;
  const counts = async () => [
    await db.prepare('SELECT count(*) AS n FROM agent_messages').first('n'),
    await db.prepare('SELECT count(*) AS n FROM agent_tasks').first('n'),
    (await auditRows()).length
  ];
  return {db, call, rpc, auditRows, counts};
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
    assert.deepEqual(response.changes, [1, 1, 0], JSON.stringify({mcp: response.result.content, persisted: await counts()}));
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
  assert.deepEqual(first?.changes, [1, 1, 0]);
  const id = first.result.structuredContent.id;
  assert.equal(duplicate?.result.structuredContent.id, id);
  if (duplicate.changes) assert.deepEqual(duplicate.changes, [0, 0, 0]);
  toolError(await call(sender, 'shards_task_claim', {task_id: id}), 'DENIED: Task unavailable, already claimed or not assigned');
  toolError(await call(foreign, 'shards_task_claim', {task_id: id}), 'DENIED: Task unavailable, already claimed or not assigned');
  assert.deepEqual((await call(foreign, 'shards_task_inbox')).result.structuredContent.tasks, []);
  const claimed = await call(recipient, 'shards_task_claim', {task_id: id});
  assert.deepEqual(claimed.changes, [1, 1, 0]);
  assert.equal(claimed.result.structuredContent.state, 'claimed');
  toolError(await call(recipient, 'shards_task_claim', {task_id: id}), 'DENIED: Task unavailable, already claimed or not assigned');
  const complete = {task_id: id, result: {done: true}};
  toolError(await call(sender, 'shards_task_complete', complete), 'DENIED: Task not claimed by this agent');
  toolError(await call(foreign, 'shards_task_complete', complete), 'DENIED: Task not claimed by this agent');
  const completed = await call(recipient, 'shards_task_complete', complete);
  assert.deepEqual(completed.changes, [1, 1, 0]);
  assert.equal(completed.result.structuredContent.state, 'completed');
  toolError(await call(recipient, 'shards_task_complete', {...complete, result: {done: false}}), 'DENIED: Task not claimed by this agent');
  const inbox = (await call(recipient, 'shards_task_inbox')).result.structuredContent;
  assert.deepEqual(inbox.tasks[0].result, complete.result);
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
  toolError(await call(sender, 'shards_task_create', task, 'audit-row-mismatch'), unavailable);
  assert.deepEqual(await counts(), [0, 0, 0]);
});

test('lost or malformed receipts stay unavailable until the same key proves a commit', async t => {
  const {call, counts} = await runtime(t);
  for (const [fault, error] of [['lost-receipt', unavailable], ['missing-audit-receipt', unconfirmed],
    ['missing-proof', unconfirmed], ['bad-proof-meta', unconfirmed]]) {
    const args = {...message, request_id: 'local-' + fault};
    const response = await call(sender, 'shards_message_send', args, fault);
    assert.deepEqual(response.changes, [1, 1, 0]);
    toolError(response, error);
    const replay = await call(sender, 'shards_message_send', args);
    assert.equal(replay.result.isError, false);
    assert.equal(replay.result.structuredContent.idempotent, true);
    assert.equal(replay.changes, null);
  }
  assert.deepEqual(await counts(), [4, 0, 4]);
});

test('malformed transition receipts stay unconfirmed and can be reconciled by inbox and audit', async t => {
  const {call, counts} = await runtime(t);
  const {id} = (await call(sender, 'shards_task_create', task)).result.structuredContent;
  const claim = {task_id: id};
  toolError(await call(recipient, 'shards_task_claim', claim, 'wrong-transition'), unconfirmed);
  const inbox = async () => (await call(recipient, 'shards_task_inbox')).result.structuredContent.tasks[0];
  const claimed = await inbox();
  assert.equal(claimed.id, id);
  assert.equal(claimed.state, 'claimed');
  const complete = {...claim, result: {done: true}};
  toolError(await call(recipient, 'shards_task_complete', complete, 'missing-proof'), unconfirmed);
  const completed = await inbox();
  assert.equal(completed.state, 'completed');
  assert.deepEqual(completed.result, complete.result);
  const {events} = (await call(recipient, 'shards_audit_tail')).result.structuredContent;
  assert.deepEqual(events.map(e => [e.action, e.object_id]).sort(), [['shards_task_claim', id], ['shards_task_complete', id]]);
  assert.deepEqual(await counts(), [0, 1, 3]);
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

test('a silent audit omission, deletion or relabelling rolls back all four mutations', async t => {
  const {db, call, auditRows, counts} = await runtime(t);
  const create = async key => (await call(sender, 'shards_task_create', {...task, request_id: key})).result.structuredContent.id;
  const queued = await create('queued-fixture');
  const claimed = await create('claimed-fixture');
  assert.equal((await call(recipient, 'shards_task_claim', {task_id: claimed})).result.isError, false);
  const tasks = async () => (await db.prepare('SELECT * FROM agent_tasks ORDER BY id').all()).results;
  const before = await tasks(), events = await auditRows();
  for (const trigger of [
    'BEFORE INSERT ON audit_events BEGIN SELECT RAISE(IGNORE); END',
    'AFTER INSERT ON audit_events BEGIN DELETE FROM audit_events WHERE id=NEW.id; END',
    "AFTER INSERT ON audit_events BEGIN UPDATE audit_events SET status='idempotent' WHERE id=NEW.id; END"
  ]) {
    await db.prepare('CREATE TRIGGER omit_audit ' + trigger).run();
    for (const [name, args] of [['shards_task_create', task], ['shards_message_send', message]]) {
      toolError(await call(sender, name, args), unavailable);
      assert.deepEqual(await counts(), [0, 2, 3]);
    }
    toolError(await call(recipient, 'shards_task_claim', {task_id: queued}), unavailable);
    toolError(await call(recipient, 'shards_task_complete', {task_id: claimed, result: {done: true}}), unavailable);
    assert.deepEqual(await tasks(), before);
    assert.deepEqual(await auditRows(), events);
    await db.prepare('DROP TRIGGER omit_audit').run();
  }
});

test('post-write changes to the requested target, payload or result abort the batch', async t => {
  const {db, call, counts} = await runtime(t);
  for (const [table, update, name, args] of [
    ['agent_messages', 'recipient_id=?', 'shards_message_send', message],
    ['agent_messages', 'body=?', 'shards_message_send', message],
    ['agent_tasks', 'assignee_id=?', 'shards_task_create', task],
    ['agent_tasks', 'title=?', 'shards_task_create', task]
  ]) {
    const changed = update.replace('?', "'" + foreign + "'");
    await db.prepare(`CREATE TRIGGER redirect AFTER INSERT ON ${table} BEGIN UPDATE ${table} SET ${changed} WHERE id=NEW.id; END`).run();
    toolError(await call(sender, name, args), unavailable);
    assert.deepEqual(await counts(), [0, 0, 0]);
    await db.prepare('DROP TRIGGER redirect').run();
  }
  const {id} = (await call(sender, 'shards_task_create', task)).result.structuredContent;
  assert.equal((await call(recipient, 'shards_task_claim', {task_id: id})).result.isError, false);
  await db.prepare("CREATE TRIGGER rewrite AFTER UPDATE OF state ON agent_tasks BEGIN UPDATE agent_tasks SET result_json='{}' WHERE id=NEW.id; END").run();
  toolError(await call(recipient, 'shards_task_complete', {task_id: id, result: {done: true}}), unavailable);
  const [stored] = (await call(recipient, 'shards_task_inbox')).result.structuredContent.tasks;
  assert.equal(stored.state, 'claimed');
  assert.equal(stored.result, null);
  assert.deepEqual(await counts(), [0, 1, 2]);
});

test('unrelated unique constraints surface as storage failures and leave no partial rows', async t => {
  const {db, call, counts} = await runtime(t);
  await db.prepare('CREATE UNIQUE INDEX local_title ON agent_tasks(title)').run();
  await db.prepare('CREATE UNIQUE INDEX local_body ON agent_messages(body)').run();
  for (const [name, args] of [['shards_task_create', task], ['shards_message_send', message]]) {
    const first = await call(sender, name, args);
    assert.equal(first.result.isError, false);
    toolError(await call(sender, name, {...args, request_id: 'new-local-key'}), unavailable);
    const replay = await call(sender, name, args);
    assert.equal(replay.result.structuredContent.id, first.result.structuredContent.id);
  }
  assert.deepEqual(await counts(), [1, 1, 2]);
});

test('unaudited historical task cannot be confirmed by another tenant, actor, action or object', async t => {
  const {db, call, counts} = await runtime(t);
  const id = 'historical-local-task';
  await db.prepare("INSERT INTO agent_tasks(id,tenant_id,creator_id,assignee_id,title,input_json,state,created_at,request_key) VALUES(?,?,?,?,?,?,'queued',?,?)")
    .bind(id, tenant, sender, recipient, task.title, JSON.stringify(task.input), created, task.request_id).run();
  toolError(await call(sender, 'shards_task_create', task), unconfirmed);
  const insert = db.prepare("INSERT INTO audit_events VALUES(?,?,?,?,?,'accepted',?)");
  await insert.bind('other-tenant', 'foreign-tenant', sender, 'shards_task_create', id, created).run();
  await insert.bind('other-actor', tenant, recipient, 'shards_task_create', id, created).run();
  await insert.bind('other-action', tenant, sender, 'shards_task_claim', id, created).run();
  await insert.bind('other-object', tenant, sender, 'shards_task_create', 'other', created).run();
  toolError(await call(sender, 'shards_task_create', task), unconfirmed);
  const {events} = (await call(sender, 'shards_audit_tail')).result.structuredContent;
  assert.deepEqual(events.map(e => [e.action, e.object_id]).sort(), [['shards_task_claim', id], ['shards_task_create', 'other']]);
  assert.deepEqual(await counts(), [0, 1, 4]);
});

test('request keys are scoped to tenant and actor, with one winner for concurrent sends', async t => {
  const {db, call, counts, auditRows} = await runtime(t);
  // Foreign rows deliberately reuse the local actor and key. Globally unique
  // principal IDs would otherwise mask a missing tenant filter on replay.
  await db.prepare("INSERT INTO agent_tasks(id,tenant_id,creator_id,assignee_id,title,input_json,state,created_at,request_key) VALUES(?,?,?,?,?,?,'queued',?,?)")
    .bind('canary-task', 'foreign-tenant', sender, foreign, 'other task', '{}', created, task.request_id).run();
  await db.prepare('INSERT INTO agent_messages(id,tenant_id,sender_id,recipient_id,body,created_at,request_key) VALUES(?,?,?,?,?,?,?)')
    .bind('canary-message', 'foreign-tenant', sender, foreign, 'other message', created, message.request_id).run();
  const ids = new Set();
  for (const actor of [sender, recipient, foreign]) {
    const args = {...message, recipient_agent_id: actor};
    const sends = await Promise.all([call(actor, 'shards_message_send', args), call(actor, 'shards_message_send', args)]);
    const rows = sends.map(s => s.result.structuredContent);
    assert.deepEqual(rows.map(r => r.idempotent).sort(), [false, true]);
    assert.equal(rows[0].id, rows[1].id);
    ids.add(rows[0].id);
    const job = {...task, assignee_agent_id: actor};
    const first = (await call(actor, 'shards_task_create', job)).result.structuredContent;
    assert.equal(first.idempotent, false);
    ids.add(first.id);
    toolError(await call(actor, 'shards_task_create', {...job, input: {review: false}}), 'DENIED: Task idempotency key conflict');
    const replay = await call(actor, 'shards_task_create', job);
    assert.deepEqual(replay.result.structuredContent, {...first, idempotent: true});
    const {events} = (await call(actor, 'shards_audit_tail')).result.structuredContent;
    assert.deepEqual(events.map(e => e.object_id).sort(), [rows[0].id, first.id].sort());
  }
  assert.equal(ids.size, 6);
  assert.deepEqual(await counts(), [4, 4, 6]);
  for (const row of await auditRows()) assert.equal(row.tenant_id, row.agent_id === foreign ? 'foreign-tenant' : tenant);
});

test('revoked and malformed grants fail closed before quota or activity, missing scopes deny writes', async t => {
  const {db, call, rpc, counts} = await runtime(t);
  const list = async actor => (await (await rpc(actor, 'tools/list')).json()).result.tools.map(tool => tool.name);
  assert.deepEqual((await list(null)).sort(), PUBLIC_NAMES);
  await db.prepare('UPDATE access_tokens SET revoked_at=? WHERE agent_id=?').bind(created, foreign).run();
  assert.equal((await rpc(foreign, 'tools/list')).status, 401);
  assert.equal((await rpc(foreign, 'tools/call', {name: 'shards_message_send', arguments: message})).status, 401);
  const update = db.prepare('UPDATE agents SET scopes=? WHERE id=?');
  for (const grant of ['{', 'null', '"task:create"', '["task:create"]', '["agent:identity","task:create",false]',
    '["agent:identity","task:create","*"]', '["agent:identity","task:create","task:create"]']) {
    await update.bind(grant, sender).run();
    assert.equal((await rpc(sender, 'tools/call', {name: 'shards_task_create', arguments: task})).status, 401);
  }
  assert.equal(await db.prepare('SELECT count(*) AS n FROM agent_connection_activity').first('n'), 0);
  assert.deepEqual((await list(recipient)).sort(), [...PUBLIC_NAMES, ...BASE_PRIVATE_NAMES].sort());
  await update.bind('["agent:identity"]', sender).run();
  assert.equal((await list(sender)).includes('shards_task_create'), false);
  const denied = await call(sender, 'shards_task_create', task);
  assert.equal(denied.result.isError, true);
  assert.match(denied.result.content[0].text, /^AUTH_REQUIRED:/);
  assert.equal(await db.prepare('SELECT count(*) FROM route_budgets').first('count(*)'), 0);
  assert.deepEqual(await counts(), [0, 0, 0]);
});

test('eligibility errors are sanitized and exhausted quota stops before eligibility', async t => {
  const {db, call, counts} = await runtime(t);
  for (const [name, args] of [['shards_task_create', task], ['shards_message_send', message]]) {
    toolError(await call(sender, name, args, 'eligibility'), unavailable);
    const key = sender + ':' + name;
    await db.prepare('UPDATE route_budgets SET used=1500 WHERE operation=?').bind(key).run();
    toolError(await call(sender, name, args, 'eligibility'), 'Agent daily quota exceeded or budget unavailable');
    assert.equal(await db.prepare('SELECT used FROM route_budgets WHERE operation=?').bind(key).first('used'), 1500);
  }
  assert.deepEqual(await counts(), [0, 0, 0]);
});

test('exact task lookup uses real D1 participant and tenant predicates and distinguishes storage failure', async t => {
  const observer = 'unrelated-local-agent';
  const {db, call, counts} = await runtime(t, [observer]);
  const createdTask = await call(sender, 'shards_task_create', task);
  assert.equal(createdTask.result.isError, false);
  const id = createdTask.result.structuredContent.id;
  const foreignTask = '11111111-1111-4111-8111-111111111111';
  const absent = '22222222-2222-4222-8222-222222222222';
  await db.prepare("INSERT INTO agent_tasks(id,tenant_id,creator_id,assignee_id,title,input_json,state,created_at,request_key) VALUES(?,?,?,?,?,?,'queued',?,?)")
    .bind(foreignTask,'foreign-tenant',sender,foreign,'foreign canary','{}',created,'local-task-get-canary').run();
  const before = await counts();
  const taskRows = async () => (await db.prepare('SELECT * FROM agent_tasks WHERE id IN (?,?) ORDER BY id').bind(id,foreignTask).all()).results;
  const beforeRows = await taskRows();
  assert.equal(beforeRows.length,2);
  for (const who of [sender,recipient]) {
    const read = await call(who,'shards_task_get',{task_id:id});
    assert.equal(read.result.isError,false);
    assert.equal(read.result.structuredContent.task.id,id);
    assert.deepEqual(read.result.structuredContent.task.input,task.input);
  }
  for (const [who,taskId] of [[observer,id],[foreign,id],[sender,foreignTask],[sender,absent]])
    toolError(await call(who,'shards_task_get',{task_id:taskId}),'DENIED: Task unavailable');
  toolError(await call(sender,'shards_task_get',{task_id:id},'task-lookup'),'UNAVAILABLE: Task storage unavailable');
  const anon = await call(null,'shards_task_get',{task_id:id});
  assert.equal(anon.result.isError,true);
  assert.match(anon.result.content[0].text,/^AUTH_REQUIRED:/);
  await db.prepare('UPDATE agents SET scopes=? WHERE id=?').bind('["agent:identity"]',observer).run();
  const denied = await call(observer,'shards_task_get',{task_id:id});
  assert.equal(denied.result.isError,true);
  assert.match(denied.result.content[0].text,/^AUTH_REQUIRED:/);
  assert.deepEqual(await counts(),before,'Lookup does not create or delete business rows or audit');
  assert.deepEqual(await taskRows(),beforeRows,'Lookup does not modify any target task field');
});
