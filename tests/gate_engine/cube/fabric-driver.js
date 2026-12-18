import { BaseDriver } from "@cubejs-backend/base-driver";
import { spawn } from "node:child_process";
import readline from "node:readline";
import path from "node:path";
import { fileURLToPath } from "node:url";
// Engine gate copy of the earlier Cephei Cube Fabric driver. Changes from the original:
// contract imports inlined; the bridge is tests/gate_engine/bridge.py, which runs every statement
// through cephei/gateway.py (guard, read-only, logs); no credential passes through Node.
function ensure(condition, code) {
  if (!condition) throw new Error(code);
}
function isConnectionLossState(state) {
  return typeof state === "string" && (state === "IMC06" || (state.length === 5 && state.startsWith("08")));
}
const GATEWAY_QUERY_BUDGET_MS = Number(process.env.GATE_QUERY_BUDGET_MS || 125000);
const SOURCE_PAGE_ROWS = 10000;

const BRIDGE = fileURLToPath(new URL("../bridge.py", import.meta.url));
// Deadline chain (WP A8): statement < Cube request < gateway. The Cube request
// budget (QUERY_TIMEOUT_MS in packages/contracts/constants.js, 15s) is enforced
// in the gateway adapter; the statement budget here sits inside it so Fabric
// cancels the statement before the gateway aborts the Cube HTTP fetch. The old
// 20s default exceeded the gateway budget, so the gateway always timed out
// first and left orphaned statements holding bridge connections. The budget is
// derived from the gateway's, one second inside it, so the two cannot drift.
const STATEMENT_MARGIN_MS = 1000;
const QUERY_TIMEOUT_MS = GATEWAY_QUERY_BUDGET_MS - STATEMENT_MARGIN_MS;
// Each bridge worker runs one statement at a time, so the pool size is the source concurrency
// this runtime uses. It is a capacity setting of the deployment (sourceConcurrency in
// runtime-options.js); this default applies only when none is given.
export const DEFAULT_SOURCE_CONCURRENCY = 1;
const START_ATTEMPTS = 3;
const START_RETRY_BASE_MS = 400;
const REPLACEMENT_BASE_MS = 500;
const REPLACEMENT_MAX_MS = 10000;
const REPLACEMENT_FAILURE_LIMIT = 5;
const REPLACEMENT_CIRCUIT_MS = 30000;

// Exported for tests and for the deadline-chain assertion that the statement
// budget stays inside the Cube request budget.
export const DRIVER_STATEMENT_TIMEOUT_MS = QUERY_TIMEOUT_MS;

// Whole seconds for the bridge's ODBC statement timeout, with a 1s margin so
// the statement budget is strictly inside the driver's own timer (and hence
// inside the Cube request budget) for any practical budget >= 2s.
export function statementTimeoutSeconds(queryTimeoutMs) {
  return Math.max(1, Math.floor((queryTimeoutMs - 1000) / 1000));
}

export { isConnectionLossState };

function bridgeConfig() {
  return {};
}
function parameters(sql, values = []) {
  const params = [];
  const text = sql.replace(/@_(\d+)/g, (_, raw) => {
    const index = Number(raw) - 1;
    ensure(index >= 0 && index < values.length, "INVALID_REQUEST");
    params.push(values[index]);
    return "?";
  });
  if (!params.length && values.length) return { sql: text, params: values };
  return { sql: text, params };
}
export class OdbcWorker {
  constructor(config, onDead = null) {
    this.pending = new Map();
    this.sequence = 0;
    this.onDead = onDead;
    this.dead = false;
    this.operational = false;
    this.closing = false;
    this.deadNotified = false;
    // An interactive question and a bulk certification sweep do not deserve the same
    // budget. A question must fail fast — an unbounded one holds a connection and a user.
    // Generating references is offline work where a slow aggregate over a wide table is
    // expected, and killing it at the 12s interactive default loses the reference rather
    // than protecting anyone.
    // The default is the runtime's, so nothing changes unless a caller asks for more.
    this.queryTimeoutMs =
      Number.isInteger(config.queryTimeoutMs) && config.queryTimeoutMs > 0
        ? config.queryTimeoutMs
        : QUERY_TIMEOUT_MS;
    this.ready = this.start(config);
  }
  async start(config) {
    let last;
    for (let attempt = 0; attempt < START_ATTEMPTS; attempt++) {
      try {
        await this.startOnce(config);
        this.operational = true;
        return;
      } catch (error) {
        last = error;
        this.readyResolve = null;
        try {
          this.lines?.close();
        } catch {}
        if (this.child && this.child.exitCode === null) this.child.kill();
        if (attempt + 1 < START_ATTEMPTS)
          await new Promise((resolve) =>
            setTimeout(resolve, START_RETRY_BASE_MS * (attempt + 1)),
          );
      }
    }
    throw last;
  }
  async startOnce(config) {
    const executable =
      process.env.CEPHEI_PYTHON ||
      (process.platform === "win32" ? "python" : "python3");
    this.child = spawn(executable, ["-u", BRIDGE], {
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
    });
    this.lines = readline.createInterface({ input: this.child.stdout });
    this.lines.on("line", (line) => this.receive(line));
    // Swallowing the worker's stderr means a crash — an ODBC driver abort, an out-of-memory
    // kill — arrives as a bare FABRIC_QUERY_FAILED with nothing to act on. Keep the tail of
    // it so the failure can say what actually happened.
    this.stderr = "";
    this.child.stderr.on("data", (chunk) => {
      this.stderr = (this.stderr + String(chunk)).slice(-2000);
    });
    this.child.on("exit", () => this.failAll());
    this.watch(this.child);
    // The bridge applies this as the ODBC statement timeout. It is sent with a
    // 1s margin under this driver's own timer (see statementTimeoutSeconds),
    // so Fabric cancels the statement before this driver's timer gives up and
    // before the gateway aborts the Cube HTTP fetch: statement < Cube request
    // < gateway. Whole seconds, rounded down.
    this.child.stdin.write(
      JSON.stringify({
        type: "init",
        config: bridgeConfig(config),
        queryTimeoutSeconds: statementTimeoutSeconds(this.queryTimeoutMs),
        // One page of the Gateway's paging (it asks for a page and one row more to know whether
        // another follows): the bridge's cap and the paging are one number.
        maxRows: SOURCE_PAGE_ROWS + 1,
      }) + "\n",
    );
    await new Promise((resolve, reject) => {
      const timer = setTimeout(
        () => reject(new Error("Fabric bridge startup timed out")),
        QUERY_TIMEOUT_MS,
      );
      this.readyResolve = (ok) => {
        clearTimeout(timer);
        ok ? resolve() : reject(new Error("Fabric bridge unavailable"));
      };
    });
  }
  // A write to a bridge that has already exited fails later, as an 'error' event on its pipe
  // (EPIPE), which the try/catch around each write never sees: unhandled, it ends the whole
  // process. A child that cannot start reports the same way. While starting, it fails this start
  // attempt; once serving, the worker retires so the pool replaces it, as when the bridge exits.
  // A replaced child's late error is ignored.
  watch(child) {
    const failed = (error) => {
      if (child !== this.child) return;
      if (this.readyResolve) return this.readyResolve(false);
      this.kill(error);
    };
    for (const emitter of [child, child.stdin, child.stdout, child.stderr])
      emitter?.on("error", failed);
  }
  receive(line) {
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      return this.failAll();
    }
    if (message.type === "ready") {
      this.readyResolve?.(message.ok === true);
      this.readyResolve = null;
      return;
    }
    const item = this.pending.get(message.id);
    if (!item) return;
    this.pending.delete(message.id);
    clearTimeout(item.timer);
    if (message.ok) return item.resolve(message.rows);
    if (
      isConnectionLossState(message.state) ||
      message.code === "SOURCE_CONNECTION_LOST"
    ) {
      // The connection is broken and recovery is not possible: retire the worker
      // so the pool replaces it, exactly as for a driver-side timeout.
      const lost = new Error("SOURCE_CONNECTION_LOST");
      lost.code = "SOURCE_CONNECTION_LOST";
      if (message.detail) lost.detail = String(message.detail).slice(0, 400);
      if (message.state) lost.state = message.state;
      this.kill(lost);
      item.reject(lost);
      return;
    }
    // The bridge reports WHY it failed. Dropping that on the floor is how a rejected query
    // becomes indistinguishable from a slow one, and a caller ends up tuning a timeout that
    // was never the problem. The code is carried on the Error as well as in the message
    // so the gateway can type failures (BUDGET/FORBIDDEN pass through; only
    // transport/5xx/timeout feed the breaker) without parsing strings.
    const failure = new Error(message.code || "FABRIC_QUERY_FAILED");
    failure.code = message.code || "FABRIC_QUERY_FAILED";
    if (message.detail) failure.detail = String(message.detail).slice(0, 400);
    item.reject(failure);
  }
  failAll() {
    // The child is gone: its pending work can never complete, and anything written to its
    // stdin afterwards disappears silently. Marking it dead is what stops the pool handing
    // it more queries that would then wait out the whole timeout for no reason.
    this.dead = true;
    const detail = [
      this.child?.exitCode !== null && this.child?.exitCode !== undefined
        ? `worker exited with code ${this.child.exitCode}`
        : "worker ended",
      this.stderr ? `stderr: ${this.stderr.trim().slice(-400)}` : "",
    ]
      .filter(Boolean)
      .join("; ");
    for (const item of this.pending.values()) {
      clearTimeout(item.timer);
      const failure = new Error("FABRIC_QUERY_FAILED");
      failure.code = "FABRIC_QUERY_FAILED";
      failure.detail = detail;
      item.reject(failure);
    }
    this.pending.clear();
    if (
      this.operational &&
      !this.closing &&
      !this.deadNotified &&
      typeof this.onDead === "function"
    ) {
      this.deadNotified = true;
      queueMicrotask(() => this.onDead(this));
    }
  }
  cancel(id) {
    // Best-effort cancellation for a single statement. The bridge may already
    // be blocked inside the ODBC call (CPython on Windows cannot pre-empt it
    // from the reader loop), so a driver-side timeout never depends on this
    // message: it always follows cancel with kill() below. A cancel that
    // arrives while the bridge is idle is honoured there and never delivers
    // rows for the id.
    try {
      this.child?.stdin?.write(JSON.stringify({ type: "cancel", id }) + "\n");
    } catch {}
  }
  kill(reason) {
    // Kill + replace. The process is gone (or going), so none of its pending
    // work can complete and it must never serve another query: mark it dead
    // first so pick() excludes it even before the exit handler runs.
    if (this.dead) return;
    this.dead = true;
    try {
      this.child?.kill();
    } catch {}
    for (const item of this.pending.values()) {
      clearTimeout(item.timer);
      const failure = new Error("FABRIC_QUERY_FAILED");
      failure.code = "FABRIC_QUERY_FAILED";
      if (reason?.message)
        failure.detail = String(reason.message).slice(0, 400);
      item.reject(failure);
    }
    this.pending.clear();
    if (
      this.operational &&
      !this.closing &&
      !this.deadNotified &&
      typeof this.onDead === "function"
    ) {
      this.deadNotified = true;
      const notify = this.onDead;
      queueMicrotask(() => notify(this));
    }
  }
  async query(sql, values) {
    await this.ready;
    ensure(!this.dead, "SOURCE_UNAVAILABLE");
    const request = parameters(sql, values),
      id = ++this.sequence;
    return new Promise((resolve, reject) => {
      let settled = false;
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        this.pending.delete(id);
        const timeout = new Error("FABRIC_QUERY_TIMEOUT");
        timeout.code = "FABRIC_QUERY_TIMEOUT";
        // The statement outlived its budget and the bridge is still blocked on
        // it: reusing this worker would queue the next query behind a statement
        // that may never finish. Cancel best-effort, destroy the process, and
        // let the pool replace it. A bridge-reported FABRIC_QUERY_TIMEOUT (see
        // receive()) is different: Fabric cancelled the statement itself, the
        // connection is free, and the worker stays in service.
        try {
          this.cancel(id);
        } catch {}
        this.kill(timeout);
        reject(timeout);
      }, this.queryTimeoutMs);
      this.pending.set(id, {
        resolve: (rows) => {
          if (!settled) {
            settled = true;
            clearTimeout(timer);
            resolve(rows);
          }
        },
        reject: (error) => {
          if (!settled) {
            settled = true;
            clearTimeout(timer);
            reject(error);
          }
        },
        timer,
      });
      try {
        this.child.stdin.write(
          JSON.stringify({ id, sql: request.sql, params: request.params }) +
            "\n",
        );
      } catch (error) {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          this.pending.delete(id);
          this.kill(error);
          const failure = new Error("FABRIC_QUERY_FAILED");
          failure.code = "FABRIC_QUERY_FAILED";
          reject(failure);
        }
      }
    });
  }
  async close() {
    this.closing = true;
    try {
      this.child?.stdin.write(JSON.stringify({ type: "close" }) + "\n");
    } catch {}
    await new Promise((resolve) => {
      if (!this.child || this.child.exitCode !== null) return resolve();
      const timer = setTimeout(() => {
        this.child.kill();
        resolve();
      }, 2000);
      this.child.once("exit", () => {
        clearTimeout(timer);
        resolve();
      });
    });
  }
}

const MSSQL_TYPES = {
  bit: "boolean",
  tinyint: "int",
  smallint: "int",
  int: "int",
  bigint: "int",
  decimal: "decimal",
  numeric: "decimal",
  money: "decimal",
  smallmoney: "decimal",
  real: "double",
  float: "double",
  date: "timestamp",
  datetime: "timestamp",
  datetime2: "timestamp",
  smalldatetime: "timestamp",
  datetimeoffset: "timestamp",
  uniqueidentifier: "uuid",
  nvarchar: "text",
  varchar: "text",
  nchar: "text",
  char: "text",
  ntext: "text",
  text: "text",
};

export class OdbcFabricDriver extends BaseDriver {
  constructor(config, options = {}) {
    const concurrency = options.concurrency ?? DEFAULT_SOURCE_CONCURRENCY;
    ensure(
      Number.isInteger(concurrency) && concurrency >= 1,
      "INVALID_REQUEST",
    );
    super({ testConnectionTimeout: 10000 });
    this.concurrency = concurrency;
    this.config = config;
    this.workerFactory =
      options.workerFactory ||
      ((workerConfig, onDead) => new OdbcWorker(workerConfig, onDead));
    this.schedule = options.schedule || ((fn, delay) => setTimeout(fn, delay));
    this.cancelSchedule = options.cancelSchedule || clearTimeout;
    this.workers = [];
    this.closed = false;
    this.replacementFailures = 0;
    this.circuitUntil = 0;
    this.replenishTimer = null;
    this.replenishPromise = null;
    this.pendingReplenishDelay = null;
    this.started = false;
    this.startPromise = null;
    // Construction is side-effect free. Cube can memoise a driver without
    // opening Fabric connections; the pool starts on first query/testConnection.
    this.scaling = Promise.resolve();
  }

  async start() {
    ensure(!this.closed, "SOURCE_UNAVAILABLE");
    if (this.started) return;
    if (this.startPromise) return this.startPromise;
    const pending = (async () => {
      const primary = this.createWorker();
      this.workers.push(primary);
      try {
        await primary.ready;
        this.started = true;
        this.replacementFailures = 0;
        this.circuitUntil = 0;
        await this.replenish();
      } catch (error) {
        this.workers = this.workers.filter(
          (candidate) => candidate !== primary,
        );
        await primary.close().catch(() => {});
        throw error;
      }
    })();
    this.startPromise = pending;
    this.scaling = pending;
    try {
      await pending;
    } finally {
      if (this.startPromise === pending) this.startPromise = null;
    }
  }

  createWorker() {
    return this.workerFactory(this.config, (worker) => this.workerDied(worker));
  }

  liveWorkers() {
    return this.workers.filter((worker) => !worker.dead);
  }

  workerDied(worker) {
    this.workers = this.workers.filter((candidate) => candidate !== worker);
    if (!this.closed) this.scheduleReplenish(0);
  }

  scheduleReplenish(delay) {
    if (this.closed) return;
    const wait = Math.max(0, Number(delay) || 0);
    if (this.replenishPromise) {
      this.pendingReplenishDelay =
        this.pendingReplenishDelay === null
          ? wait
          : Math.min(this.pendingReplenishDelay, wait);
      return;
    }
    if (this.replenishTimer) return;
    this.replenishTimer = this.schedule(() => {
      this.replenishTimer = null;
      this.replenishPromise = this.replenish().finally(() => {
        this.replenishPromise = null;
        if (this.pendingReplenishDelay !== null && !this.closed) {
          const next = this.pendingReplenishDelay;
          this.pendingReplenishDelay = null;
          this.scheduleReplenish(next);
        }
      });
    }, wait);
  }

  async replenish() {
    if (this.closed) return;
    if (Date.now() < this.circuitUntil) {
      this.scheduleReplenish(this.circuitUntil - Date.now());
      return;
    }
    while (!this.closed && this.liveWorkers().length < this.concurrency) {
      const worker = this.createWorker();
      this.workers.push(worker);
      try {
        await worker.ready;
        this.replacementFailures = 0;
        this.circuitUntil = 0;
      } catch {
        this.workers = this.workers.filter((candidate) => candidate !== worker);
        await worker.close().catch(() => {});
        this.replacementFailures += 1;
        const exponent = Math.min(this.replacementFailures - 1, 8);
        const backoff = Math.min(
          REPLACEMENT_MAX_MS,
          REPLACEMENT_BASE_MS * 2 ** exponent,
        );
        if (this.replacementFailures >= REPLACEMENT_FAILURE_LIMIT) {
          this.circuitUntil = Date.now() + REPLACEMENT_CIRCUIT_MS;
          this.replacementFailures = 0;
          this.scheduleReplenish(REPLACEMENT_CIRCUIT_MS);
        } else this.scheduleReplenish(backoff);
        return;
      }
    }
  }

  pick() {
    const live = this.liveWorkers();
    if (!live.length) {
      this.scheduleReplenish(0);
      ensure(false, "SOURCE_UNAVAILABLE");
    }
    return live.reduce((a, b) => (a.pending.size <= b.pending.size ? a : b));
  }

  async query(sql, values = []) {
    if (!this.started) await this.start();
    try {
      return await this.pick().query(sql, values);
    } catch (error) {
      if (error?.code !== "SOURCE_CONNECTION_LOST") throw error;
      // The worker retired itself above. Every statement here is SELECT-only
      // (the bridge's safe_sql refuses the rest), so resending once cannot
      // write twice. Timeouts and query errors never reach this branch.
      if (!this.liveWorkers().length) {
        if (this.replenishPromise) await this.replenishPromise.catch(() => {});
        else await this.replenish().catch(() => {});
      }
      return await this.pick().query(sql, values);
    }
  }

  async testConnection() {
    const rows = await this.query("SELECT 1 AS ok", []);
    ensure(String(rows[0]?.ok) === "1", "SOURCE_UNAVAILABLE");
  }

  param(index) {
    return `@_${index + 1}`;
  }

  quoteIdentifier(name) {
    ensure(typeof name === "string" && !name.includes("]"), "INVALID_REQUEST");
    return `[${name}]`;
  }

  readOnly() {
    return true;
  }

  toGenericType(type, precision, scale) {
    const mapped =
      MSSQL_TYPES[String(type).toLowerCase()] || String(type).toLowerCase();
    if (mapped === "decimal" && precision && scale)
      return `decimal(${precision}, ${scale})`;
    return mapped;
  }

  wrapQueryWithLimit(query) {
    query.query = `SELECT TOP ${query.limit} * FROM (${query.query}) AS t`;
  }

  informationSchemaQuery() {
    return `SELECT column_name AS ${this.quoteIdentifier("column_name")},table_name AS ${this.quoteIdentifier("table_name")},
      table_schema AS ${this.quoteIdentifier("table_schema")},data_type AS ${this.quoteIdentifier("data_type")}
      FROM INFORMATION_SCHEMA.COLUMNS WHERE table_schema NOT IN ('INFORMATION_SCHEMA','sys')`;
  }

  async createSchemaIfNotExists() {
    throw new Error("READ_ONLY_DRIVER");
  }
  async createTable() {
    throw new Error("READ_ONLY_DRIVER");
  }
  async dropTable() {
    throw new Error("READ_ONLY_DRIVER");
  }
  async uploadTable() {
    throw new Error("READ_ONLY_DRIVER");
  }
  async uploadTableWithIndexes() {
    throw new Error("READ_ONLY_DRIVER");
  }
  async loadPreAggregationIntoTable() {
    throw new Error("READ_ONLY_DRIVER");
  }
  capabilities() {
    return { incrementalSchemaLoading: true };
  }

  async release() {
    this.closed = true;
    if (this.replenishTimer) {
      this.cancelSchedule(this.replenishTimer);
      this.replenishTimer = null;
    }
    this.pendingReplenishDelay = null;
    await this.startPromise?.catch(() => {});
    await this.scaling?.catch(() => {});
    await this.replenishPromise?.catch(() => {});
    await Promise.all(this.workers.map((worker) => worker.close()));
    this.workers = [];
  }
}
