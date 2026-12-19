// Cephei Cube service (B8). Cube only COMPILES: the adapter calls POST /cubejs-api/v1/sql and runs the returned
// SQL through the gateway (SEC-12). Everything below is configured by an explicit environment allowlist:
//   CEPHEI_MODEL_DIR     directory the adapter writes models to: <dir>/<tenant_id>/<model_version>/model.yml (+ meta.json)
//   CEPHEI_CUBE_PORT, CEPHEI_CUBE_SECRET (per-process random), CEPHEI_ENGINE (postgres | mssql)
//   CEPHEI_POOL_SIZE     driver pool size (= LIMITS.max_parallel_warehouse_statements)
//   CEPHEI_PG_HOST/PORT/DB/USER/PASSWORD   READ-ONLY login (postgres only)
//   CEPHEI_STMT_LOG      optional file: every statement that reaches the warehouse connection (tests)
// Fail closed: a token without tenant_id and model_version never gets a default app id (never STANDALONE).
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import crypto from "node:crypto";
import CubejsServerPkg from "@cubejs-backend/server";
import { dialectFor } from "./dialects.js";

const CubejsServer = CubejsServerPkg.default ?? CubejsServerPkg;
const engine = process.env.CEPHEI_ENGINE || "postgres";
const modelDir = process.env.CEPHEI_MODEL_DIR;
const port = Number(process.env.CEPHEI_CUBE_PORT || 4100);
const poolSize = Number(process.env.CEPHEI_POOL_SIZE || 3);
const stmtLog = process.env.CEPHEI_STMT_LOG || null;
if (!modelDir || !fs.existsSync(modelDir)) throw new Error("CEPHEI_MODEL_DIR missing");
if (!process.env.CEPHEI_CUBE_SECRET) throw new Error("CEPHEI_CUBE_SECRET missing");
if (!["postgres", "mssql"].includes(engine)) throw new Error("CEPHEI_ENGINE must be postgres or mssql");

const SEGMENT = /^[A-Za-z0-9_]+$/;

// ---- claims: both are required; both are validated before they touch a path
function claims(sc) {
  const t = sc && sc.tenant_id;
  const v = sc && sc.model_version;
  if (t === undefined || t === null || t === "" || v === undefined || v === null || v === "") {
    throw new Error("tenant_id and model_version are required");
  }
  const tenant = String(t);
  const version = String(v);
  if (!SEGMENT.test(tenant) || !SEGMENT.test(version)) throw new Error("tenant_id or model_version is not valid");
  return { tenant, version };
}
const appId = (sc) => {
  const { tenant, version } = claims(sc);
  return `cephei_${tenant}_${version}`;
};

// ---- models registered by the adapter
const files = new Map(); // dir -> {mtimeMs, content, hash, meta}
function modelOf(sc) {
  const { tenant, version } = claims(sc);
  const dir = path.join(modelDir, tenant, version);
  const file = path.join(dir, "model.yml");
  if (!fs.existsSync(file)) throw new Error(`model not registered: ${tenant}/${version}`);
  const st = fs.statSync(file);
  const hit = files.get(dir);
  if (hit && hit.mtimeMs === st.mtimeMs && hit.size === st.size) return hit;
  const content = fs.readFileSync(file, "utf-8");
  const metaFile = path.join(dir, "meta.json");
  const meta = fs.existsSync(metaFile) ? JSON.parse(fs.readFileSync(metaFile, "utf-8")) : {};
  const rec = { mtimeMs: st.mtimeMs, size: st.size, content, meta,
    hash: crypto.createHash("sha256").update(content).update(JSON.stringify(meta)).digest("hex").slice(0, 16) };
  files.set(dir, rec);
  return rec;
}

// ---- statement log (tests): one hook on the pg client sees every execution path
function logStatement(q, v) {
  if (!stmtLog) return;
  const text = typeof q === "string" ? q : (q && (q.text ?? (q.cursor && q.cursor.text))) || "";
  fs.appendFileSync(stmtLog, JSON.stringify({ ts: Date.now(), sql: text }) + "\n");
}

let driver = null;
async function makeDriver() {
  if (engine === "mssql") {
    // Compile-only: Cube never runs data queries on T-SQL either (the gateway does).
    const { BaseDriver } = await import("@cubejs-backend/base-driver");
    return new (class NoDataDriver extends BaseDriver {
      async testConnection() { return; }
      async query() { throw new Error("Cube does not run data queries (SEC-12)"); }
    })();
  }
  const { PostgresDriver } = await import("@cubejs-backend/postgres-driver");
  class LoggedPostgresDriver extends PostgresDriver {
    async createConnection(poolConfig, poolName) {
      const client = await super.createConnection(poolConfig, poolName);
      const orig = client.query.bind(client);
      client.query = (q, v, cb) => { logStatement(q, v); return orig(q, v, cb); };
      return client;
    }
  }
  return new LoggedPostgresDriver({
    host: process.env.CEPHEI_PG_HOST, port: Number(process.env.CEPHEI_PG_PORT), database: process.env.CEPHEI_PG_DB,
    user: process.env.CEPHEI_PG_USER, password: process.env.CEPHEI_PG_PASSWORD, readOnly: true, maxPoolSize: poolSize,
  });
}

process.env.CUBEJS_DB_TYPE = engine; // Cube 1.7 removed the dbType option
process.env.PORT = String(port);

// ---- members of a query, by view
const viewOf = (m) => String(m).split(".")[0];
function filterMembers(f, out) {
  if (!f) return;
  if (Array.isArray(f)) { f.forEach((x) => filterMembers(x, out)); return; }
  if (f.and) filterMembers(f.and, out);
  else if (f.or) filterMembers(f.or, out);
  else if (f.member) out.push(f.member);
  else if (f.dimension) out.push(f.dimension);
}
function queryMembers(q) {
  const out = [...(q.measures || []), ...(q.dimensions || [])];
  for (const t of q.timeDimensions || []) out.push(t.dimension);
  filterMembers(q.filters, out);
  const ord = q.order;
  if (Array.isArray(ord)) for (const o of ord) out.push(Array.isArray(o) ? o[0] : o.id);
  else if (ord && typeof ord === "object") out.push(...Object.keys(ord));
  return out;
}

const options = {
  apiSecret: process.env.CEPHEI_CUBE_SECRET,
  devServer: false,
  telemetry: false,
  scheduledRefreshTimer: false,
  cacheAndQueueDriver: "memory",
  repositoryFactory: ({ securityContext }) => ({
    dataSchemaFiles: async () => [{ fileName: "model.yml", content: modelOf(securityContext).content }],
  }),
  schemaVersion: ({ securityContext }) => modelOf(securityContext).hash,
  driverFactory: async () => {
    if (!driver) driver = await makeDriver();
    return driver;
  },
  dialectFactory: (ctx) => {
    if (!ctx.securityContext) return undefined; // health checks: stock dialect, no model is read
    return dialectFor(ctx.dbType, modelOf(ctx.securityContext).meta.week_start || "mon");
  },
  // Both ids are per (tenant_id, model_version). A missing claim throws: no default, never STANDALONE.
  contextToAppId: ({ securityContext }) => appId(securityContext),
  contextToOrchestratorId: ({ securityContext }) => appId(securityContext),
  // Row security: the token carries views.<view>.filters (Cube filters built by rls.py). Every view the query reads
  // must have an entry (fail closed); its filters are appended. The hidden rls__ members are never user-selectable.
  queryRewrite: (query, { securityContext }) => {
    const views = (securityContext || {}).views;
    if (!views || typeof views !== "object") throw new Error("policy_missing: no views in the security context");
    const members = queryMembers(query);
    if (members.some((m) => String(m).split(".").slice(1).join(".").startsWith("rls__"))) {
      throw new Error("policy_denied: rls members are not selectable");
    }
    const read = new Set(members.map(viewOf));
    const extra = [];
    for (const v of read) {
      const entry = views[v];
      if (!entry || !Array.isArray(entry.filters)) throw new Error(`policy_missing: ${v}`);
      extra.push(...entry.filters);
    }
    query.filters = [...(query.filters || []), ...extra];
    return query;
  },
  // Belt and braces for Gate G (SEC-5): the adapter already sends cache=no-cache; the server forces it too
  // (extendContext runs for every request before the handler reads body.cache).
  extendContext: (req) => {
    if (req && req.body && typeof req.body === "object") req.body.cache = "no-cache";
    return {};
  },
};
// Cube 1.7 calls server.listen(PORT) without a host, which binds every interface. The compile API must be
// reachable from this machine only: force the host for the one listen call Cube makes.
const HOST = "127.0.0.1";
const origListen = http.Server.prototype.listen;
http.Server.prototype.listen = function (...args) {
  return typeof args[0] === "number" ? origListen.call(this, args[0], HOST, ...args.slice(1)) : origListen.apply(this, args);
};
const server = new CubejsServer(options);
console.log("CEPHEI_SETTINGS " + JSON.stringify({ engine, host: HOST, poolSize, contextToAppId: "cephei_<tenant_id>_<model_version>" }));
server.listen({ port }).then(() => console.log(`cephei cube (${engine}) listening on ${port}`));
