// Runs the S2 Watch network server on this computer, for trying it out and for S2 Watch's
// tests: the same worker code Cloudflare runs, with a SQLite file standing in for D1.
//
//   SETUP_CODE=secret node dev/dev_server.mjs [port] [database file]
//
// Needs Node 22.13 or later (node:sqlite). Then point S2 Watch at http://127.0.0.1:<port>.

import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import worker, { cleanup } from "../src/worker.js";

const here = dirname(fileURLToPath(import.meta.url));
const port = Number(process.argv[2] || 8787);
const database = new DatabaseSync(process.argv[3] || ":memory:");
database.exec(readFileSync(join(here, "..", "schema.sql"), "utf8"));

// The parts of Cloudflare's D1 interface the worker uses.
function plain(row) {
  return row === undefined ? null : { ...row };
}

class Statement {
  constructor(sql, values = []) {
    this.sql = sql;
    this.values = values;
  }

  bind(...values) {
    return new Statement(this.sql, values.map((value) => (typeof value === "boolean" ? Number(value) : value)));
  }

  // D1 numbers ?1, ?2... node:sqlite does too.
  prepared() {
    return database.prepare(this.sql);
  }

  async first(column) {
    const row = plain(this.prepared().get(...this.values));
    return row && column ? row[column] : row;
  }

  async all() {
    return { success: true, results: this.prepared().all(...this.values).map(plain), meta: {} };
  }

  runNow() {
    const info = this.prepared().run(...this.values);
    return { success: true, meta: { changes: Number(info.changes), last_row_id: Number(info.lastInsertRowid) } };
  }

  async run() {
    return this.runNow();
  }
}

const env = {
  SETUP_CODE: process.env.SETUP_CODE || "",
  DB: {
    prepare: (sql) => new Statement(sql),
    async batch(statements) {
      database.exec("BEGIN");
      try {
        const results = statements.map((statement) => statement.runNow());
        database.exec("COMMIT");
        return results;
      } catch (error) {
        database.exec("ROLLBACK");
        throw error;
      }
    },
  },
};

const server = createServer(async (incoming, outgoing) => {
  const chunks = [];
  for await (const chunk of incoming) chunks.push(chunk);
  const body = Buffer.concat(chunks);
  // For tests: run the daily cleanup now.
  if (incoming.url === "/dev/cleanup") {
    await cleanup(env);
    outgoing.writeHead(200, { "content-type": "application/json" }).end("{}");
    return;
  }
  // Cloudflare tells the worker the caller's address in CF-Connecting-IP; here it is the
  // socket's (S2 Watch's tests may name one, to act as several computers).
  const headers = { ...incoming.headers };
  headers["cf-connecting-ip"] = headers["cf-connecting-ip"] || incoming.socket.remoteAddress || "";
  const request = new Request(`http://127.0.0.1:${port}${incoming.url}`, {
    method: incoming.method,
    headers,
    body: ["GET", "HEAD"].includes(incoming.method) ? undefined : body,
  });
  const response = await worker.fetch(request, env, { waitUntil() {} });
  outgoing.writeHead(response.status, Object.fromEntries(response.headers));
  outgoing.end(Buffer.from(await response.arrayBuffer()));
});

server.listen(port, "127.0.0.1", () => console.log(`S2 Watch network server on http://127.0.0.1:${port}`));
