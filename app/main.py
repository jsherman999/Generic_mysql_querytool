from __future__ import annotations

import csv
import io
import os
import re
import time
import json
import uuid
import queue
import shutil
import signal
import string
import threading
from pathlib import Path
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import FastAPI, Request, Form, Depends, HTTPException, Response
from fastapi import UploadFile, File, Query
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, ValidationError
from starlette.background import BackgroundTask

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, CursorResult, URL
from sqlalchemy.exc import SQLAlchemyError

# ---------- Config ----------
APP_HOST = os.getenv("APP_HOST", "0.0.0.0")
APP_PORT = int(os.getenv("APP_PORT", "8000"))
CONN_TTL_MIN = int(os.getenv("CONN_TTL_MIN", "30"))
EXPORT_TTL_MIN = int(os.getenv("EXPORT_TTL_MIN", "60"))
MAX_EXPORT_MB = int(os.getenv("MAX_EXPORT_MB", "1024"))  # safety cap
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", "/tmp/exports"))
EXPORT_DIR.mkdir(parents=True, exist_ok=True)

# ---------- App ----------
app = FastAPI(title="MySQL Schema Explorer", version="1.0.0")
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

# ---------- Connection registry ----------
class ConnRecord(BaseModel):
    model_config = {"arbitrary_types_allowed": True}

    engine: Engine
    database: str
    created_at: float
    last_used: float

class Registry:
    def __init__(self):
        self._lock = threading.RLock()
        self._by_token: Dict[str, ConnRecord] = {}

    def add(self, token: str, rec: ConnRecord) -> None:
        with self._lock:
            self._by_token[token] = rec

    def get(self, token: str) -> ConnRecord:
        with self._lock:
            rec = self._by_token.get(token)
            if not rec:
                raise KeyError("invalid token")
            return rec

    def touch(self, token: str) -> None:
        with self._lock:
            if token in self._by_token:
                self._by_token[token].last_used = time.time()

    def discard(self, token: str) -> None:
        with self._lock:
            rec = self._by_token.pop(token, None)
        if rec:
            try:
                rec.engine.dispose()
            except Exception:
                pass

    def purge_expired(self, ttl_minutes: int) -> int:
        now = time.time()
        exp = now - ttl_minutes * 60
        removed = 0
        toks: List[str] = []
        with self._lock:
            for tok, rec in self._by_token.items():
                if rec.last_used < exp:
                    toks.append(tok)
        for tok in toks:
            self.discard(tok)
            removed += 1
        return removed

registry = Registry()

# ---------- GC thread ----------
def gc_loop() -> None:
    while True:
        try:
            removed_conn = registry.purge_expired(CONN_TTL_MIN)
            # purge old exports
            removed_files = 0
            cutoff = time.time() - EXPORT_TTL_MIN * 60
            for p in EXPORT_DIR.glob("**/*"):
                try:
                    if p.is_file() and p.stat().st_mtime < cutoff:
                        p.unlink(missing_ok=True)
                        removed_files += 1
                except Exception:
                    pass
        finally:
            time.sleep(60)

threading.Thread(target=gc_loop, daemon=True).start()

# ---------- Models ----------
class ConnectForm(BaseModel):
    host: str
    port: int = 3306
    user: str
    password: str
    database: str
    ssl_mode: Optional[str] = None  # None, VERIFY_IDENTITY, PREFERRED, REQUIRED
    ssl_ca: Optional[str] = None

ALLOWED_READONLY_PREFIXES = ("SELECT", "SHOW", "DESCRIBE", "EXPLAIN", "WITH")

def build_mysql_url(cfg: ConnectForm) -> str:
    # Avoid logging secrets; return URL string
    # Users may provide ssl args; we attach as query params
    query: Dict[str, Any] = {"charset": "utf8mb4"}
    if cfg.ssl_mode:
        query["ssl_mode"] = cfg.ssl_mode
    if cfg.ssl_ca:
        query["ssl_ca"] = cfg.ssl_ca
    url = URL.create(
        drivername="mysql+pymysql",
        username=cfg.user,
        password=cfg.password,
        host=cfg.host,
        port=cfg.port,
        database=cfg.database,
        query=query,
    )
    return str(url)

def create_engine_for_cfg(cfg: ConnectForm) -> Engine:
    url = build_mysql_url(cfg)
    # pre_ping guards stale connections; pool size conservative
    return create_engine(url, pool_pre_ping=True, future=True)

# ---------- Helpers ----------
def classify_sql(sql: str) -> str:
    head = re.sub(r"/\*.*?\*/", "", sql, flags=re.S).strip()
    m = re.match(r"(?is)^\s*(\w+)", head)
    op = (m.group(1) if m else "").upper()
    return op

def is_readonly(sql: str) -> bool:
    op = classify_sql(sql)
    return op.startswith(ALLOWED_READONLY_PREFIXES) if op else False

def redact_url(url: str) -> str:
    return re.sub(r"://([^:]+):[^@]+@", r"://\1:***@", url)

def ensure_export_limits(path: Path) -> None:
    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > MAX_EXPORT_MB:
        raise HTTPException(413, f"Export exceeds MAX_EXPORT_MB={MAX_EXPORT_MB}")

def stream_json_from_csv(csv_path: Path) -> Iterable[bytes]:
    # Stream JSON array from CSV safely
    with csv_path.open("r", newline="") as f:
        reader = csv.reader(f)
        headers = next(reader, None)
        if headers is None:
            yield b"[]"
            return
        yield b"["
        first = True
        for row in reader:
            obj = {headers[i]: row[i] if i < len(row) else None for i in range(len(headers))}
            chunk = json.dumps(obj, ensure_ascii=False)
            if first:
                yield chunk.encode("utf-8")
                first = False
            else:
                yield b"," + chunk.encode("utf-8")
        yield b"]"

def safe_uuid() -> str:
    return uuid.uuid4().hex

def write_rows_to_csv(header: List[str], rows: Iterable[Tuple[Any, ...]], dest: Path) -> int:
    n = 0
    with dest.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow(list(r))
            n += 1
    return n

def limited_text_buffer(header: List[str], rows_iter: Iterable[Tuple[Any, ...]], max_lines: int = 100) -> Tuple[List[str], int]:
    # Produces up to max_lines of TSV lines (including header)
    lines: List[str] = ["\t".join(header)]
    count = 0
    for r in rows_iter:
        if count < max_lines - 1:
            lines.append("\t".join("" if v is None else str(v) for v in r))
        count += 1
        if count >= max_lines - 1:
            # continue consuming silently; caller may need full count; we stop here for display
            pass
    # count is data rows consumed; display len(lines) <= max_lines
    return lines, count

def execute_sql(
    engine: Engine,
    sql: str,
    allow_writes: bool,
    export_dir: Path,
    display_lines: int = 100,
) -> Dict[str, Any]:
    start = time.time()
    op = classify_sql(sql)
    if not allow_writes and not is_readonly(sql):
        return {
            "error": f"Blocked non-read-only statement '{op}'. Enable 'Allow writes' to proceed.",
            "output_lines": [],
            "rowcount": 0,
            "duration_ms": int((time.time() - start) * 1000),
            "export_job": None,
            "truncated": False,
        }
    try:
        with engine.connect() as conn:
            result = conn.exec_driver_sql(sql)
            # Non-result statements
            if not result.returns_rows:
                affected = result.rowcount
                conn.commit()
                return {
                    "error": "",
                    "output_lines": [f"{op} OK; rows affected: {affected}"],
                    "rowcount": affected,
                    "duration_ms": int((time.time() - start) * 1000),
                    "export_job": None,
                    "truncated": False,
                }
            # Result set: stream to CSV and collect display buffer
            header = list(result.keys())
            job_id = safe_uuid()
            csv_path = export_dir / f"{job_id}.csv"
            # We need two passes over rows: one for buffer (first <=100) & one for export.
            # Efficient approach: tee the iterator by materializing small head while streaming all rows to disk.
            display_lines_list: List[str] = ["\t".join(header)]
            data_rows: List[Tuple[Any, ...]] = []
            max_buffer = max(0, display_lines - 1)
            fetched = 0

            # Stream to CSV while capturing first <=100 rows for display:
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(header)
                for row in result.mappings():  # mappings gives dict-like; preserve keys order
                    tup = tuple(row[k] for k in header)
                    if fetched < max_buffer:
                        display_lines_list.append("\t".join("" if v is None else str(v) for v in tup))
                    w.writerow(tup)
                    fetched += 1

            ensure_export_limits(csv_path)
            duration_ms = int((time.time() - start) * 1000)
            return {
                "error": "",
                "output_lines": display_lines_list,
                "rowcount": fetched,
                "duration_ms": duration_ms,
                "export_job": {
                    "job_id": job_id,
                    "csv": f"/export/{job_id}.csv",
                    "json": f"/export/{job_id}.json",
                    "path": str(csv_path),
                },
                "truncated": fetched > max_buffer,
            }
    except SQLAlchemyError as e:
        # Do not leak creds; return concise DB error
        return {
            "error": str(e.__class__.__name__) + (f": {e.orig}" if getattr(e, "orig", None) else f": {e}"),
            "output_lines": [],
            "rowcount": 0,
            "duration_ms": int((time.time() - start) * 1000),
            "export_job": None,
            "truncated": False,
        }

# ---------- Schema ----------
def fetch_schema(engine: Engine, database: str) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"database": database, "tables": []}
    with engine.connect() as conn:
        tables = conn.exec_driver_sql(
            """
            SELECT TABLE_NAME, TABLE_TYPE
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA = :db
            ORDER BY TABLE_NAME
            """,
            {"db": database},
        ).all()
        for (tname, ttype) in tables:
            cols = conn.exec_driver_sql(
                """
                SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, COLUMN_KEY, EXTRA
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = :db AND TABLE_NAME = :t
                ORDER BY ORDINAL_POSITION
                """,
                {"db": database, "t": tname},
            ).all()
            # Primary keys
            pks = set(
                c[0] for c in cols if (c[4] or "").upper() == "PRI"
            )
            # Foreign keys
            fks = conn.exec_driver_sql(
                """
                SELECT k.COLUMN_NAME, k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME
                FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE k
                WHERE k.TABLE_SCHEMA=:db AND k.TABLE_NAME=:t AND k.REFERENCED_TABLE_NAME IS NOT NULL
                """,
                {"db": database, "t": tname},
            ).all()
            fk_map = {c: (rt, rc) for (c, rt, rc) in fks}
            schema["tables"].append(
                {
                    "name": tname,
                    "type": ttype,
                    "columns": [
                        {
                            "name": c[0],
                            "type": c[1],
                            "nullable": c[2] == "YES",
                            "default": c[3],
                            "pk": c[0] in pks,
                            "fk": fk_map.get(c[0]),
                            "extra": c[5],
                        }
                        for c in cols
                    ],
                }
            )
    return schema

# ---------- Routes ----------
@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.post("/connect")
def connect(
    request: Request,
    host: str = Form(...),
    port: int = Form(3306),
    user: str = Form(...),
    password: str = Form(...),
    database: str = Form(...),
    ssl_mode: Optional[str] = Form(None),
    ssl_ca: Optional[str] = Form(None),
):
    try:
        cfg = ConnectForm(
            host=host, port=port, user=user, password=password, database=database, ssl_mode=ssl_mode, ssl_ca=ssl_ca
        )
    except ValidationError as e:
        raise HTTPException(400, f"Invalid input: {e}")

    engine = create_engine_for_cfg(cfg)
    # Test connection early to fail fast
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
    except Exception as e:
        engine.dispose()
        raise HTTPException(400, f"Connection failed: {str(e)}")

    token = safe_uuid()
    registry.add(token, ConnRecord(engine=engine, database=cfg.database, created_at=time.time(), last_used=time.time()))
    resp = RedirectResponse(url=f"/db?conn={token}", status_code=303)
    resp.set_cookie("conn_token", token, httponly=True, samesite="lax")
    return resp

def get_conn_token(request: Request) -> str:
    token = request.query_params.get("conn") or request.cookies.get("conn_token")
    if not token:
        raise HTTPException(400, "Missing connection token. Reconnect.")
    return token

@app.get("/db", response_class=HTMLResponse)
def db_page(request: Request, conn: str = Depends(get_conn_token), refresh: int = Query(0)):
    try:
        rec = registry.get(conn)
    except KeyError:
        return RedirectResponse("/", 303)
    registry.touch(conn)
    schema = fetch_schema(rec.engine, rec.database)
    return templates.TemplateResponse(
        "db.html",
        {
            "request": request,
            "conn": conn,
            "schema": schema,
        },
    )

@app.post("/api/sql", response_class=HTMLResponse)
def api_sql(
    request: Request,
    conn: str = Depends(get_conn_token),
    sql: str = Form(...),
    allow_writes: Optional[bool] = Form(False),
):
    try:
        rec = registry.get(conn)
    except KeyError:
        raise HTTPException(400, "Invalid/expired connection. Reconnect.")
    registry.touch(conn)
    result = execute_sql(rec.engine, sql.strip(), bool(allow_writes), EXPORT_DIR)
    return templates.TemplateResponse(
        "partials/results.html",
        {
            "request": request,
            "res": result,
        },
    )

@app.get("/export/{job_id}.csv")
def export_csv(job_id: str):
    csv_path = EXPORT_DIR / f"{job_id}.csv"
    if not csv_path.exists():
        raise HTTPException(404, "Not found")
    ensure_export_limits(csv_path)
    headers = {
        "Content-Disposition": f'attachment; filename="result_{job_id}.csv"'
    }
    return StreamingResponse(csv_path.open("rb"), media_type="text/csv", headers=headers)

@app.get("/export/{job_id}.json")
def export_json(job_id: str):
    csv_path = EXPORT_DIR / f"{job_id}.csv"
    if not csv_path.exists():
        raise HTTPException(404, "Not found")
    ensure_export_limits(csv_path)
    headers = {
        "Content-Disposition": f'attachment; filename="result_{job_id}.json"'
    }
    return StreamingResponse(stream_json_from_csv(csv_path), media_type="application/json", headers=headers)

@app.get("/disconnect")
def disconnect(conn: str = Depends(get_conn_token)):
    registry.discard(conn)
    resp = RedirectResponse("/", 303)
    resp.delete_cookie("conn_token")
    return resp

@app.get("/healthz")
def healthz():
    return {"status": "ok", "time": datetime.utcnow().isoformat()}

# ---------- Shutdown hook ----------
def handle_sigterm(*_):
    # Dispose all engines and exit fast
    try:
        registry.purge_expired(0)
    finally:
        os._exit(0)

signal.signal(signal.SIGTERM, handle_sigterm)

# ---------- Entrypoint ----------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=APP_HOST, port=APP_PORT, reload=False)
