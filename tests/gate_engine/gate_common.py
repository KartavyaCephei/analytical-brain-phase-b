"""Shared plumbing for the Gate G (O4) scripts. Engine gate only; not product code.

Rules kept here: one run at a time (advisory lock), throw-away fixture databases only (dropped in `finally`),
the Cube server uses the fixture's READ-ONLY reader login, we stop only the node process we started, and no DSN,
password or JWT secret is ever printed or logged.
"""
from __future__ import annotations

import base64
import datetime as dt
import decimal
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg
import yaml
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

from phase_b import config
from tests.fixtures import lock
from tests.fixtures.runid import RUN

ROOT = Path(__file__).resolve().parents[2]
CUBE_DIR = Path(__file__).resolve().parent / "cube"
LOG_DIR = ROOT / "logs" / "gate_o4"
TENANT = "gate_t"
MODEL_VERSION = "mv1"


# ---------------------------------------------------------------- log
class GateLog:
    def __init__(self, name: str):
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.path = LOG_DIR / f"{name}_{RUN}.jsonl"
        self.path.write_text("", encoding="utf-8")

    def write(self, rec: dict) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- lock and fixtures
def acquire_lock_or_exit():
    conn = lock.try_acquire(config.ADMIN_DSN)
    if conn is None:
        print("another Phase B test or gate run holds the advisory lock; stop it and run again", flush=True)
        raise SystemExit(3)
    return conn


def db_dsn(db: str) -> str:
    params = conninfo_to_dict(config.ADMIN_DSN)
    params["dbname"] = db
    return make_conninfo(**params)


def admin_conn(db: str) -> psycopg.Connection:
    return psycopg.connect(db_dsn(db), autocommit=True)


def leftover_databases() -> list[str]:
    with psycopg.connect(config.ADMIN_DSN, autocommit=True) as c:
        rows = c.execute("SELECT datname FROM pg_database WHERE datname LIKE %s", (f"fixture_%_test_{RUN}",))
        return [r[0] for r in rows.fetchall()]


# ---------------------------------------------------------------- reference queries (reader login)
class Reader:
    def __init__(self, dsn: str):
        self.conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)

    def rows(self, sql: str) -> list[dict]:
        return self.conn.execute(sql).fetchall()

    def close(self):
        self.conn.close()


# ---------------------------------------------------------------- JWT (HS256 by hand: PyJWT is not installed)
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def jwt_hs256(payload: dict, secret: str) -> str:
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


# ---------------------------------------------------------------- the Cube node server
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CubeServer:
    """One node process running tests/gate_engine/cube/server.js. Only this PID is ever killed."""

    def __init__(self, tag: str, model_yaml: str, reader_dsn: str, cache_json: dict | None = None,
                 extra_env: dict | None = None):
        self.tag = tag
        self.secret = secrets.token_urlsafe(24)
        self.port = _free_port()
        self.model_file = LOG_DIR / f"model_{tag}_{RUN}.yml"
        self.stdout_file = LOG_DIR / f"node_{tag}_{RUN}.log"
        self.stmt_file = LOG_DIR / f"stmts_{tag}_{RUN}.jsonl"
        self.model_file.write_text(model_yaml, encoding="utf-8")
        self.stmt_file.write_text("", encoding="utf-8")
        p = conninfo_to_dict(reader_dsn)
        env = dict(os.environ)
        env.update({
            "GATE_ENGINE": "postgres", "GATE_MODEL_FILE": str(self.model_file), "GATE_CUBE_PORT": str(self.port),
            "GATE_STMT_LOG": str(self.stmt_file), "GATE_CACHE_JSON": json.dumps(cache_json or {}),
            "GATE_CUBE_SECRET": self.secret, "GATE_PG_HOST": str(p["host"]), "GATE_PG_PORT": str(p["port"]),
            "GATE_PG_DB": p["dbname"], "GATE_PG_USER": p["user"], "GATE_PG_PASSWORD": p["password"],
            "CUBEJS_LOG_LEVEL": "warn",
        })
        env.update(extra_env or {})
        self._out = open(self.stdout_file, "wb")
        self.proc = subprocess.Popen(["node", "server.js"], cwd=CUBE_DIR, env=env, stdout=self._out,
                                     stderr=subprocess.STDOUT)
        self.pid = self.proc.pid
        self.base = f"http://127.0.0.1:{self.port}"
        self._wait_ready()
        self.settings = self._read_settings()

    def _wait_ready(self, timeout: float = 90.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.proc.poll() is not None:
                raise RuntimeError(f"node server exited early (code {self.proc.returncode}); see {self.stdout_file.name}")
            try:
                if httpx.get(f"{self.base}/readyz", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("node server not ready in time")

    def _read_settings(self) -> dict:
        for line in self.stdout_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("GATE_SETTINGS "):
                return json.loads(line[len("GATE_SETTINGS "):])
        return {}

    def stop(self):
        """Kill only the PID we started."""
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
        self._out.close()

    # ---- tokens and REST
    def token(self, row_filters: list[dict] | None = None, policy: bool = False) -> str:
        pl = {"tenant_id": TENANT, "model_version": MODEL_VERSION, "iat": int(time.time()),
              "exp": int(time.time()) + 3600}
        if policy:
            pl["policy_required"] = True
            pl["row_filters"] = row_filters or []
        return jwt_hs256(pl, self.secret)

    def load(self, token: str, query: dict, wait: float = 120.0, cache: str | None = None) -> dict:
        """POST /load, following 'Continue wait'. `cache` = the top-level request parameter (body.cache).
        Returns {ok, data|error}."""
        t0 = time.time()
        body_in = {"query": query, **({"cache": cache} if cache else {})}
        while True:
            r = httpx.post(f"{self.base}/cubejs-api/v1/load", json=body_in,
                           headers={"Authorization": token}, timeout=130)
            body = r.json()
            if body.get("error") == "Continue wait" and time.time() - t0 < wait:
                time.sleep(0.2)
                continue
            if r.status_code == 200 and "error" not in body:
                return {"ok": True, "data": body.get("data", []), "body": body}
            return {"ok": False, "error": str(body.get("error"))[:600], "status": r.status_code}

    def sql(self, token: str, query: dict) -> dict:
        """POST /sql (compile only; no warehouse statement). Returns {ok, sql, params, alias_to_member}."""
        r = httpx.post(f"{self.base}/cubejs-api/v1/sql", json={"query": query},
                       headers={"Authorization": token}, timeout=60)
        body = r.json()
        if r.status_code != 200 or "error" in body:
            return {"ok": False, "error": str(body.get("error"))[:600], "status": r.status_code}
        s = body["sql"]
        text, params = s["sql"][0], s["sql"][1]
        return {"ok": True, "sql": text, "params": params, "alias_to_member": s.get("aliasNameToMember", {}),
                "raw": s}

    # ---- warehouse statement log
    def statements(self, since_ms: int = 0, until_ms: int | None = None) -> list[dict]:
        out = []
        for line in self.stmt_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec["ts"] >= since_ms and (until_ms is None or rec["ts"] <= until_ms):
                out.append(rec)
        return out


def now_ms() -> int:
    return int(time.time() * 1000)


def count_by_tag(stmts: list[dict]) -> dict:
    out: dict = {}
    for s in stmts:
        out[s["tag"]] = out.get(s["tag"], 0) + 1
    return out


# ---------------------------------------------------------------- value normalisation / comparison
def _norm(v, as_measure: bool):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float, decimal.Decimal)):
        return decimal.Decimal(str(v)).normalize() if v != 0 else decimal.Decimal(0)
    if as_measure:
        d = decimal.Decimal(v)
        return d.normalize() if d != 0 else decimal.Decimal(0)
    return v


def table(rows: list[dict], cols: list[tuple[str, bool]]) -> list[tuple]:
    """rows -> sorted list of tuples over cols [(name, is_measure)], NULL kept as None, numbers as Decimal."""
    out = [tuple(_norm(r.get(c), m) for c, m in cols) for r in rows]
    return sorted(out, key=lambda t: tuple((x is None, str(x)) for x in t))


def diff(a: list[tuple], b: list[tuple], limit: int = 5) -> str:
    sa, sb = set(a), set(b)
    only_a, only_b = [x for x in a if x not in sb], [x for x in b if x not in sa]
    return f"rows {len(a)} vs {len(b)}; only-left {only_a[:limit]}; only-right {only_b[:limit]}"


# ---------------------------------------------------------------- SQL helpers
def lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float, decimal.Decimal)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def inline_params(sql: str, params: list) -> str:
    """Replace Cube's $n placeholders by SQL literals (untyped, like a text bind)."""
    return re.sub(r"\$(\d+)", lambda m: lit(params[int(m.group(1)) - 1]), sql)


def shift_params(sql: str, by: int) -> str:
    return re.sub(r"\$(\d+)", lambda m: f"${int(m.group(1)) + by}", sql)


def nullsafe_full_join(left: str, right: str, key: str = "k") -> str:
    """FULL OUTER JOIN of two derived tables on a key where NULL matches NULL (an equality that Postgres can hash)."""
    return (f"({left}) l FULL OUTER JOIN ({right}) r ON (l.{key} IS NULL) = (r.{key} IS NULL) "
            f"AND COALESCE(l.{key}::text, '') = COALESCE(r.{key}::text, '')")


def pretty_table(header: list[str], rows: list[list]) -> str:
    cells = [header] + [[str(c) for c in r] for r in rows]
    w = [max(len(r[i]) for r in cells) for i in range(len(header))]
    line = lambda r: " | ".join(c.ljust(w[i]) for i, c in enumerate(r))  # noqa: E731
    return "\n".join([line(cells[0]), "-+-".join("-" * x for x in w)] + [line(r) for r in cells[1:]])


def load_doc(name: str) -> dict:
    p = ROOT / "tests" / "fixtures" / name / "model.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def stdout_utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
