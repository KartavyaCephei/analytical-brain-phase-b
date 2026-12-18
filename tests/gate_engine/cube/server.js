// Engine gate: a local Cube Core 1.7.42 server for one tenant model (YAML file from tests/gate_engine/cube_model.py).
// GATE_ENGINE=fabric: the earlier Cephei Fabric driver + dialect (not used by the Phase B gate).
// GATE_ENGINE=postgres: Cube's stock Postgres driver on a made-up fixture database, through a READ-ONLY login.
//
// Gate additions (copy of the POC server):
//   GATE_STMT_LOG   file; every statement that reaches the warehouse connection is appended as {ts, tag, sql, params}.
//   GATE_CACHE_JSON cache settings for the run (JSON). Keys: refreshKeyRenewalThreshold, backgroundRenew.
//   one JSON line "GATE_SETTINGS {...}" with the effective settings is printed at start-up.
//   contextToAppId and contextToOrchestratorId include tenant_id and model_version (spec SEC-5).
//   row policy: securityContext.row_filters = [{member, operator?: equals|notEquals, values}]; fail closed.
import fs from "node:fs";
import CubejsServerPkg from "@cubejs-backend/server";

const CubejsServer = CubejsServerPkg.default ?? CubejsServerPkg;
const engine = process.env.GATE_ENGINE || "fabric";
const modelFile = process.env.GATE_MODEL_FILE;
const port = Number(process.env.GATE_CUBE_PORT || 4100);
const stmtLog = process.env.GATE_STMT_LOG || null;
if (!modelFile || !fs.existsSync(modelFile)) throw new Error("GATE_MODEL_FILE missing");
const content = fs.readFileSync(modelFile, "utf-8");
const cacheCfg = JSON.parse(process.env.GATE_CACHE_JSON || "{}");

// ---- statement log: one hook on the pg client's query() sees every execution path of the Postgres driver
// (queryResponse, stream, prepareConnection SET statements, testConnection, loadUserDefinedTypes).
function tagOf(sql) {
  if (/^\s*SET\s/i.test(sql)) return "session_setup";
  if (/information_schema|pg_catalog|pg_type|pg_class/i.test(sql)) return "introspection";
  if (/^\s*SELECT\s+\$1::int\s+AS\s+number/i.test(sql)) return "connection_test";
  if (/^\s*SELECT\s+FLOOR\(/i.test(sql) || /^\s*SELECT\s+COUNT\(\*\)\s+FROM\s+[\w.]+\s*$/i.test(sql)) return "refresh_key";
  return "data";
}
function logStatement(q, v) {
  if (!stmtLog) return;
  const text = typeof q === "string" ? q : (q && (q.text ?? (q.cursor && q.cursor.text))) || "";
  const values = typeof q === "string" ? v : (q && (q.values ?? (q.cursor && q.cursor.values))) || v || [];
  fs.appendFileSync(stmtLog, JSON.stringify({ ts: Date.now(), tag: tagOf(text), sql: text, params: values ?? [] }) + "\n");
}

let driver = null;
async function makeDriver() {
  if (engine === "fabric") {
    const { OdbcFabricDriver } = await import("./fabric-driver.js");
    return new OdbcFabricDriver({}, { concurrency: 1 });
  }
  const { PostgresDriver } = await import("@cubejs-backend/postgres-driver");
  class GatePostgresDriver extends PostgresDriver {
    async createConnection(poolConfig, poolName) {
      const client = await super.createConnection(poolConfig, poolName);
      const orig = client.query.bind(client);
      client.query = (q, v, cb) => {
        logStatement(q, v);
        return orig(q, v, cb);
      };
      return client;
    }
  }
  return new GatePostgresDriver({
    host: process.env.GATE_PG_HOST, port: Number(process.env.GATE_PG_PORT), database: process.env.GATE_PG_DB,
    user: process.env.GATE_PG_USER, password: process.env.GATE_PG_PASSWORD, readOnly: true, maxPoolSize: 1,
  });
}

process.env.CUBEJS_DB_TYPE = engine === "fabric" ? "mssql" : "postgres"; // Cube 1.7 removed the dbType option
process.env.PORT = String(port); // listen() reads PORT, not its argument

const queryCacheOptions = { queueOptions: { concurrency: 1 } };
if (cacheCfg.refreshKeyRenewalThreshold !== undefined) queryCacheOptions.refreshKeyRenewalThreshold = cacheCfg.refreshKeyRenewalThreshold;
if (cacheCfg.backgroundRenew !== undefined) queryCacheOptions.backgroundRenew = cacheCfg.backgroundRenew;

const tenantOf = (sc) => `${(sc || {}).tenant_id || "t"}_${(sc || {}).model_version || "v"}`;
const memberView = (m) => String(m).split(".")[0];
const viewsOf = (q) => {
  const v = new Set();
  for (const m of [...(q.measures || []), ...(q.dimensions || [])]) v.add(memberView(m));
  for (const t of q.timeDimensions || []) v.add(memberView(t.dimension));
  return v;
};

const options = {
  apiSecret: process.env.GATE_CUBE_SECRET || "gate-local-secret",
  devServer: false,
  telemetry: false,
  scheduledRefreshTimer: false,
  cacheAndQueueDriver: "memory",
  repositoryFactory: () => ({ dataSchemaFiles: async () => [{ fileName: "model.yml", content }] }),
  schemaVersion: () => "gate-1",
  driverFactory: async () => {
    if (!driver) driver = await makeDriver();
    return driver;
  },
  orchestratorOptions: { queryCacheOptions },
  // Row security (gate): the token carries row_filters [{member, operator?, values}]. Only the filters of the
  // view(s) the query reads are applied. A token that says a policy applies but has no filter for the queried
  // view is refused (fail closed), like our compiler's apply_row_filters. operator: equals (grant) or notEquals (deny).
  queryRewrite: (query, { securityContext }) => {
    const sc = securityContext || {};
    const views = viewsOf(query);
    const rf = (sc.row_filters || []).filter((f) => views.has(memberView(f.member)));
    if (sc.policy_required && !rf.length) throw new Error("row policy needs user attributes");
    query.filters = [...(query.filters || []), ...rf.map((f) => ({
      member: f.member, operator: f.operator || "equals", values: f.values.map(String),
    }))];
    return query;
  },
  contextToAppId: ({ securityContext }) => `gate_${tenantOf(securityContext)}`,
  contextToOrchestratorId: ({ securityContext }) => `gate_${tenantOf(securityContext)}`,
};
if (engine === "fabric") {
  const { FabricIsoWeekQuery } = await import("./fabric-dialect.js");
  options.dialectFactory = ({ dbType }) => (dbType === "mssql" ? FabricIsoWeekQuery : undefined);
}
const server = new CubejsServer(options);

console.log("GATE_SETTINGS " + JSON.stringify({
  engine,
  cacheAndQueueDriver: options.cacheAndQueueDriver,
  orchestratorOptions: options.orchestratorOptions,
  scheduledRefreshTimer: options.scheduledRefreshTimer,
  contextToAppId: "gate_<tenant_id>_<model_version>",
  contextToOrchestratorId: "gate_<tenant_id>_<model_version>",
  env: {
    CUBEJS_REFRESH_KEY_LOCAL_TIME: process.env.CUBEJS_REFRESH_KEY_LOCAL_TIME ?? "(unset, default false)",
    CUBEJS_TESSERACT_SQL_PLANNER: process.env.CUBEJS_TESSERACT_SQL_PLANNER ?? "(unset, default true)",
  },
}));

server.listen({ port }).then(() => console.log(`gate cube (${engine}) listening on ${port}`));
