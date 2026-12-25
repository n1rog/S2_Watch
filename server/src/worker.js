// S2 Watch network server: a Cloudflare Worker with a D1 database, on the free plan.
//
// It knows who the members are and holds their messages until collected. It can't read the
// messages: each copy of S2 Watch encrypts them for their recipients before sending. Every
// request is signed with the sender's own key; there are no passwords.
//
// It is built never to need a paid plan: it estimates the day's use, tells S2 Watch to check
// less often as the free limits come closer, caps message size, members and each member's
// sending, and deletes messages once collected.

const VERSION = 1;

// Cloudflare's free plan, per day (UTC).
const FREE = { requests: 100000, writes: 100000 };

const LIMITS = {
  maxMembers: 100,
  maxPending: 50,
  pendingPerSource: 3,         // requests waiting from one internet address (an IPv6 /64)
  maxEnvelope: 65536,          // bytes: a long message, or an event with its reports
  maxRecipients: 50,
  sendsPerDay: 200,            // per member
  // D1 allows 100 values per query; a batch of ids plus the member's own fits under it.
  inboxBatch: 90,
  idsPerRequest: 90,
  retentionDays: 30,
  clockSkew: 300,              // seconds a request's time may differ from the server's
  refusedWait: 86400,          // a refused request may be made again a day later
  refusedKeptDays: 30,         // a refused request is forgotten after this
  stopSendingAt: 0.95,         // of a free limit: keep the rest for collecting and the administrator
};

const SAMPLE = 10;             // use is counted on about one request in ten

const CALL = /^[A-Z0-9]{1,3}[0-9][A-Z0-9]{0,4}(\/[A-Z0-9]{1,4})?$/;
const MESSAGE_ID = /^[A-Za-z0-9-]{8,64}$/;

// ---------------------------------------------------------------------------- helpers

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

class Refusal extends Error {
  constructor(status, code, message, extra = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.extra = extra;
  }
}

function refuse(status, code, message, extra = {}) {
  throw new Refusal(status, code, message, extra);
}

function now() {
  return Math.floor(Date.now() / 1000);
}

function today(seconds = now()) {
  return new Date(seconds * 1000).toISOString().slice(0, 10);
}

function decodeBase64(text) {
  const binary = atob(text);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

function isKey(text) {
  if (typeof text !== "string" || text.length > 64) return false;
  try {
    return decodeBase64(text).length === 32;
  } catch {
    return false;
  }
}

async function sha256Hex(bytes) {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("");
}

async function importVerifyKey(raw) {
  try {
    return await crypto.subtle.importKey("raw", raw, { name: "Ed25519" }, false, ["verify"]);
  } catch {
    // Older Workers runtimes name it this way.
    return await crypto.subtle.importKey("raw", raw, { name: "NODE-ED25519", namedCurve: "NODE-ED25519" },
      false, ["verify"]);
  }
}

async function verifySignature(publicKey, signature, text) {
  try {
    const key = await importVerifyKey(decodeBase64(publicKey));
    const algorithm = key.algorithm.name === "Ed25519" ? { name: "Ed25519" } : { name: "NODE-ED25519" };
    return await crypto.subtle.verify(algorithm, key, decodeBase64(signature), new TextEncoder().encode(text));
  } catch {
    return false;
  }
}

function parseBody(body) {
  if (!body.length) return {};
  try {
    const data = JSON.parse(new TextDecoder().decode(body));
    if (data && typeof data === "object" && !Array.isArray(data)) return data;
  } catch {
    // fall through
  }
  refuse(400, "bad_request", "The request body isn't valid JSON.");
}

function cleanText(value, limit) {
  return typeof value === "string" ? value.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, limit) : "";
}

function callList(values, limit) {
  if (!Array.isArray(values)) refuse(400, "bad_request", "A list of call signs is required.");
  const calls = [...new Set(values.map((value) => String(value).trim().toUpperCase()))];
  if (!calls.length || calls.length > limit) refuse(400, "bad_request", `Between 1 and ${limit} call signs.`);
  for (const call of calls) if (!CALL.test(call)) refuse(400, "bad_request", `Not a call sign: ${call}`);
  return calls;
}

function idList(values) {
  if (!Array.isArray(values) || values.length > LIMITS.idsPerRequest) {
    refuse(400, "bad_request", `A list of at most ${LIMITS.idsPerRequest} message ids is required.`);
  }
  const ids = [...new Set(values.map(String))];
  for (const id of ids) if (!MESSAGE_ID.test(id)) refuse(400, "bad_request", "Not a message id.");
  return ids;
}

function placeholders(count, start = 1) {
  return Array.from({ length: count }, (_, i) => `?${i + start}`).join(",");
}

// ---------------------------------------------------------------------------- state

// Where a join request came from, as a keyed hash: enough to limit how many requests one
// address can leave waiting, without keeping the address. Cleared once the request is decided.
async function requestSource(env, request) {
  let address = (request.headers.get("cf-connecting-ip") || "").trim().toLowerCase();
  if (!address) return "";
  if (address.includes(":")) {
    // IPv6: one connection usually has a whole /64, so count the /64.
    const [head] = address.split("::");
    address = head.split(":").slice(0, 4).join(":") + "::/64";
  }
  let salt = await setting(env, "source_salt");
  if (!salt) {
    salt = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
    await env.DB.prepare("INSERT OR IGNORE INTO settings (key, value) VALUES ('source_salt', ?1)").bind(salt).run();
    salt = await setting(env, "source_salt", salt);
  }
  return (await sha256Hex(new TextEncoder().encode(`S2SRC1\n${salt}\n${address}`))).slice(0, 32);
}

async function checkSource(env, source, call) {
  if (!source) return;
  const waiting = await env.DB.prepare(
    "SELECT COUNT(*) AS n FROM members WHERE request_source = ?1 AND call != ?2 "
    + "AND (status = 'pending' OR pending_sign_key IS NOT NULL)",
  ).bind(source, call).first();
  if (waiting.n >= LIMITS.pendingPerSource) {
    refuse(429, "busy", "Too many requests are waiting from this internet address; try again once they are decided.");
  }
}

async function setting(env, key, fallback = "") {
  const row = await env.DB.prepare("SELECT value FROM settings WHERE key = ?1").bind(key).first();
  return row ? row.value : fallback;
}

async function usageToday(env) {
  const row = await env.DB.prepare("SELECT requests, writes FROM usage WHERE day = ?1").bind(today()).first();
  return { day: today(), requests: row ? row.requests : 0, writes: row ? row.writes : 0 };
}

function busyness(usage) {
  return Math.max(usage.requests / FREE.requests, usage.writes / FREE.writes);
}

// How often each copy of S2 Watch should check in: less often as the free limits come closer.
function pollSeconds(usage) {
  const ratio = busyness(usage);
  return ratio >= 0.8 ? 600 : ratio >= 0.6 ? 300 : 120;
}

async function track(env, written) {
  if (Math.random() * SAMPLE >= 1) return;
  await env.DB.prepare(
    "INSERT INTO usage (day, requests, writes) VALUES (?1, ?2, ?3) "
    + "ON CONFLICT(day) DO UPDATE SET requests = requests + ?2, writes = writes + ?3",
  ).bind(today(), SAMPLE, written * SAMPLE + 1).run();
}

// ---------------------------------------------------------------------------- authentication

// Every request carries the sender's call sign, the time and an Ed25519 signature over
// "S2NET1\n<METHOD>\n<path?query>\n<time>\n<sha256 of the body>".
async function authenticate(request, url, body) {
  const call = (request.headers.get("x-s2-call") || "").toUpperCase();
  const time = Number(request.headers.get("x-s2-time"));
  const signature = request.headers.get("x-s2-signature") || "";
  if (!CALL.test(call) || !Number.isInteger(time) || !signature) {
    refuse(401, "unsigned", "The request isn't signed.");
  }
  if (Math.abs(now() - time) > LIMITS.clockSkew) {
    refuse(401, "clock", "This computer's clock is more than 5 minutes off; correct it and try again.");
  }
  const text = `S2NET1\n${request.method}\n${url.pathname}${url.search}\n${time}\n${await sha256Hex(body)}`;
  return { call, check: (key) => verifySignature(key, signature, text) };
}

async function memberOf(env, auth) {
  const member = await env.DB.prepare("SELECT * FROM members WHERE call = ?1").bind(auth.call).first();
  if (member && await auth.check(member.sign_key)) return { member, keys: "current" };
  if (member && member.pending_sign_key && await auth.check(member.pending_sign_key)) {
    return { member, keys: "pending" };
  }
  refuse(401, "unknown", "This computer isn't a member of the network. Request to join first.");
}

function requireMember(found) {
  if (found.keys !== "current" || found.member.status !== "approved") {
    refuse(403, "not_member", "Not an approved member of the network.",
      { status: found.keys === "pending" ? "pending" : found.member.status });
  }
  return found.member;
}

async function requireOpen(env) {
  if (await setting(env, "paused") === "1") {
    refuse(503, "paused", "The network is paused by its administrator.", { paused: true });
  }
}

async function noteSeen(env, member, context) {
  const result = await env.DB.prepare(
    "UPDATE members SET last_seen = ?1 WHERE call = ?2 AND (last_seen IS NULL OR last_seen < ?3)",
  ).bind(now(), member.call, now() - 900).run();
  context.written += result.meta.changes || 0;
}

// ---------------------------------------------------------------------------- member requests

async function join(env, auth, data, context, request) {
  if (String(data.call || "").toUpperCase() !== auth.call) refuse(400, "bad_request", "The call sign doesn't match.");
  if (!isKey(data.sign_key) || !isKey(data.box_key)) refuse(400, "bad_request", "Keys are missing.");
  if (!await auth.check(data.sign_key)) refuse(401, "bad_signature", "The request isn't signed by these keys.");
  const name = cleanText(data.name, 60);
  const note = cleanText(data.note, 300);
  const setupCode = typeof data.setup_code === "string" ? data.setup_code.trim() : "";
  const time = now();
  const existing = await env.DB.prepare("SELECT * FROM members WHERE call = ?1").bind(auth.call).first();
  const unchanged = existing && existing.status === "approved"
    && (existing.sign_key === data.sign_key || existing.pending_sign_key === data.sign_key);
  const source = setupCode || unchanged ? "" : await requestSource(env, request);
  if (!setupCode && !unchanged) await checkSource(env, source, auth.call);

  if (!existing) {
    const admins = await env.DB.prepare("SELECT COUNT(*) AS n FROM members WHERE admin = 1").first();
    if (setupCode) {
      if (!env.SETUP_CODE || setupCode !== env.SETUP_CODE || admins.n > 0) {
        refuse(403, "bad_setup_code", admins.n > 0
          ? "The network already has its administrator; leave the setup code empty."
          : "That setup code is wrong.");
      }
      await env.DB.prepare(
        "INSERT INTO members (call, name, note, sign_key, box_key, status, admin, requested_at, decided_at) "
        + "VALUES (?1, ?2, ?3, ?4, ?5, 'approved', 1, ?6, ?6)",
      ).bind(auth.call, name, note, data.sign_key, data.box_key, time).run();
      context.written += 1;
      return { status: "approved", admin: true };
    }
    const pending = await env.DB.prepare("SELECT COUNT(*) AS n FROM members WHERE status = 'pending'").first();
    if (pending.n >= LIMITS.maxPending) refuse(429, "busy", "Too many requests are waiting; try again later.");
    await env.DB.prepare(
      "INSERT INTO members (call, name, note, sign_key, box_key, status, requested_at, request_source) "
      + "VALUES (?1, ?2, ?3, ?4, ?5, 'pending', ?6, ?7)",
    ).bind(auth.call, name, note, data.sign_key, data.box_key, time, source).run();
    context.written += 1;
    return { status: "pending" };
  }

  if (existing.status === "revoked") refuse(403, "revoked", "This call sign's membership was revoked.");
  const sameKeys = existing.sign_key === data.sign_key && existing.box_key === data.box_key;
  if (existing.status === "refused") {
    const waited = time - (existing.decided_at || 0);
    if (waited < LIMITS.refusedWait) {
      refuse(429, "refused", "The administrator refused this request; it can be made again a day later.");
    }
  }
  if (sameKeys && existing.status === "approved") return { status: "approved", admin: !!existing.admin };
  if (existing.status === "approved") {
    // A member on a new computer: the administrator approves the new keys.
    if (existing.pending_sign_key === data.sign_key) return { status: "pending", key_change: true };
    await env.DB.prepare(
      "UPDATE members SET pending_sign_key = ?2, pending_box_key = ?3, requested_at = ?4, note = ?5, "
      + "request_source = ?6 WHERE call = ?1",
    ).bind(auth.call, data.sign_key, data.box_key, time, note, source).run();
    context.written += 1;
    return { status: "pending", key_change: true };
  }
  await env.DB.prepare(
    "UPDATE members SET sign_key = ?2, box_key = ?3, name = ?4, note = ?5, status = 'pending', "
    + "requested_at = ?6, decided_at = NULL, request_source = ?7 WHERE call = ?1",
  ).bind(auth.call, data.sign_key, data.box_key, name, note, time, source).run();
  context.written += 1;
  return { status: "pending" };
}

async function status(env, found) {
  const usage = await usageToday(env);
  const keyChange = found.keys === "pending";
  return {
    call: found.member.call,
    status: keyChange ? "pending" : found.member.status,
    key_change: keyChange,
    // Someone asked to replace this member's keys (a new computer, or someone else in their name).
    key_change_requested: !keyChange && !!found.member.pending_sign_key,
    admin: !keyChange && !!found.member.admin && found.member.status === "approved",
    paused: await setting(env, "paused") === "1",
    poll_seconds: pollSeconds(usage),
    server_time: now(),
    version: VERSION,
  };
}

async function members(env) {
  const rows = await env.DB.prepare(
    "SELECT call, name, sign_key, box_key, admin FROM members WHERE status = 'approved' ORDER BY call",
  ).all();
  return { members: rows.results.map((row) => ({ ...row, admin: !!row.admin })) };
}

async function send(env, member, data, context) {
  const id = String(data.id || "");
  if (!MESSAGE_ID.test(id)) refuse(400, "bad_request", "Not a message id.");
  const recipients = callList(data.recipients, LIMITS.maxRecipients).filter((call) => call !== member.call);
  if (!recipients.length) refuse(400, "bad_request", "No recipients.");
  const envelope = typeof data.envelope === "string" ? data.envelope : JSON.stringify(data.envelope || null);
  if (new TextEncoder().encode(envelope).length > LIMITS.maxEnvelope) {
    refuse(413, "too_large", `A message may be at most ${LIMITS.maxEnvelope / 1024} KB.`);
  }
  const existing = await env.DB.prepare("SELECT sender FROM messages WHERE id = ?1").bind(id).first();
  if (existing) {
    if (existing.sender !== member.call) refuse(409, "duplicate", "That message id is taken.");
    return { id, duplicate: true };
  }
  if (busyness(await usageToday(env)) >= LIMITS.stopSendingAt) {
    refuse(429, "free_limit", "The network is near its free daily limit; messages wait until 00:00 UTC.",
      { retry_after: "00:00 UTC" });
  }
  const known = await env.DB.prepare(
    `SELECT call FROM members WHERE status = 'approved' AND call IN (${placeholders(recipients.length)})`,
  ).bind(...recipients).all();
  const approved = new Set(known.results.map((row) => row.call));
  const unknown = recipients.filter((call) => !approved.has(call));
  if (unknown.length) refuse(400, "unknown_recipient", `Not members: ${unknown.join(", ")}`, { unknown });
  const sent = await env.DB.prepare(
    "INSERT INTO sends (call, day, n) VALUES (?1, ?2, 1) ON CONFLICT(call, day) DO UPDATE SET n = n + 1 RETURNING n",
  ).bind(member.call, today()).first();
  context.written += 1;
  if (sent.n > LIMITS.sendsPerDay) {
    refuse(429, "send_limit", `At most ${LIMITS.sendsPerDay} messages a day per member; try again after 00:00 UTC.`);
  }
  const time = now();
  await env.DB.batch([
    env.DB.prepare("INSERT INTO messages (id, sender, created_at, envelope) VALUES (?1, ?2, ?3, ?4)")
      .bind(id, member.call, time, envelope),
    ...recipients.map((call) => env.DB.prepare("INSERT INTO deliveries (message_id, recipient) VALUES (?1, ?2)")
      .bind(id, call)),
  ]);
  context.written += 1 + recipients.length;
  return { id, created_at: time, recipients };
}

async function inbox(env, member) {
  const rows = await env.DB.prepare(
    "SELECT m.id, m.sender, m.created_at, m.envelope FROM deliveries d JOIN messages m ON m.id = d.message_id "
    + "WHERE d.recipient = ?1 AND d.delivered_at IS NULL ORDER BY m.created_at LIMIT ?2",
  ).bind(member.call, LIMITS.inboxBatch).all();
  return { messages: rows.results, poll_seconds: pollSeconds(await usageToday(env)) };
}

async function acknowledge(env, member, data, context) {
  const ids = idList(data.ids);
  if (!ids.length) return { acknowledged: 0 };
  const marks = placeholders(ids.length, 3);
  const results = await env.DB.batch([
    env.DB.prepare(`UPDATE deliveries SET delivered_at = ?1 WHERE recipient = ?2 AND delivered_at IS NULL `
      + `AND message_id IN (${marks})`).bind(now(), member.call, ...ids),
    // Collected by everyone: nothing is kept.
    env.DB.prepare(`DELETE FROM messages WHERE id IN (${placeholders(ids.length)}) AND NOT EXISTS `
      + "(SELECT 1 FROM deliveries d WHERE d.message_id = messages.id AND d.delivered_at IS NULL)").bind(...ids),
    env.DB.prepare(`DELETE FROM deliveries WHERE message_id IN (${placeholders(ids.length)}) AND NOT EXISTS `
      + "(SELECT 1 FROM messages m WHERE m.id = deliveries.message_id)").bind(...ids),
  ]);
  context.written += results.reduce((sum, result) => sum + (result.meta.changes || 0), 0);
  return { acknowledged: results[0].meta.changes || 0 };
}

// Which of this member's messages are still waiting to be collected, and by whom. A message
// that is gone was collected by everyone (or expired after 30 days).
async function receipts(env, member, data) {
  const ids = idList(data.ids);
  if (!ids.length) return { waiting: {}, done: [] };
  const rows = await env.DB.prepare(
    "SELECT d.message_id, d.recipient, d.delivered_at FROM deliveries d JOIN messages m ON m.id = d.message_id "
    + `WHERE m.sender = ?1 AND m.id IN (${placeholders(ids.length, 2)})`,
  ).bind(member.call, ...ids).all();
  const waiting = {};
  const present = new Set();
  for (const row of rows.results) {
    present.add(row.message_id);
    waiting[row.message_id] = waiting[row.message_id] || [];
    if (row.delivered_at === null) waiting[row.message_id].push(row.recipient);
  }
  return { waiting, done: ids.filter((id) => !present.has(id)) };
}

// ---------------------------------------------------------------------------- administrator

function requireAdmin(found) {
  const member = requireMember(found);
  if (!member.admin) refuse(403, "not_admin", "Only the network's administrator can do that.");
  return member;
}

async function overview(env) {
  const rows = await env.DB.prepare(
    "SELECT call, name, note, status, admin, requested_at, decided_at, last_seen, sign_key, box_key, "
    + "pending_sign_key, pending_box_key FROM members ORDER BY call",
  ).all();
  const requests = [];
  const list = [];
  for (const row of rows.results) {
    if (row.status === "pending") {
      requests.push({ call: row.call, name: row.name, note: row.note, requested_at: row.requested_at,
        sign_key: row.sign_key, box_key: row.box_key, key_change: false });
    } else if (row.pending_sign_key) {
      requests.push({ call: row.call, name: row.name, note: row.note, requested_at: row.requested_at,
        sign_key: row.pending_sign_key, box_key: row.pending_box_key, key_change: true });
    }
    if (row.status !== "pending") {
      list.push({ call: row.call, name: row.name, status: row.status, admin: !!row.admin,
        decided_at: row.decided_at, last_seen: row.last_seen, sign_key: row.sign_key,
        box_key: row.box_key });
    }
  }
  const usage = await usageToday(env);
  const waiting = await env.DB.prepare("SELECT COUNT(*) AS n FROM deliveries WHERE delivered_at IS NULL").first();
  return {
    requests,
    members: list,
    paused: await setting(env, "paused") === "1",
    usage: { ...usage, free_requests: FREE.requests, free_writes: FREE.writes, poll_seconds: pollSeconds(usage) },
    limits: LIMITS,
    approved: list.filter((row) => row.status === "approved").length,
    waiting_deliveries: waiting.n,
  };
}

async function decide(env, admin, data, context) {
  const call = String(data.call || "").toUpperCase();
  const action = String(data.action || "");
  const member = await env.DB.prepare("SELECT * FROM members WHERE call = ?1").bind(call).first();
  if (!member) refuse(404, "not_found", `${call} isn't on the list.`);
  if (call === admin.call && action !== "approve") refuse(400, "self", "The administrator can't change their own membership.");
  if (action === "approve") {
    // Approve exactly the keys the administrator compared: a request made again in the
    // meantime (by someone else, in the member's name) replaces them, and isn't approved.
    const shown = member.pending_sign_key || (member.status === "pending" ? member.sign_key : null);
    if (shown && data.sign_key !== shown) {
      refuse(409, "changed", `${call}'s request changed since you looked at it. Refresh, and compare the new `
        + "station code with them before approving.");
    }
  }
  const time = now();
  let statement;
  if (action === "approve" && member.pending_sign_key) {
    statement = env.DB.prepare("UPDATE members SET sign_key = pending_sign_key, box_key = pending_box_key, "
      + "pending_sign_key = NULL, pending_box_key = NULL, request_source = NULL, decided_at = ?2 WHERE call = ?1")
      .bind(call, time);
  } else if (action === "approve" && member.status === "pending") {
    const approved = await env.DB.prepare("SELECT COUNT(*) AS n FROM members WHERE status = 'approved'").first();
    if (approved.n >= LIMITS.maxMembers) {
      refuse(409, "full", `The network has its ${LIMITS.maxMembers} members, the most the free plan is sized for.`);
    }
    statement = env.DB.prepare("UPDATE members SET status = 'approved', request_source = NULL, decided_at = ?2 "
      + "WHERE call = ?1").bind(call, time);
  } else if (action === "refuse" && member.pending_sign_key) {
    statement = env.DB.prepare("UPDATE members SET pending_sign_key = NULL, pending_box_key = NULL, "
      + "request_source = NULL WHERE call = ?1").bind(call);
  } else if (action === "refuse" && member.status === "pending") {
    statement = env.DB.prepare("UPDATE members SET status = 'refused', request_source = NULL, decided_at = ?2 "
      + "WHERE call = ?1").bind(call, time);
  } else if (action === "revoke" && member.status === "approved") {
    statement = env.DB.prepare("UPDATE members SET status = 'revoked', pending_sign_key = NULL, "
      + "pending_box_key = NULL, decided_at = ?2 WHERE call = ?1").bind(call, time);
  } else if (action === "restore" && member.status === "revoked") {
    statement = env.DB.prepare("UPDATE members SET status = 'approved', decided_at = ?2 WHERE call = ?1").bind(call, time);
  } else if (action === "remove" && member.status !== "approved") {
    // Off the list entirely: a refused or revoked call sign may then ask to join again.
    statement = env.DB.prepare("DELETE FROM members WHERE call = ?1").bind(call);
  } else {
    refuse(400, "bad_action", `Can't ${action} ${call} (${member.status}).`);
  }
  await statement.run();
  context.written += 1;
  return { call, action };
}

// Refuse many requests at once (a flood of made-up ones): those the administrator listed and
// still waiting. New members become refused; requests for new keys are dropped.
async function refuseMany(env, admin, data, context) {
  const calls = callList(data.calls, LIMITS.maxPending + LIMITS.maxMembers).filter((call) => call !== admin.call);
  if (!calls.length) return { refused: 0 };
  const marks = placeholders(calls.length, 2);
  const results = await env.DB.batch([
    env.DB.prepare(`UPDATE members SET status = 'refused', request_source = NULL, decided_at = ?1 `
      + `WHERE status = 'pending' AND call IN (${marks})`).bind(now(), ...calls),
    env.DB.prepare(`UPDATE members SET pending_sign_key = NULL, pending_box_key = NULL, request_source = NULL `
      + `WHERE pending_sign_key IS NOT NULL AND call IN (${placeholders(calls.length)})`).bind(...calls),
  ]);
  const refused = results.reduce((sum, result) => sum + (result.meta.changes || 0), 0);
  context.written += refused;
  return { refused };
}

async function pause(env, data, context) {
  await env.DB.prepare("INSERT INTO settings (key, value) VALUES ('paused', ?1) "
    + "ON CONFLICT(key) DO UPDATE SET value = ?1").bind(data.paused ? "1" : "0").run();
  context.written += 1;
  return { paused: !!data.paused };
}

// ---------------------------------------------------------------------------- daily cleanup

async function cleanup(env) {
  const expired = now() - LIMITS.retentionDays * 86400;
  await env.DB.batch([
    env.DB.prepare("DELETE FROM deliveries WHERE message_id IN (SELECT id FROM messages WHERE created_at < ?1)")
      .bind(expired),
    env.DB.prepare("DELETE FROM messages WHERE created_at < ?1").bind(expired),
    env.DB.prepare("DELETE FROM deliveries WHERE message_id NOT IN (SELECT id FROM messages)"),
    env.DB.prepare("DELETE FROM sends WHERE day < ?1").bind(today(now() - 2 * 86400)),
    env.DB.prepare("DELETE FROM usage WHERE day < ?1").bind(today(now() - 40 * 86400)),
    env.DB.prepare("DELETE FROM members WHERE status = 'refused' AND decided_at < ?1")
      .bind(now() - LIMITS.refusedKeptDays * 86400),
  ]);
}

// ---------------------------------------------------------------------------- routing

const ROUTES = {
  "POST /v1/join": async (env, auth, data, context, request) => join(env, auth, data, context, request),
  "GET /v1/status": async (env, auth) => status(env, await memberOf(env, auth)),
  "GET /v1/members": async (env, auth, data, context) => {
    const member = requireMember(await memberOf(env, auth));
    await requireOpen(env);
    await noteSeen(env, member, context);
    return members(env);
  },
  "POST /v1/messages": async (env, auth, data, context) => {
    const member = requireMember(await memberOf(env, auth));
    await requireOpen(env);
    return send(env, member, data, context);
  },
  "GET /v1/inbox": async (env, auth, data, context) => {
    const member = requireMember(await memberOf(env, auth));
    await requireOpen(env);
    await noteSeen(env, member, context);
    return inbox(env, member);
  },
  "POST /v1/ack": async (env, auth, data, context) => {
    const member = requireMember(await memberOf(env, auth));
    await requireOpen(env);
    return acknowledge(env, member, data, context);
  },
  "POST /v1/receipts": async (env, auth, data) => {
    const member = requireMember(await memberOf(env, auth));
    await requireOpen(env);
    return receipts(env, member, data);
  },
  // The administrator's requests work while the network is paused.
  "GET /v1/admin/overview": async (env, auth) => {
    requireAdmin(await memberOf(env, auth));
    return overview(env);
  },
  "POST /v1/admin/decide": async (env, auth, data, context) =>
    decide(env, requireAdmin(await memberOf(env, auth)), data, context),
  "POST /v1/admin/refuse-many": async (env, auth, data, context) =>
    refuseMany(env, requireAdmin(await memberOf(env, auth)), data, context),
  "POST /v1/admin/pause": async (env, auth, data, context) => {
    requireAdmin(await memberOf(env, auth));
    return pause(env, data, context);
  },
};

async function handle(request, env) {
  const url = new URL(request.url);
  if (url.pathname === "/" || url.pathname === "/v1/health") {
    return json({ service: "s2-watch-network", version: VERSION });
  }
  const route = ROUTES[`${request.method} ${url.pathname}`];
  if (!route) return json({ error: "not_found", message: "No such request." }, 404);
  const length = Number(request.headers.get("content-length") || 0);
  if (length > LIMITS.maxEnvelope + 16384) return json({ error: "too_large", message: "Too large." }, 413);
  const body = new Uint8Array(await request.arrayBuffer());
  if (body.length > LIMITS.maxEnvelope + 16384) return json({ error: "too_large", message: "Too large." }, 413);
  const context = { written: 0 };
  try {
    const auth = await authenticate(request, url, body);
    const data = request.method === "POST" ? parseBody(body) : {};
    const result = await route(env, auth, data, context, request);
    await track(env, context.written);
    return json(result);
  } catch (error) {
    if (error instanceof Refusal) {
      return json({ error: error.code, message: error.message, ...error.extra }, error.status);
    }
    console.error(error);
    return json({ error: "server", message: "The server had a problem with that request." }, 500);
  }
}

export default {
  fetch: (request, env) => handle(request, env),
  scheduled: (controller, env, context) => context.waitUntil(cleanup(env)),
};

export { cleanup, FREE, LIMITS };
