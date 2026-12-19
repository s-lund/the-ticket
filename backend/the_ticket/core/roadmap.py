"""Project-wide planning reads, independent of execution plan gates and ticket leases."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from typing import Any

from the_ticket.core.models import NotFoundError, TicketDraftInput, TicketStatus


_MILESTONES_WITH_PLAN = """
    SELECT m.*, p.key AS plan_key, p.title AS plan_title, p.status AS plan_status
    FROM milestones m LEFT JOIN plans p ON p.id = m.plan_id AND p.project_id = m.project_id
    WHERE m.project_id = ?
"""


def get_milestone_row(conn: sqlite3.Connection, project_id: str, ref: str) -> sqlite3.Row:
    row = conn.execute(
        _MILESTONES_WITH_PLAN + " AND (m.id = ? OR m.key = ? COLLATE NOCASE)",
        (project_id, ref, ref),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Milestone '{ref}' not found in project.")
    return row


def milestone_id(conn: sqlite3.Connection, project_id: str, ref: str | None) -> str | None:
    return get_milestone_row(conn, project_id, ref)["id"] if ref is not None else None


def plan_milestone(conn: sqlite3.Connection, plan_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT id, key, title FROM milestones WHERE plan_id = ?", (plan_id,)).fetchone()


def draft_milestone_id(conn: sqlite3.Connection, plan: sqlite3.Row, draft: TicketDraftInput) -> str | None:
    if "milestone_ref" in draft.model_fields_set:
        return milestone_id(conn, plan["project_id"], draft.milestone_ref)
    inherited = plan_milestone(conn, plan["id"])
    return inherited["id"] if inherited else None


def serialize_milestone(
    conn: sqlite3.Connection, row: sqlite3.Row, tickets: list[sqlite3.Row] | None = None,
) -> dict[str, Any]:
    if tickets is None:
        tickets = conn.execute(
            "SELECT key, status FROM tickets WHERE milestone_id = ? ORDER BY created_at, rowid",
            (row["id"],),
        ).fetchall()
    done = sum(t["status"] == TicketStatus.DONE for t in tickets)
    status = "planned"
    if tickets and done == len(tickets):
        status = "done"
    elif any(t["status"] not in (TicketStatus.DRAFT, TicketStatus.READY) for t in tickets):
        status = "in_progress"
    return {
        **dict(row),
        "status": status,
        "ticket_keys": [t["key"] for t in tickets],
        "ticket_total": len(tickets),
        "ticket_done": done,
    }


def serialize_project_plan(conn: sqlite3.Connection, project: sqlite3.Row) -> dict[str, Any]:
    """Read the whole roadmap in a bounded number of queries, including the unassigned backlog."""
    plan = conn.execute("SELECT * FROM project_plans WHERE project_id = ?", (project["id"],)).fetchone()
    tickets = conn.execute(
        "SELECT key, status, milestone_id FROM tickets WHERE project_id = ? ORDER BY created_at, rowid",
        (project["id"],),
    ).fetchall()
    by_milestone = defaultdict(list)
    for ticket in tickets:
        by_milestone[ticket["milestone_id"]].append(ticket)
    milestones = [
        serialize_milestone(conn, row, by_milestone[row["id"]])
        for row in conn.execute(
            _MILESTONES_WITH_PLAN + " ORDER BY m.sort_order, m.created_at, m.rowid",
            (project["id"],),
        )
    ]
    return {
        "project_id": project["id"],
        "title": plan["title"] if plan else f"{project['name']} roadmap",
        "overview_md": plan["overview_md"] if plan else "",
        "goals": json.loads(plan["goals_json"]) if plan else [],
        "created_at": plan["created_at"] if plan else None,
        "updated_at": plan["updated_at"] if plan else None,
        "milestones": milestones,
        "milestone_done": sum(m["status"] == "done" for m in milestones),
        "ticket_total": len(tickets),
        "ticket_done": sum(t["status"] == TicketStatus.DONE for t in tickets),
        "unassigned_ticket_keys": [t["key"] for t in by_milestone[None]],
    }
