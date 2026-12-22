from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_settings


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  filename TEXT NOT NULL,
  sha256 TEXT,
  size_bytes INTEGER DEFAULT 0,
  page_count INTEGER DEFAULT 0,
  kind TEXT DEFAULT 'unknown',
  status TEXT DEFAULT 'uploaded',
  original_path TEXT,
  canonical_path TEXT,
  meta_json TEXT DEFAULT '{}',
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  status TEXT DEFAULT 'queued',
  stage TEXT DEFAULT 'uploaded',
  progress REAL DEFAULT 0,
  message TEXT DEFAULT '',
  error TEXT DEFAULT '',
  attempts INTEGER DEFAULT 0,
  created_at TEXT,
  updated_at TEXT,
  started_at TEXT,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_doc ON jobs(doc_id);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT,
  ts TEXT,
  stage TEXT,
  level TEXT DEFAULT 'info',
  message TEXT,
  data_json TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_job ON events(job_id);
CREATE TABLE IF NOT EXISTS results (
  doc_id TEXT PRIMARY KEY,
  json TEXT NOT NULL,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS audits (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id TEXT,
  field_id TEXT,
  old_value TEXT,
  new_value TEXT,
  old_status TEXT,
  new_status TEXT,
  actor TEXT,
  note TEXT,
  ts TEXT
);
CREATE INDEX IF NOT EXISTS idx_audits_doc ON audits(doc_id);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
"""


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "documents").mkdir(exist_ok=True)
        self.db_path = self.data_dir / "contractzee.db"
        self._lock = threading.RLock()
        self._local = threading.local()
        with self._conn() as c:
            c.executescript(SCHEMA)
        self.set_meta("schema_version", "1")

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    # meta -----------------------------------------------------------------
    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            c = self._conn()
            c.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            c.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        c = self._conn()
        row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    # documents ------------------------------------------------------------
    def create_document(self, filename: str, original_path: Path, size_bytes: int, sha256: str = "") -> str:
        doc_id = uuid.uuid4().hex[:16]
        now = utcnow()
        with self._lock:
            c = self._conn()
            c.execute(
                "INSERT INTO documents(id,filename,sha256,size_bytes,status,original_path,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (doc_id, filename, sha256, size_bytes, "uploaded", str(original_path), now, now),
            )
            c.commit()
        return doc_id

    def find_by_sha(self, sha256: str) -> dict[str, Any] | None:
        if not sha256:
            return None
        row = self._conn().execute(
            "SELECT * FROM documents WHERE sha256=? ORDER BY created_at DESC LIMIT 1", (sha256,)
        ).fetchone()
        return dict(row) if row else None

    def update_document(self, doc_id: str, **fields: Any) -> None:
        if not fields:
            return
        if "meta" in fields:
            fields["meta_json"] = json.dumps(fields.pop("meta"), ensure_ascii=False)
        fields["updated_at"] = utcnow()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            c = self._conn()
            c.execute(f"UPDATE documents SET {cols} WHERE id=?", (*fields.values(), doc_id))
            c.commit()

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        row = self._conn().execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["meta"] = json.loads(d.pop("meta_json", "{}") or "{}")
        except json.JSONDecodeError:
            d["meta"] = {}
        return d

    def list_documents(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self._conn().execute(
            "SELECT * FROM documents ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            try:
                d["meta"] = json.loads(d.pop("meta_json", "{}") or "{}")
            except json.JSONDecodeError:
                d["meta"] = {}
            job = self.latest_job_for_doc(d["id"])
            d["job"] = job
            out.append(d)
        return out

    def delete_document(self, doc_id: str) -> None:
        with self._lock:
            c = self._conn()
            c.execute("DELETE FROM audits WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM results WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM events WHERE job_id IN (SELECT id FROM jobs WHERE doc_id=?)", (doc_id,))
            c.execute("DELETE FROM jobs WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM documents WHERE id=?", (doc_id,))
            c.commit()

    # jobs -----------------------------------------------------------------
    def create_job(self, doc_id: str) -> str:
        job_id = uuid.uuid4().hex[:16]
        now = utcnow()
        with self._lock:
            c = self._conn()
            c.execute(
                "INSERT INTO jobs(id,doc_id,status,stage,progress,message,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (job_id, doc_id, "queued", "queued", 0.0, "Queued", now, now),
            )
            c.execute(
                "UPDATE documents SET status='queued', updated_at=? WHERE id=?", (now, doc_id)
            )
            c.commit()
        return job_id

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utcnow()
        if fields.get("status") == "running" and "started_at" not in fields:
            fields["started_at"] = utcnow()
        if fields.get("status") in ("done", "failed"):
            fields["finished_at"] = utcnow()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            c = self._conn()
            c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
            row = c.execute("SELECT doc_id,status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row:
                c.execute("UPDATE documents SET status=?, updated_at=? WHERE id=?", (row["status"], utcnow(), row["doc_id"]))
            c.commit()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self._conn().execute(
            "SELECT j.*, d.filename as filename FROM jobs j LEFT JOIN documents d ON d.id=j.doc_id WHERE j.id=?",
            (job_id,),
        ).fetchone()
        return dict(row) if row else None

    def latest_job_for_doc(self, doc_id: str) -> dict[str, Any] | None:
        row = self._conn().execute(
            "SELECT * FROM jobs WHERE doc_id=? ORDER BY created_at DESC LIMIT 1", (doc_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_jobs(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self._conn().execute(
            "SELECT j.*, d.filename as filename FROM jobs j LEFT JOIN documents d ON d.id=j.doc_id ORDER BY j.created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    # events ---------------------------------------------------------------
    def add_event(self, job_id: str, stage: str, message: str, level: str = "info", data: dict | None = None) -> None:
        with self._lock:
            c = self._conn()
            c.execute(
                "INSERT INTO events(job_id,ts,stage,level,message,data_json) VALUES(?,?,?,?,?,?)",
                (job_id, utcnow(), stage, level, message, json.dumps(data or {}, ensure_ascii=False)),
            )
            c.commit()

    def list_events(self, job_id: str, after_id: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        rows = self._conn().execute(
            "SELECT * FROM events WHERE job_id=? AND id>? ORDER BY id LIMIT ?", (job_id, after_id, limit)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["data"] = json.loads(d.pop("data_json", "{}") or "{}")
            except json.JSONDecodeError:
                d["data"] = {}
            out.append(d)
        return out

    # results --------------------------------------------------------------
    def save_result(self, doc_id: str, result: dict[str, Any]) -> None:
        now = utcnow()
        payload = json.dumps(result, ensure_ascii=False)
        with self._lock:
            c = self._conn()
            c.execute(
                "INSERT INTO results(doc_id,json,created_at,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(doc_id) DO UPDATE SET json=excluded.json, updated_at=excluded.updated_at",
                (doc_id, payload, now, now),
            )
            c.commit()

    def get_result(self, doc_id: str) -> dict[str, Any] | None:
        row = self._conn().execute("SELECT json FROM results WHERE doc_id=?", (doc_id,)).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["json"])
        except json.JSONDecodeError:
            return None

    # audits ---------------------------------------------------------------
    def add_audit(self, doc_id: str, field_id: str, old_value: str | None, new_value: str | None,
                  old_status: str, new_status: str, actor: str, note: str) -> None:
        with self._lock:
            c = self._conn()
            c.execute(
                "INSERT INTO audits(doc_id,field_id,old_value,new_value,old_status,new_status,actor,note,ts) VALUES(?,?,?,?,?,?,?,?,?)",
                (doc_id, field_id, old_value, new_value, old_status, new_status, actor, note, utcnow()),
            )
            c.commit()

    def list_audits(self, doc_id: str) -> list[dict[str, Any]]:
        rows = self._conn().execute(
            "SELECT * FROM audits WHERE doc_id=? ORDER BY id DESC", (doc_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    # stats ----------------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        c = self._conn()
        docs = c.execute("SELECT COUNT(*) n FROM documents").fetchone()["n"]
        pages = c.execute("SELECT COALESCE(SUM(page_count),0) n FROM documents").fetchone()["n"]
        done = c.execute("SELECT COUNT(*) n FROM documents WHERE status='done'").fetchone()["n"]
        failed = c.execute("SELECT COUNT(*) n FROM documents WHERE status='failed'").fetchone()["n"]
        return {"documents": docs, "pages": pages, "done": done, "failed": failed}


_store: Store | None = None
_store_lock = threading.Lock()


def get_store() -> Store:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = Store(get_settings().data_dir)
    return _store
