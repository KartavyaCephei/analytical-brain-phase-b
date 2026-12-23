"""The Cube Core Node process (B8): start, ready check, stop by its own PID, model registration, JWT.

Rules kept here:
- the child gets an explicit environment ALLOWLIST, never os.environ copied (no admin DSN, no STORE_DSN, no
  API keys); the only database login that reaches it is the READ-ONLY reader login passed in;
- a per-process random secret signs the JWTs (HS256); it never leaves this object;
- start-up failure stops the child by its own PID before the error is raised;
- the models directory is a private temp directory; models are written to <dir>/<tenant>/<version>/model.yml.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx
from psycopg.conninfo import conninfo_to_dict

from phase_b.config import LIMITS

SERVER_DIR = Path(__file__).resolve().parent / "server"
# What node needs to run on Windows or POSIX, and nothing else.
ENV_ALLOWLIST = ("PATH", "SYSTEMROOT", "SystemRoot", "WINDIR", "TEMP", "TMP", "TMPDIR", "COMSPEC", "PATHEXT",
                 "LANG", "LC_ALL")
_SEGMENT = re.compile(r"^[A-Za-z0-9_]+$")
WEEK_STARTS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class CubeStartError(RuntimeError):
    pass


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def jwt_hs256(payload: dict, secret: str) -> str:
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CubeProcess:
    """One node process running server.js. `stop()` ends only the PID this object started."""

    def __init__(self, reader_dsn: str | None = None, *, engine: str = "postgres",
                 pool_size: int = LIMITS.max_parallel_warehouse_statements, node: str = "node",
                 ready_timeout: float = 90.0, statement_log: bool = False, server_dir: Path | None = None,
                 extra_env: dict[str, str] | None = None):
        if engine not in ("postgres", "mssql"):
            raise ValueError("engine must be postgres or mssql")
        if engine == "postgres" and not reader_dsn:
            raise ValueError("postgres needs the READ-ONLY reader DSN")
        self.engine, self.pool_size, self.node = engine, pool_size, node
        self._reader = conninfo_to_dict(reader_dsn) if reader_dsn else {}
        self._ready_timeout = ready_timeout
        self._statement_log = statement_log
        self._server_dir = server_dir or SERVER_DIR
        self._extra_env = dict(extra_env or {})
        self._secret = secrets.token_urlsafe(32)          # per process, never printed
        self.port = 0
        self.proc: subprocess.Popen | None = None
        self.pid: int | None = None
        self._tmp: Path | None = None
        self._out = None

    # ---- environment (an allowlist; tests assert on it)
    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def model_dir(self) -> Path:
        assert self._tmp is not None
        return self._tmp / "models"

    @property
    def statement_log_path(self) -> Path:
        assert self._tmp is not None
        return self._tmp / "statements.jsonl"

    def child_env(self) -> dict[str, str]:
        env = {k: os.environ[k] for k in ENV_ALLOWLIST if k in os.environ}
        env.update({
            "CEPHEI_ENGINE": self.engine, "CEPHEI_MODEL_DIR": str(self.model_dir),
            "CEPHEI_CUBE_PORT": str(self.port), "CEPHEI_CUBE_SECRET": self._secret,
            "CEPHEI_POOL_SIZE": str(self.pool_size), "CUBEJS_LOG_LEVEL": "warn",
            "CUBEJS_DB_QUERY_LIMIT": str(LIMITS.rule_inner_cap),       # the most rows a query may ask for
        })
        if self.engine == "postgres":
            r = self._reader
            env.update({"CEPHEI_PG_HOST": str(r["host"]), "CEPHEI_PG_PORT": str(r.get("port", 5432)),
                        "CEPHEI_PG_DB": r["dbname"], "CEPHEI_PG_USER": r["user"],
                        "CEPHEI_PG_PASSWORD": r.get("password", "")})
        if self._statement_log:
            env["CEPHEI_STMT_LOG"] = str(self.statement_log_path)
        env.update(self._extra_env)
        return env

    # ---- life cycle
    def start(self) -> "CubeProcess":
        if self.proc is not None:
            raise CubeStartError("already started")
        self._tmp = Path(tempfile.mkdtemp(prefix="cephei_cube_"))
        self.model_dir.mkdir()
        self.statement_log_path.write_text("", encoding="utf-8")
        self.port = _free_port()
        self._out = open(self._tmp / "node.log", "wb")
        try:
            self.proc = subprocess.Popen([self.node, "server.js"], cwd=self._server_dir, env=self.child_env(),
                                         stdout=self._out, stderr=subprocess.STDOUT)
            self.pid = self.proc.pid
            self._wait_ready()
        except BaseException as e:
            tail = self.node_log()[-600:]
            self.stop()                                   # by its own PID, also when start-up fails
            if isinstance(e, CubeStartError) and tail:
                raise CubeStartError(f"{e}; node log tail: {tail}") from None
            raise
        return self

    def _wait_ready(self) -> None:
        t0 = time.time()
        while time.time() - t0 < self._ready_timeout:
            if self.proc.poll() is not None:
                raise CubeStartError(f"node exited early (code {self.proc.returncode})")
            try:
                if httpx.get(f"{self.base_url}/readyz", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        raise CubeStartError("node not ready in time")

    def stop(self) -> None:
        """Terminate, then kill, the node process this object started (and nothing else)."""
        p = self.proc
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=10)
        if self._out is not None:
            self._out.close()
            self._out = None
        if self._tmp is not None:
            shutil.rmtree(self._tmp, ignore_errors=True)  # our own temp dir: no junction inside
            self._tmp = None

    def __enter__(self) -> "CubeProcess":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    def node_log(self) -> str:
        return (self._tmp / "node.log").read_text(encoding="utf-8", errors="replace") if self._tmp else ""

    def statements(self) -> list[str]:
        """SQL texts that reached the warehouse connection of Cube (tests: must stay empty on compile)."""
        if not self._statement_log or self._tmp is None:
            return []
        return [json.loads(x)["sql"] for x in self.statement_log_path.read_text(encoding="utf-8").splitlines() if x]

    # ---- models and tokens
    def register_model(self, tenant_id: str, model_version: int | str, model_yaml: str, week_start: str = "mon") -> None:
        t, v = str(tenant_id), str(model_version)
        if not _SEGMENT.match(t) or not _SEGMENT.match(v):
            raise ValueError("tenant_id and model_version must match [A-Za-z0-9_]+")
        if week_start not in WEEK_STARTS:
            raise ValueError(f"week_start must be one of {WEEK_STARTS}")
        d = self.model_dir / t / v
        d.mkdir(parents=True, exist_ok=True)
        for name, text in (("meta.json", json.dumps({"week_start": week_start})), ("model.yml", model_yaml)):
            tmp = d / (name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, d / name)                     # model.yml last: the server reads it as the marker

    def token(self, payload: dict, ttl_seconds: int = 300) -> str:
        now = int(time.time())
        return jwt_hs256({**payload, "iat": now, "exp": now + ttl_seconds}, self._secret)
