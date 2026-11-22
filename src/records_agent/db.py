"""SQLite ledger: the agent's own records, plus CMS changes made during the simulation.

The JSON files under data/ are the seed state of the firm's CMS. Anything the agent
writes to the CMS (comments, notes, documents, completions) is stored here and merged
on read, so the simulated CMS survives across processes.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from records_agent.config import DATA_DIR, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL, firm_id TEXT, task_id INTEGER,
    input TEXT, event_ids TEXT, sim_time TEXT,
    started_at TEXT NOT NULL, ended_at TEXT,
    status TEXT NOT NULL DEFAULT 'running', error TEXT
);
CREATE TABLE IF NOT EXISTS action_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER, thread_id TEXT, firm_id TEXT, task_id INTEGER, agent TEXT,
    tool TEXT NOT NULL, tool_call_id TEXT, args TEXT, result TEXT, status TEXT,
    at TEXT NOT NULL, logged_at TEXT, duration_ms INTEGER
);
CREATE TABLE IF NOT EXISTS model_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER, thread_id TEXT, agent TEXT, model TEXT,
    system_prompt TEXT, input_messages TEXT, tools TEXT, output TEXT,
    input_tokens INTEGER, output_tokens INTEGER, error TEXT,
    logged_at TEXT, duration_ms INTEGER
);
CREATE TABLE IF NOT EXISTS world_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER, thread_id TEXT, world_id INTEGER, action TEXT,
    request TEXT, response TEXT, sim_time TEXT, logged_at TEXT
);
CREATE TABLE IF NOT EXISTS outreach (
    id TEXT PRIMARY KEY,
    project_id INTEGER, channel TEXT, "to" TEXT, at TEXT,
    outcome TEXT, summary TEXT, source TEXT NOT NULL
);
-- Drafts are immutable: a revision is a new row. Versions count per (task, recipient);
-- drafts whose recipient wasn't recorded (recipient_key '') count towards every recipient.
CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL, project_id INTEGER,
    recipient_contact_id TEXT, recipient_key TEXT NOT NULL DEFAULT '', recipient_name TEXT,
    version INTEGER NOT NULL, label TEXT,
    subject TEXT, body TEXT, attachments TEXT, content_hash TEXT,
    source TEXT NOT NULL, source_comment_id INTEGER, created_at TEXT,
    UNIQUE (task_id, recipient_key, version)
);
-- A moment casebot asked someone to approve specific drafts (one comment, one or more drafts).
CREATE TABLE IF NOT EXISTS approval_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL, comment_id INTEGER UNIQUE, requested_from TEXT,
    source TEXT NOT NULL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS approval_request_drafts (
    request_id INTEGER NOT NULL REFERENCES approval_requests(id),
    draft_id INTEGER NOT NULL REFERENCES drafts(id),
    position INTEGER NOT NULL, content_hash TEXT,
    PRIMARY KEY (request_id, draft_id)
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id INTEGER NOT NULL REFERENCES drafts(id),
    approval_request_id INTEGER REFERENCES approval_requests(id), content_hash TEXT,
    approver TEXT, is_task_author INTEGER, source_comment_id INTEGER, at TEXT, source TEXT NOT NULL,
    confidence REAL, evidence TEXT,
    UNIQUE (draft_id, source_comment_id)
);
-- How a firm user's reply to an approval request was read. `kind` is the overall reading
-- (or 'mixed'); `decisions` is per draft: [{"draft_id", "label", "kind"}].
CREATE TABLE IF NOT EXISTS thread_signals (
    comment_id INTEGER PRIMARY KEY, note_id INTEGER NOT NULL, author TEXT,
    approval_request_id INTEGER, kind TEXT NOT NULL, decisions TEXT,
    confidence REAL, evidence TEXT, source TEXT NOT NULL, model TEXT, at TEXT
);
CREATE TABLE IF NOT EXISTS cms_comments (
    comment_id INTEGER PRIMARY KEY, note_id INTEGER NOT NULL,
    author TEXT, body TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS cms_notes (
    note_id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL,
    author TEXT, body TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS cms_documents (
    doc_id TEXT PRIMARY KEY, project_id INTEGER NOT NULL,
    filename TEXT, content TEXT, uploaded_at TEXT
);
CREATE TABLE IF NOT EXISTS cms_task_completions (
    note_id INTEGER PRIMARY KEY, completed_by TEXT, at TEXT
);
CREATE TABLE IF NOT EXISTS wakeups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL, firm_id TEXT, task_id INTEGER,
    due_at TEXT NOT NULL, reason TEXT, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL, firm_id TEXT, task_id INTEGER,
    type TEXT NOT NULL, payload TEXT, at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued', delivered_at TEXT
);
CREATE TABLE IF NOT EXISTS memory_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id TEXT, task_id INTEGER, proposed_change TEXT, evidence TEXT,
    score INTEGER, decision TEXT, rationale TEXT, applied_text TEXT, at TEXT
);
CREATE TABLE IF NOT EXISTS outbound_actions (
    id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, task_id INTEGER NOT NULL,
    contact_id TEXT NOT NULL, draft_id INTEGER NOT NULL UNIQUE, purpose TEXT NOT NULL,
    channel TEXT NOT NULL, destination TEXT NOT NULL, status TEXT NOT NULL, result TEXT
);
CREATE TABLE IF NOT EXISTS simulation_clock (id INTEGER PRIMARY KEY CHECK (id = 1), at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbound_receipts (
    external_id TEXT PRIMARY KEY, task_id INTEGER NOT NULL, contact_id TEXT NOT NULL,
    kind TEXT NOT NULL, summary TEXT NOT NULL, doc_id TEXT, at TEXT NOT NULL
);
"""


class Ledger:
    """Thread-safe wrapper around one SQLite connection."""

    def __init__(self, path: Path = DB_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._lock = threading.RLock()
        self._in_transaction = False
        self.conn.executescript(SCHEMA)
        with self.transaction():
            self._migrate()
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._seed_outreach()

    def _columns(self, table: str) -> set[str]:
        return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}

    def _migrate(self) -> None:
        """Bring a database created by an older version up to the current schema."""
        for name, kind in (("is_task_author", "INTEGER"), ("confidence", "REAL"), ("evidence", "TEXT"),
                           ("approval_request_id", "INTEGER"), ("content_hash", "TEXT")):
            if name not in self._columns("approvals"):
                self.conn.execute(f"ALTER TABLE approvals ADD COLUMN {name} {kind}")
        for table in ("outreach", "cms_notes", "cms_documents"):
            if "thread_id" not in self._columns(table):
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN thread_id TEXT")
        if "recipient_key" not in self._columns("drafts"):
            # Versions used to count per task; preserve optional fields from intermediate schemas.
            prior = self._columns("drafts")
            recipient_name, label, digest = (
                name if name in prior else "NULL" for name in ("recipient_name", "label", "content_hash")
            )
            self._migration_statements(f"""
                ALTER TABLE drafts RENAME TO drafts_old;
                CREATE TABLE drafts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id INTEGER NOT NULL, project_id INTEGER,
                    recipient_contact_id TEXT, recipient_key TEXT NOT NULL DEFAULT '', recipient_name TEXT,
                    version INTEGER NOT NULL, label TEXT,
                    subject TEXT, body TEXT, attachments TEXT, content_hash TEXT,
                    source TEXT NOT NULL, source_comment_id INTEGER, created_at TEXT,
                    UNIQUE (task_id, recipient_key, version)
                );
                INSERT INTO drafts (id, task_id, project_id, recipient_contact_id, recipient_key, version, subject, body,
                                    attachments, source, source_comment_id, created_at, recipient_name, label, content_hash)
                    SELECT id, task_id, project_id, recipient_contact_id, COALESCE(recipient_contact_id, ''), version,
                           subject, body, attachments, source, source_comment_id, created_at,
                           {recipient_name}, {label}, {digest} FROM drafts_old;
                DROP TABLE drafts_old;
            """)
        if "decisions" not in self._columns("thread_signals"):
            # Old signals were per single draft version; they are re-derived from the thread.
            self._migration_statements("""
                DROP TABLE thread_signals;
                CREATE TABLE thread_signals (
                    comment_id INTEGER PRIMARY KEY, note_id INTEGER NOT NULL, author TEXT,
                    approval_request_id INTEGER, kind TEXT NOT NULL, decisions TEXT,
                    confidence REAL, evidence TEXT, source TEXT NOT NULL, model TEXT, at TEXT
                );
            """)
        for name in ("channel", "destination", "payload_hash"):
            if name not in self._columns("approval_request_drafts"):
                self.conn.execute(f"ALTER TABLE approval_request_drafts ADD COLUMN {name} TEXT")
        for table in ("approvals", "approval_request_drafts"):
            sql = self.conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
            if "drafts_old" in sql:
                self.conn.execute(f"ALTER TABLE {table} RENAME TO {table}_old")
                self.conn.execute(sql.replace('"drafts_old"', 'drafts'))
                self.conn.execute(f"INSERT INTO {table} SELECT * FROM {table}_old")
                self.conn.execute(f"DROP TABLE {table}_old")

    def _migration_statements(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.conn.execute(statement)

    @contextmanager
    def transaction(self):
        """Keep a group of local writes atomic across worker threads and processes."""
        with self._lock:
            if self._in_transaction:
                yield
                return
            self.conn.execute("BEGIN IMMEDIATE")
            self._in_transaction = True
            try:
                yield
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
            finally:
                self._in_transaction = False

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, params)
            if not self._in_transaction:
                self.conn.commit()
            return cur

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def _seed_outreach(self) -> None:
        """Past outreach from activity.json counts as history the agent can see."""
        activity = json.loads((DATA_DIR / "activity.json").read_text())["activity"]
        for a in activity:
            self.execute(
                'INSERT OR IGNORE INTO outreach (id, project_id, channel, "to", at, outcome, summary, source) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'seed')",
                (a["id"], a["projectId"], a["channel"], a["to"], a["at"], a.get("outcome"), a.get("summary")),
            )


_ledger: Ledger | None = None
_ledger_lock = threading.Lock()


def ledger() -> Ledger:
    global _ledger
    with _ledger_lock:
        if _ledger is None:
            _ledger = Ledger()
    return _ledger
