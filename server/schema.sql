-- S2 Watch network: the Cloudflare D1 database (free plan).
-- Apply with:  npx wrangler d1 execute s2-watch-network --remote --file=schema.sql
-- Safe to run again: it only creates what is missing.

-- One row per call sign. A member's keys are the public halves of the keys S2 Watch made
-- on their computer: messages are signed and encrypted with the private halves, which
-- never leave it.
CREATE TABLE IF NOT EXISTS members (
    call TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    sign_key TEXT NOT NULL,
    box_key TEXT NOT NULL,
    status TEXT NOT NULL,                 -- pending, approved, refused, revoked
    admin INTEGER NOT NULL DEFAULT 0,
    requested_at INTEGER NOT NULL,
    decided_at INTEGER,
    last_seen INTEGER,
    -- An approved member asking to use new keys (a new computer); the administrator decides.
    pending_sign_key TEXT,
    pending_box_key TEXT,
    -- Where a waiting request came from: a keyed hash of its internet address (an IPv6 /64),
    -- only to limit how many requests one address leaves waiting. Cleared once decided.
    request_source TEXT
);

-- Messages are stored encrypted: the server can't read them. Deleted once every
-- recipient has collected them, or after 30 days.
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    sender TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    envelope TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_created ON messages(created_at);

CREATE TABLE IF NOT EXISTS deliveries (
    message_id TEXT NOT NULL,
    recipient TEXT NOT NULL,
    delivered_at INTEGER,
    PRIMARY KEY (message_id, recipient)
);
CREATE INDEX IF NOT EXISTS deliveries_waiting ON deliveries(recipient, delivered_at);

-- Each member's messages sent per day (UTC), for the daily sending limit.
CREATE TABLE IF NOT EXISTS sends (
    call TEXT NOT NULL,
    day TEXT NOT NULL,
    n INTEGER NOT NULL,
    PRIMARY KEY (call, day)
);

-- The day's use, estimated by sampling (counting every request would itself use up the
-- free plan's daily writes).
CREATE TABLE IF NOT EXISTS usage (
    day TEXT PRIMARY KEY,
    requests INTEGER NOT NULL DEFAULT 0,
    writes INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
