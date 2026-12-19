"""SQLite database management, WAL concurrency, and schema migrations."""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    repo_path TEXT NOT NULL,
    repo_path_norm TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    next_plan_seq INTEGER NOT NULL DEFAULT 1,
    next_subplan_seq INTEGER NOT NULL DEFAULT 1,
    next_ticket_seq INTEGER NOT NULL DEFAULT 1,
    next_milestone_seq INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_plans (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    overview_md TEXT NOT NULL DEFAULT '',
    goals_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS milestones (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    plan_id TEXT REFERENCES plans(id) ON DELETE SET NULL,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    description_md TEXT NOT NULL DEFAULT '',
    target_date TEXT,
    sort_order INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_id, key)
);

CREATE INDEX IF NOT EXISTS idx_milestones_project ON milestones(project_id, sort_order, created_at);

CREATE TABLE IF NOT EXISTS capability_tiers (
    id TEXT PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    rank INTEGER NOT NULL UNIQUE,
    color TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    sizing_guidance TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_mappings (
    id TEXT PRIMARY KEY,
    model_pattern TEXT NOT NULL,
    display_name TEXT NOT NULL,
    effort_level TEXT NOT NULL,
    tier_id TEXT NOT NULL REFERENCES capability_tiers(id) ON DELETE RESTRICT,
    category TEXT NOT NULL DEFAULT 'custom',
    notes TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 100,
    updated_at TEXT NOT NULL,
    UNIQUE(model_pattern, effort_level)
);

CREATE TABLE IF NOT EXISTS unmapped_sightings (
    id TEXT PRIMARY KEY,
    reported_model TEXT NOT NULL,
    reported_effort TEXT NOT NULL,
    harness TEXT,
    hit_count INTEGER NOT NULL DEFAULT 1,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    resolved INTEGER NOT NULL DEFAULT 0,
    UNIQUE(reported_model, reported_effort)
);

CREATE TABLE IF NOT EXISTS playbooks (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    stage_key TEXT NOT NULL,
    title TEXT NOT NULL,
    content_md TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_playbooks_scope_stage
    ON playbooks (COALESCE(project_id, '__global__'), stage_key);

CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    raw_request TEXT NOT NULL DEFAULT '',
    spec_md TEXT NOT NULL DEFAULT '',
    goals_json TEXT NOT NULL DEFAULT '[]',
    non_goals_json TEXT NOT NULL DEFAULT '[]',
    acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL,
    gate_overrides_json TEXT NOT NULL DEFAULT '{}',
    active_lease_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_id, key)
);

CREATE INDEX IF NOT EXISTS idx_plans_project_status ON plans(project_id, status);

CREATE TABLE IF NOT EXISTS subplans (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    plan_id TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    scope_md TEXT NOT NULL DEFAULT '',
    interfaces_md TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    active_lease_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_id, key)
);

CREATE INDEX IF NOT EXISTS idx_subplans_plan ON subplans(plan_id, sort_order);

CREATE TABLE IF NOT EXISTS subplan_dependencies (
    subplan_id TEXT NOT NULL REFERENCES subplans(id) ON DELETE CASCADE,
    depends_on_subplan_id TEXT NOT NULL REFERENCES subplans(id) ON DELETE CASCADE,
    PRIMARY KEY (subplan_id, depends_on_subplan_id),
    CHECK (subplan_id != depends_on_subplan_id)
);

CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    plan_id TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    subplan_id TEXT REFERENCES subplans(id) ON DELETE SET NULL,
    milestone_id TEXT REFERENCES milestones(id) ON DELETE SET NULL,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    description_md TEXT NOT NULL DEFAULT '',
    acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
    file_hints_json TEXT NOT NULL DEFAULT '[]',
    kind TEXT NOT NULL DEFAULT 'feature',
    tier_id TEXT NOT NULL REFERENCES capability_tiers(id) ON DELETE RESTRICT,
    initial_tier_id TEXT NOT NULL REFERENCES capability_tiers(id) ON DELETE RESTRICT,
    status TEXT NOT NULL,
    rework_count INTEGER NOT NULL DEFAULT 0,
    tier_rework_count INTEGER NOT NULL DEFAULT 0,
    last_dev_session_id TEXT,
    active_lease_id TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_id, key)
);

CREATE INDEX IF NOT EXISTS idx_tickets_project_status ON tickets(project_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_plan ON tickets(plan_id);
CREATE INDEX IF NOT EXISTS idx_tickets_subplan ON tickets(subplan_id);
CREATE INDEX IF NOT EXISTS idx_tickets_tier ON tickets(tier_id);

CREATE TABLE IF NOT EXISTS ticket_dependencies (
    ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    blocked_by_ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    PRIMARY KEY (ticket_id, blocked_by_ticket_id),
    CHECK (ticket_id != blocked_by_ticket_id)
);

CREATE TABLE IF NOT EXISTS ticket_acceptance_criteria (
    id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL,
    checked INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT,
    checked_by_type TEXT,
    checked_by_label TEXT,
    evidence_note TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_ticket_ac_ticket
    ON ticket_acceptance_criteria(ticket_id, sort_order);

CREATE TABLE IF NOT EXISTS leases (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    agent_session_id TEXT NOT NULL,
    harness TEXT,
    reported_model TEXT,
    reported_effort TEXT,
    resolved_tier_id TEXT REFERENCES capability_tiers(id),
    identity_source TEXT NOT NULL DEFAULT 'unknown',
    branch_or_worktree TEXT,
    worker_label TEXT NOT NULL DEFAULT '',
    manual_lock INTEGER NOT NULL DEFAULT 0,
    claimed_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    released_at TEXT,
    release_reason TEXT
);

CREATE INDEX IF NOT EXISTS idx_leases_active ON leases(released_at, expires_at);
CREATE INDEX IF NOT EXISTS idx_leases_entity ON leases(entity_type, entity_id);

CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor_type TEXT NOT NULL,
    actor_label TEXT NOT NULL,
    model_snapshot_json TEXT NOT NULL DEFAULT '{}',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_project_seq ON events(project_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_entity ON events(entity_type, entity_id, seq);

CREATE TABLE IF NOT EXISTS comments (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    author_type TEXT NOT NULL,
    author_label TEXT NOT NULL,
    body_md TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_comments_entity ON comments(entity_type, entity_id, created_at);
"""


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


# Blocker metadata lives on the ticket row while its status is 'blocked'.
BLOCKER_COLUMNS: tuple[tuple[str, str], ...] = (
    ("blocked_category", "TEXT"),
    ("blocked_reason", "TEXT"),
    ("blocked_at", "TEXT"),
    ("blocked_by", "TEXT"),
    ("blocked_resume_status", "TEXT"),
    ("blocked_recheck_at", "TEXT"),
    ("blocked_last_checked_at", "TEXT"),
    ("blocked_last_checked_by", "TEXT"),
    ("blocked_last_check_note", "TEXT"),
    ("blocked_check_count", "INTEGER NOT NULL DEFAULT 0"),
)


def default_db_path() -> Path:
    env_path = os.environ.get("THE_TICKET_DB")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return Path.home() / ".the-ticket" / "the-ticket.db"


def normalize_repo_path(repo_path: str) -> str:
    """Normalize local filesystem paths or remote repository URLs consistently."""
    raw = repo_path.strip()
    if "://" in raw or raw.startswith("git@"):
        return raw.rstrip("/").lower()
    expanded = os.path.expanduser(raw)
    # Use abspath (not strict resolve) so non-existent paths in tests still normalize cleanly
    abs_path = os.path.abspath(expanded)
    return os.path.normcase(os.path.normpath(abs_path))


class Database:
    """SQLite database handle configured for multi-process WAL safety."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.path),
            timeout=10.0,
            isolation_level=None,  # Explicit BEGIN IMMEDIATE transactions
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_schema(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(SCHEMA_SQL)
            self._migrate_roadmap(conn)
            self._migrate_leases(conn)
            self._migrate_model_mappings(conn)
            self._migrate_acceptance_criteria(conn)
            self._migrate_blocked_status(conn)
        finally:
            conn.close()

    def _migrate_roadmap(self, conn: sqlite3.Connection) -> None:
        """Existing tickets stay unassigned. Serialize concurrent first opens of an older hub."""
        conn.execute("BEGIN IMMEDIATE")
        try:
            if not any(r["name"] == "next_milestone_seq" for r in conn.execute("PRAGMA table_info(projects)")):
                conn.execute("ALTER TABLE projects ADD COLUMN next_milestone_seq INTEGER NOT NULL DEFAULT 1")
            if not any(r["name"] == "milestone_id" for r in conn.execute("PRAGMA table_info(tickets)")):
                conn.execute("ALTER TABLE tickets ADD COLUMN milestone_id TEXT REFERENCES milestones(id) ON DELETE SET NULL")
            if not any(r["name"] == "plan_id" for r in conn.execute("PRAGMA table_info(milestones)")):
                conn.execute("ALTER TABLE milestones ADD COLUMN plan_id TEXT REFERENCES plans(id) ON DELETE SET NULL")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_milestones_plan ON milestones(plan_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_milestone ON tickets(milestone_id)")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _migrate_leases(self, conn: sqlite3.Connection) -> None:
        """Add worker_label and manual_lock columns to leases for existing DBs."""
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(leases)").fetchall()}
        if "worker_label" not in cols:
            conn.execute("ALTER TABLE leases ADD COLUMN worker_label TEXT NOT NULL DEFAULT ''")
        if "manual_lock" not in cols:
            conn.execute("ALTER TABLE leases ADD COLUMN manual_lock INTEGER NOT NULL DEFAULT 0")

    def _migrate_model_mappings(self, conn: sqlite3.Connection) -> None:
        """Add category column to model_mappings for existing DBs."""
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(model_mappings)").fetchall()}
        if "category" not in cols:
            conn.execute("ALTER TABLE model_mappings ADD COLUMN category TEXT NOT NULL DEFAULT 'custom'")

    def _migrate_acceptance_criteria(self, conn: sqlite3.Connection) -> None:
        """Backfill structured acceptance criteria rows for any legacy tickets."""
        rows = conn.execute(
            """
            SELECT t.id, t.acceptance_criteria_json, t.status, t.updated_at
            FROM tickets t
            WHERE NOT EXISTS (
                SELECT 1 FROM ticket_acceptance_criteria c WHERE c.ticket_id = t.id
            )
            """
        ).fetchall()
        if not rows:
            return
        conn.execute("BEGIN IMMEDIATE")
        try:
            for row in rows:
                try:
                    raw_items = json.loads(row["acceptance_criteria_json"] or "[]")
                except json.JSONDecodeError:
                    raw_items = []
                if not isinstance(raw_items, list):
                    continue
                is_completed = row["status"] in ("qa_passed", "done")
                order = 0
                for item in raw_items:
                    text = item.strip() if isinstance(item, str) else ""
                    if not text:
                        continue
                    conn.execute(
                        """
                        INSERT INTO ticket_acceptance_criteria
                            (id, ticket_id, sort_order, text, checked, checked_at,
                             checked_by_type, checked_by_label, evidence_note)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"ac_{uuid.uuid4().hex[:10]}",
                            row["id"],
                            order,
                            text,
                            1 if is_completed else 0,
                            row["updated_at"] if is_completed else None,
                            "system" if is_completed else None,
                            "Migrated" if is_completed else None,
                            "",
                        ),
                    )
                    order += 1
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def _migrate_blocked_status(self, conn: sqlite3.Connection) -> None:
        """Add blocker columns and convert legacy blocked_human tickets to blocked with a human_input reason."""
        conn.execute("BEGIN IMMEDIATE")
        try:
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(tickets)").fetchall()}
            for name, ddl in BLOCKER_COLUMNS:
                if name not in cols:
                    conn.execute(f"ALTER TABLE tickets ADD COLUMN {name} {ddl}")
            legacy = conn.execute("SELECT id, rework_count, updated_at FROM tickets WHERE status = 'blocked_human'").fetchall()
            for row in legacy:
                reason_row = conn.execute(
                    """
                    SELECT payload_json, actor_label FROM events
                    WHERE entity_type = 'ticket' AND entity_id = ? AND event_type = 'ticket_blocked_human'
                    ORDER BY seq DESC LIMIT 1
                    """,
                    (row["id"],),
                ).fetchone()
                reason, blocked_by = "Needs a human decision (migrated from blocked_human).", "Migration"
                if reason_row:
                    try:
                        reason = str(json.loads(reason_row["payload_json"] or "{}").get("reason") or reason)
                    except json.JSONDecodeError:
                        pass
                    blocked_by = reason_row["actor_label"] or blocked_by
                conn.execute(
                    """
                    UPDATE tickets
                    SET status = 'blocked', blocked_category = 'human_input', blocked_reason = ?, blocked_at = ?,
                        blocked_by = ?, blocked_resume_status = ?, blocked_recheck_at = ?, blocked_check_count = 0
                    WHERE id = ?
                    """,
                    (
                        reason, row["updated_at"], blocked_by, "rework" if row["rework_count"] > 0 else "ready",
                        utc_now_iso(), row["id"],
                    ),
                )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def checkpoint(self) -> None:
        """Flush any pending WAL frames cleanly into the main database file."""
        conn = self.connect()
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
