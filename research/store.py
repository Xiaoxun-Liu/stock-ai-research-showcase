"""Single-writer SQLite commits and content-addressed raw blobs.

Roles do not share a write connection. A second runtime fails to take the
lock. Blob bytes are fsynced and checked against their hash before the
database transaction is allowed to reference them.
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import time
from pathlib import Path

from research.canon import sha256_bytes
from research.errors import ResearchError

SCHEMA = """
CREATE TABLE IF NOT EXISTS commits (
    seq INTEGER PRIMARY KEY,
    commit_id TEXT UNIQUE NOT NULL,
    command_id TEXT UNIQUE NOT NULL,
    parent_commit_id TEXT,
    intent TEXT NOT NULL,
    namespace TEXT NOT NULL,
    input_root TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bar_versions (
    commit_seq INTEGER NOT NULL,
    lineage_key TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    symbol TEXT NOT NULL,
    session_date TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gates (
    commit_seq INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    gate TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    detail_json TEXT NOT NULL
);
"""


class WriterLock:
    def __init__(self, workspace):
        self.workspace = Path(workspace)
        self.fd = None

    def acquire(self):
        self.workspace.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.workspace / "writer.lock", os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(fd)
            raise ResearchError("WriterRejected", "another runtime holds the single writer lock") from exc
        self.fd = fd

    def release(self):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


def hold_writer(workspace, ready_path, release_path):
    """Hold the lock until `release_path` appears. Used to prove exclusion."""

    lock = WriterLock(workspace)
    lock.acquire()
    try:
        Path(ready_path).write_text("ready", encoding="utf-8")
        deadline = time.time() + 30
        while not Path(release_path).exists() and time.time() < deadline:
            time.sleep(0.05)
    finally:
        lock.release()


def open_writer(workspace):
    path = Path(workspace) / "canonical.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def open_reader(workspace):
    path = Path(workspace) / "canonical.sqlite"
    if not path.exists():
        raise ResearchError("CommitNotFound", "workspace has no committed runtime")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def init_schema(conn):
    conn.executescript(SCHEMA)


def log_rejection(workspace, error: ResearchError):
    path = Path(workspace) / "rejections.jsonl"
    line = json.dumps(error.to_dict(), ensure_ascii=False, sort_keys=True) + "\n"
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def write_blobs(workspace, files: list[dict]):
    objects = Path(workspace) / "objects"
    incoming = objects / ".incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    for info in files:
        digest = info["sha256"]
        data = info["bytes"]
        final = objects / digest
        if final.exists():
            existing = final.read_bytes()
            if existing != data or sha256_bytes(existing) != digest:
                raise ResearchError("CorruptBlob", "stored blob does not match its content hash", {"sha256": digest})
            continue
        tmp = incoming / f"{digest}.{os.getpid()}.{time.time_ns()}"
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        try:
            view = memoryview(data)
            offset = 0
            while offset < len(view):
                offset += os.write(fd, view[offset:])
            os.fsync(fd)
        finally:
            os.close(fd)
        written = tmp.read_bytes()
        if written != data or sha256_bytes(written) != digest:
            os.unlink(tmp)
            raise ResearchError("CorruptBlob", "blob fsync verification failed", {"sha256": digest})
        os.replace(tmp, final)
        _fsync_dir(objects)


def fetch_commit_by_command(conn, command_id):
    return conn.execute("SELECT * FROM commits WHERE command_id = ?", (command_id,)).fetchone()


def fetch_commit(conn, commit_id):
    row = conn.execute("SELECT * FROM commits WHERE commit_id = ?", (commit_id,)).fetchone()
    if row is None:
        raise ResearchError("CommitNotFound", "commit does not exist", {"commit_id": commit_id})
    return row


def next_seq(conn) -> int:
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 AS seq FROM commits").fetchone()
    return int(row["seq"])


def parent_commit_id(conn):
    row = conn.execute("SELECT commit_id FROM commits ORDER BY seq DESC LIMIT 1").fetchone()
    return None if row is None else row["commit_id"]


def load_lineage(conn) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for row in conn.execute("SELECT lineage_key, payload_hash FROM bar_versions"):
        found.setdefault(row["lineage_key"], set()).add(row["payload_hash"])
    return found


def commit_count(conn) -> int:
    return int(conn.execute("SELECT COUNT(*) AS n FROM commits").fetchone()["n"])


def insert_commit(conn, payload: dict, bars: list[dict], gates: list[dict]):
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """
            INSERT INTO commits (
                seq, commit_id, command_id, parent_commit_id, intent, namespace, input_root, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["seq"],
                payload["commit_id"],
                payload["command_id"],
                payload["parent_commit_id"],
                payload["intent"],
                payload["namespace"],
                payload["input_root"],
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
            ),
        )
        conn.executemany(
            """
            INSERT INTO bar_versions (
                commit_seq, lineage_key, payload_hash, symbol, session_date, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    payload["seq"],
                    bar["lineage_key"],
                    bar["payload_hash"],
                    bar["symbol"],
                    bar["session_date"],
                    json.dumps(bar["payload"], ensure_ascii=False, sort_keys=True),
                )
                for bar in bars
            ],
        )
        conn.executemany(
            """
            INSERT INTO gates (commit_seq, symbol, gate, status, reason, detail_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    payload["seq"],
                    gate["symbol"],
                    gate["gate"],
                    gate["status"],
                    gate["reason"],
                    json.dumps(gate["detail"], ensure_ascii=False, sort_keys=True),
                )
                for gate in gates
            ],
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _fsync_dir(path: Path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
