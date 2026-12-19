"""Core domain service implementing the workflow state machine, leases, and board queries."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from types import EllipsisType
from typing import Any, Literal

from the_ticket.core.db import BLOCKER_COLUMNS, Database, normalize_repo_path, utc_now_iso
from the_ticket.core.models import (
    BLOCKABLE_STATUSES,
    BLOCKER_CATEGORY_LABELS,
    AgentIdentityInput,
    AlignmentSubmissionInput,
    BlockerCategory,
    BlockerCheckInput,
    BlockTicketInput,
    ConflictError,
    CriterionCheckInput,
    DevSubmissionInput,
    MilestoneCreate,
    MilestoneUpdate,
    NotFoundError,
    PermissionTierError,
    PlanGateOverrides,
    PlanStatus,
    PlanSubmissionInput,
    ProjectConfig,
    ProjectPlanInput,
    QaSubmissionInput,
    ResolvedIdentity,
    SubplanStatus,
    TicketDraftInput,
    TicketKind,
    TicketStatus,
    ValidationError,
)
from the_ticket.core.resolver import normalize_effort, resolve_identity
from the_ticket.core.roadmap import (
    draft_milestone_id,
    get_milestone_row,
    milestone_id,
    plan_milestone,
    serialize_milestone,
    serialize_project_plan,
)
from the_ticket.core.seed import ensure_seed_data, reset_default_model_mappings


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or f"project-{uuid.uuid4().hex[:6]}"


def _jloads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _jdumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


_CLEAR_BLOCKER_SQL = ", ".join(
    f"{name} = {'0' if name == 'blocked_check_count' else 'NULL'}" for name, _ in BLOCKER_COLUMNS
)


def _is_due(timestamp: str | None, now: datetime | None = None) -> bool:
    if not timestamp:
        return True
    try:
        when = datetime.fromisoformat(timestamp)
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when <= (now or datetime.now(UTC))


def _resume_status(ticket: sqlite3.Row) -> str:
    """The queue a ticket returns to once its blocker clears."""
    if ticket["status"] == TicketStatus.IN_DEV:
        return TicketStatus.REWORK if ticket["rework_count"] > 0 else TicketStatus.READY
    if ticket["status"] == TicketStatus.IN_QA:
        return TicketStatus.READY_FOR_QA
    return ticket["status"]


def _detect_cycle(edges: dict[str, list[str]]) -> list[str] | None:
    """Return a cycle path if a directed graph has a cycle, else None."""
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []

    def dfs(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in edges.get(node, []):
            st = state.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                return stack[idx:] + [nxt]
            if st == 0:
                found = dfs(nxt)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for node in list(edges.keys()):
        if state.get(node, 0) == 0:
            found = dfs(node)
            if found:
                return found
    return None


class TicketHubService:
    """Single source of truth for all ticket hub operations across CLI, MCP, and Web UI."""

    def __init__(self, db: Database | None = None):
        self.db = db or Database()
        with self.db.transaction() as conn:
            ensure_seed_data(conn)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _record_event(
        self,
        conn: sqlite3.Connection,
        *,
        project_id: str | None,
        entity_type: str,
        entity_id: str,
        event_type: str,
        actor_type: str,
        actor_label: str,
        model_snapshot: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> str:
        event_id = f"evt_{uuid.uuid4().hex[:12]}"
        conn.execute(
            """
            INSERT INTO events
                (id, project_id, entity_type, entity_id, event_type, actor_type, actor_label,
                 model_snapshot_json, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                project_id,
                entity_type,
                entity_id,
                event_type,
                actor_type,
                actor_label,
                _jdumps(model_snapshot or {}),
                _jdumps(payload or {}),
                utc_now_iso(),
            ),
        )
        return event_id

    def _model_snapshot(self, resolved: ResolvedIdentity) -> dict[str, Any]:
        return {
            "session_id": resolved.session_id,
            "harness": resolved.harness,
            "reported_model": resolved.reported_model,
            "reported_effort": resolved.reported_effort,
            "normalized_effort": resolved.normalized_effort,
            "tier_code": resolved.tier_code,
            "tier_name": resolved.tier_name,
            "identity_source": resolved.identity_source,
            "branch_or_worktree": resolved.branch_or_worktree,
        }

    def _actor_label(self, resolved: ResolvedIdentity) -> str:
        if resolved.reported_model and resolved.normalized_effort:
            return f"{resolved.reported_model} ({resolved.normalized_effort}) [{resolved.tier_code}]"
        if resolved.reported_model:
            return f"{resolved.reported_model} [{resolved.tier_code}]"
        return f"Agent [{resolved.tier_code or 'unmapped'}]"

    def _expire_stale_leases(self, conn: sqlite3.Connection) -> int:
        now = utc_now_iso()
        expired_rows = conn.execute(
            """
            SELECT * FROM leases
            WHERE released_at IS NULL AND manual_lock = 0 AND expires_at < ?
            """,
            (now,),
        ).fetchall()
        for lease in expired_rows:
            conn.execute(
                "UPDATE leases SET released_at = ?, release_reason = 'expired' WHERE id = ?",
                (now, lease["id"]),
            )
            etype = lease["entity_type"]
            eid = lease["entity_id"]
            if etype == "plan":
                plan = conn.execute("SELECT status FROM plans WHERE id = ?", (eid,)).fetchone()
                if plan:
                    new_status = plan["status"]
                    if plan["status"] == PlanStatus.PLANNING:
                        new_status = PlanStatus.NEEDS_PLAN
                    elif plan["status"] == PlanStatus.IN_ALIGNMENT:
                        new_status = PlanStatus.READY_FOR_ALIGNMENT
                    conn.execute(
                        "UPDATE plans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                        (new_status, now, eid),
                    )
            elif etype == "subplan":
                sp = conn.execute("SELECT status FROM subplans WHERE id = ?", (eid,)).fetchone()
                if sp:
                    new_status = (
                        SubplanStatus.READY_FOR_ALIGNMENT
                        if sp["status"] == SubplanStatus.IN_ALIGNMENT
                        else sp["status"]
                    )
                    conn.execute(
                        "UPDATE subplans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                        (new_status, now, eid),
                    )
            elif etype == "ticket":
                tkt = conn.execute("SELECT status, rework_count FROM tickets WHERE id = ?", (eid,)).fetchone()
                if tkt:
                    new_status = tkt["status"]
                    if tkt["status"] == TicketStatus.IN_DEV:
                        new_status = TicketStatus.REWORK if tkt["rework_count"] > 0 else TicketStatus.READY
                    elif tkt["status"] == TicketStatus.IN_QA:
                        new_status = TicketStatus.READY_FOR_QA
                    conn.execute(
                        "UPDATE tickets SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                        (new_status, now, eid),
                    )
            self._record_event(
                conn,
                project_id=lease["project_id"],
                entity_type=etype,
                entity_id=eid,
                event_type="lease_expired",
                actor_type="system",
                actor_label="Lease Monitor",
                payload={"lease_id": lease["id"], "stage": lease["stage"], "session_id": lease["agent_session_id"]},
            )
        return len(expired_rows)

    def _get_project_row(self, conn: sqlite3.Connection, project_ref: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ? OR slug = ?",
            (project_ref, project_ref),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"Project '{project_ref}' not found.")
        return row

    def _resolve_project_row(
        self, conn: sqlite3.Connection, repo_path: str | None = None, project_ref: str | None = None
    ) -> sqlite3.Row:
        if project_ref:
            return self._get_project_row(conn, project_ref)
        if not repo_path:
            raise ValidationError("Either repo_path or project identifier is required.")
        norm = normalize_repo_path(repo_path)
        exact = conn.execute("SELECT * FROM projects WHERE repo_path_norm = ?", (norm,)).fetchone()
        if exact:
            return exact
        # Longest ancestor match so subdirectories inside a repo resolve automatically
        candidates = conn.execute("SELECT * FROM projects").fetchall()
        best: sqlite3.Row | None = None
        best_len = -1
        for row in candidates:
            pnorm = row["repo_path_norm"].rstrip("\\/")
            if norm == pnorm or norm.startswith(pnorm + "\\") or norm.startswith(pnorm + "/"):
                if len(pnorm) > best_len:
                    best = row
                    best_len = len(pnorm)
        if best is not None:
            return best
        raise NotFoundError(
            f"No project registered for repository path '{repo_path}'.",
            hint="Register this repository first with `ticket project create` or in the Web UI.",
        )

    def _project_config(self, project_row: sqlite3.Row) -> ProjectConfig:
        return ProjectConfig(**_jloads(project_row["config_json"], {}))

    def _effective_plan_gates(self, project_row: sqlite3.Row, plan_row: sqlite3.Row) -> dict[str, bool]:
        cfg = self._project_config(project_row)
        overrides = PlanGateOverrides(**_jloads(plan_row["gate_overrides_json"], {}))
        return {
            "require_plan_approval": (
                overrides.require_plan_approval
                if overrides.require_plan_approval is not None
                else cfg.require_plan_approval
            ),
            "require_final_approval": (
                overrides.require_final_approval
                if overrides.require_final_approval is not None
                else cfg.require_final_approval
            ),
            "align_subplans": (
                overrides.align_subplans if overrides.align_subplans is not None else cfg.align_subplans
            ),
        }

    def _get_tier_row(self, conn: sqlite3.Connection, code_or_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM capability_tiers WHERE id = ? OR UPPER(code) = UPPER(?) OR LOWER(name) = LOWER(?)",
            (code_or_id, code_or_id, code_or_id),
        ).fetchone()
        if row is None:
            raise ValidationError(f"Unknown capability tier '{code_or_id}'.")
        return row

    def _require_resolved_identity(
        self, conn: sqlite3.Connection, identity: AgentIdentityInput
    ) -> ResolvedIdentity:
        resolved = resolve_identity(conn, identity)
        if not resolved.resolved:
            raise PermissionTierError(
                f"Cannot resolve agent capability tier ({resolved.reason}).",
                hint=resolved.hint,
                details=resolved.model_dump(),
            )
        return resolved

    def _require_planning_tier(
        self, conn: sqlite3.Connection, project_row: sqlite3.Row, resolved: ResolvedIdentity
    ) -> None:
        cfg = self._project_config(project_row)
        min_tier = self._get_tier_row(conn, cfg.min_planning_tier_code)
        if (resolved.tier_rank or 0) < min_tier["rank"]:
            raise PermissionTierError(
                f"Planning and Plan Alignment require at least {min_tier['code']} ({min_tier['name']}). "
                f"Your resolved tier is {resolved.tier_code} ({resolved.tier_name}).",
                hint="Switch to a stronger model / higher thinking effort mapped to the planning tier.",
                details={
                    "required_min_tier": min_tier["code"],
                    "agent_tier": resolved.tier_code,
                },
            )

    def _get_plan_row(self, conn: sqlite3.Connection, project_id: str, plan_ref: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM plans WHERE project_id = ? AND (id = ? OR UPPER(key) = UPPER(?))",
            (project_id, plan_ref, plan_ref),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"Plan '{plan_ref}' not found in project.")
        return row

    def _get_subplan_row(self, conn: sqlite3.Connection, project_id: str, subplan_ref: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM subplans WHERE project_id = ? AND (id = ? OR UPPER(key) = UPPER(?))",
            (project_id, subplan_ref, subplan_ref),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"Subplan '{subplan_ref}' not found in project.")
        return row

    def _get_ticket_row(self, conn: sqlite3.Connection, project_id: str, ticket_ref: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM tickets WHERE project_id = ? AND (id = ? OR UPPER(key) = UPPER(?))",
            (project_id, ticket_ref, ticket_ref),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"Ticket '{ticket_ref}' not found in project.")
        return row

    def _get_effective_playbook(self, conn: sqlite3.Connection, stage_key: str, project_id: str | None) -> dict[str, Any]:
        row = None
        if project_id:
            row = conn.execute(
                "SELECT * FROM playbooks WHERE project_id = ? AND stage_key = ?",
                (project_id, stage_key),
            ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM playbooks WHERE project_id IS NULL AND stage_key = ?",
                (stage_key,),
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Playbook '{stage_key}' not found.")
        return {
            "id": row["id"],
            "stage_key": row["stage_key"],
            "title": row["title"],
            "content_md": row["content_md"],
            "version": row["version"],
            "is_project_override": row["project_id"] is not None,
            "updated_at": row["updated_at"],
        }

    def _create_lease(
        self,
        conn: sqlite3.Connection,
        *,
        project_row: sqlite3.Row,
        entity_type: str,
        entity_id: str,
        stage: str,
        resolved: ResolvedIdentity | None = None,
        worker_label: str | None = None,
        manual_lock: bool = False,
        ttl_minutes: int | None = None,
        branch_or_worktree: str | None = None,
        reported_model: str | None = None,
        reported_effort: str | None = None,
        harness: str | None = None,
    ) -> dict[str, Any]:
        cfg = self._project_config(project_row)
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat()
        eff_ttl = ttl_minutes if ttl_minutes and ttl_minutes > 0 else cfg.lease_ttl_minutes
        expires = (now_dt + timedelta(minutes=eff_ttl)).isoformat()
        lease_id = f"lse_{uuid.uuid4().hex[:12]}"
        if resolved is not None:
            session_id = resolved.session_id
            eff_harness = harness or resolved.harness
            eff_model = reported_model or resolved.reported_model
            eff_effort = reported_effort or resolved.normalized_effort or resolved.reported_effort
            eff_tier_id = resolved.tier_id
            eff_source = resolved.identity_source
            eff_branch = branch_or_worktree or resolved.branch_or_worktree
            eff_worker = (worker_label or self._actor_label(resolved)).strip()
        else:
            session_id = f"manual_{uuid.uuid4().hex[:8]}"
            eff_harness = harness or "manual"
            eff_model = (reported_model or "").strip() or None
            eff_effort = normalize_effort(reported_effort) if reported_effort else None
            eff_tier_id = None
            eff_source = "manual"
            eff_branch = (branch_or_worktree or "").strip() or None
            eff_worker = (worker_label or eff_model or "Human").strip()

        conn.execute(
            """
            INSERT INTO leases
                (id, project_id, entity_type, entity_id, stage, agent_session_id, harness,
                 reported_model, reported_effort, resolved_tier_id, identity_source,
                 branch_or_worktree, worker_label, manual_lock, claimed_at, heartbeat_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lease_id,
                project_row["id"],
                entity_type,
                entity_id,
                stage,
                session_id,
                eff_harness,
                eff_model,
                eff_effort,
                eff_tier_id,
                eff_source,
                eff_branch,
                eff_worker,
                1 if manual_lock else 0,
                now,
                now,
                expires,
            ),
        )
        return self._serialize_lease(conn, lease_id)

    def _serialize_lease(self, conn: sqlite3.Connection, lease_id: str | None) -> dict[str, Any] | None:
        if not lease_id:
            return None
        row = conn.execute(
            """
            SELECT l.*, t.code AS tier_code, t.name AS tier_name, t.color AS tier_color
            FROM leases l
            LEFT JOIN capability_tiers t ON t.id = l.resolved_tier_id
            WHERE l.id = ?
            """,
            (lease_id,),
        ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["manual_lock"] = bool(data.get("manual_lock", 0))
        if not data.get("worker_label"):
            if data.get("reported_model") and data.get("reported_effort"):
                data["worker_label"] = f"{data['reported_model']} ({data['reported_effort']})"
            elif data.get("reported_model"):
                data["worker_label"] = data["reported_model"]
            elif data.get("tier_code"):
                data["worker_label"] = f"Agent [{data['tier_code']}]"
            else:
                data["worker_label"] = "Agent"
        return data

    def _insert_ticket_criteria(
        self, conn: sqlite3.Connection, ticket_id: str, criteria_texts: list[str]
    ) -> list[str]:
        cleaned = [c.strip() for c in criteria_texts if c and c.strip()]
        for idx, text in enumerate(cleaned):
            conn.execute(
                """
                INSERT INTO ticket_acceptance_criteria
                    (id, ticket_id, sort_order, text, checked, evidence_note)
                VALUES (?, ?, ?, ?, 0, '')
                """,
                (f"ac_{uuid.uuid4().hex[:10]}", ticket_id, idx, text),
            )
        return cleaned

    def _sync_ticket_criteria_json(self, conn: sqlite3.Connection, ticket_id: str) -> None:
        rows = conn.execute(
            "SELECT text FROM ticket_acceptance_criteria WHERE ticket_id = ? ORDER BY sort_order ASC, id ASC",
            (ticket_id,),
        ).fetchall()
        conn.execute(
            "UPDATE tickets SET acceptance_criteria_json = ? WHERE id = ?",
            (_jdumps([r["text"] for r in rows]), ticket_id),
        )

    def _get_ticket_criteria(self, conn: sqlite3.Connection, ticket_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT id, sort_order, text, checked, checked_at, checked_by_type, checked_by_label, evidence_note
            FROM ticket_acceptance_criteria
            WHERE ticket_id = ?
            ORDER BY sort_order ASC, id ASC
            """,
            (ticket_id,),
        ).fetchall()
        return [
            {
                "id": r["id"],
                "index": idx + 1,
                "text": r["text"],
                "checked": bool(r["checked"]),
                "checked_at": r["checked_at"],
                "checked_by_type": r["checked_by_type"],
                "checked_by_label": r["checked_by_label"],
                "evidence_note": r["evidence_note"] or "",
            }
            for idx, r in enumerate(rows)
        ]

    def _resolve_criterion_row(
        self, conn: sqlite3.Connection, ticket_id: str, criterion_ref: str | int
    ) -> tuple[sqlite3.Row, int]:
        rows = conn.execute(
            """
            SELECT * FROM ticket_acceptance_criteria
            WHERE ticket_id = ?
            ORDER BY sort_order ASC, id ASC
            """,
            (ticket_id,),
        ).fetchall()
        if isinstance(criterion_ref, int) and not isinstance(criterion_ref, bool):
            if 1 <= criterion_ref <= len(rows):
                return rows[criterion_ref - 1], criterion_ref
            raise NotFoundError(
                f"Acceptance criterion #{criterion_ref} not found (ticket has {len(rows)} criteria)."
            )
        ref = str(criterion_ref).strip()
        for idx, row in enumerate(rows):
            if row["id"] == ref:
                return row, idx + 1
        if ref.isdigit():
            pos = int(ref)
            if 1 <= pos <= len(rows):
                return rows[pos - 1], pos
        ref_lower = ref.lower()
        for idx, row in enumerate(rows):
            if row["text"].strip().lower() == ref_lower:
                return row, idx + 1
        raise NotFoundError(
            f"Acceptance criterion '{criterion_ref}' not found on ticket.",
            hint="Reference a criterion by its id (ac_...), 1-based index, or exact text.",
        )

    def _apply_criterion_check(
        self,
        conn: sqlite3.Connection,
        *,
        project_id: str,
        ticket_row: sqlite3.Row,
        criterion_ref: str | int,
        checked: bool,
        evidence_note: str | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
        model_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        row, index = self._resolve_criterion_row(conn, ticket_row["id"], criterion_ref)
        now = utc_now_iso()
        new_checked = 1 if checked else 0
        new_note = evidence_note.strip() if evidence_note is not None else (row["evidence_note"] or "")
        checked_at = now if checked else None
        checked_by_type = actor_type if checked else None
        checked_by_label = actor_label if checked else None
        changed = (bool(row["checked"]) != checked) or (new_note != (row["evidence_note"] or ""))
        conn.execute(
            """
            UPDATE ticket_acceptance_criteria
            SET checked = ?, checked_at = ?, checked_by_type = ?, checked_by_label = ?, evidence_note = ?
            WHERE id = ?
            """,
            (new_checked, checked_at, checked_by_type, checked_by_label, new_note, row["id"]),
        )
        conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, ticket_row["id"]))
        if changed:
            self._record_event(
                conn,
                project_id=project_id,
                entity_type="ticket",
                entity_id=ticket_row["id"],
                event_type="acceptance_criterion_checked" if checked else "acceptance_criterion_unchecked",
                actor_type=actor_type,
                actor_label=actor_label,
                model_snapshot=model_snapshot,
                payload={
                    "criterion_id": row["id"],
                    "index": index,
                    "text": row["text"],
                    "checked": checked,
                    "evidence_note": new_note,
                },
            )
        refreshed = conn.execute(
            "SELECT * FROM ticket_acceptance_criteria WHERE id = ?", (row["id"],)
        ).fetchone()
        return {
            "id": refreshed["id"],
            "index": index,
            "text": refreshed["text"],
            "checked": bool(refreshed["checked"]),
            "checked_at": refreshed["checked_at"],
            "checked_by_type": refreshed["checked_by_type"],
            "checked_by_label": refreshed["checked_by_label"],
            "evidence_note": refreshed["evidence_note"] or "",
        }

    def _require_all_criteria_checked(
        self, conn: sqlite3.Connection, ticket_row: sqlite3.Row, action: str
    ) -> None:
        criteria = self._get_ticket_criteria(conn, ticket_row["id"])
        if not criteria:
            raise ValidationError(
                f"Ticket {ticket_row['key']} has no acceptance criteria defined and cannot {action}.",
                hint="Add at least one acceptance criterion and verify it before finishing the ticket.",
            )
        unchecked = [c for c in criteria if not c["checked"]]
        if unchecked:
            preview = "; ".join(f"[{c['index']}] {c['text']}" for c in unchecked)
            raise ValidationError(
                f"Cannot {action} for {ticket_row['key']}: {len(unchecked)} of {len(criteria)} "
                f"acceptance criteria are not checked off yet: {preview}.",
                hint="Make sure every acceptance criterion is fulfilled and check-marked before finishing the ticket.",
                details={
                    "ticket_key": ticket_row["key"],
                    "checked_count": len(criteria) - len(unchecked),
                    "total_count": len(criteria),
                    "unchecked_criteria": [
                        {"id": c["id"], "index": c["index"], "text": c["text"]} for c in unchecked
                    ],
                },
            )

    def _ticket_preconditions(
        self, conn: sqlite3.Connection, ticket_row: sqlite3.Row
    ) -> list[dict[str, Any]]:
        dep_tickets = conn.execute(
            """
            SELECT t.id, t.key, t.title, t.status, p.key AS plan_key
            FROM ticket_dependencies d
            JOIN tickets t ON t.id = d.blocked_by_ticket_id
            LEFT JOIN plans p ON p.id = t.plan_id
            WHERE d.ticket_id = ?
            ORDER BY t.created_at ASC, t.key ASC
            """,
            (ticket_row["id"],),
        ).fetchall()
        return [
            {
                "id": dt["id"],
                "key": dt["key"],
                "title": dt["title"],
                "status": dt["status"],
                "plan_key": dt["plan_key"],
                "satisfied": dt["status"] in (TicketStatus.QA_PASSED, TicketStatus.DONE),
            }
            for dt in dep_tickets
        ]

    def _validate_project_ticket_graph(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        overrides: dict[str, list[str]],
        extra_key_map: dict[str, str] | None = None,
    ) -> None:
        """Validate self-dependencies and cycles across the project's full ticket precondition graph."""
        for tid, dep_ids in overrides.items():
            if tid in dep_ids:
                raise ValidationError("A ticket cannot be a precondition of itself.")
        graph: dict[str, list[str]] = {}
        existing_rows = conn.execute(
            """
            SELECT d.ticket_id, d.blocked_by_ticket_id
            FROM ticket_dependencies d
            JOIN tickets t ON t.id = d.ticket_id
            WHERE t.project_id = ?
            """,
            (project_id,),
        ).fetchall()
        for row in existing_rows:
            graph.setdefault(row["ticket_id"], []).append(row["blocked_by_ticket_id"])
        for tid, dep_ids in overrides.items():
            graph[tid] = list(dep_ids)
        cycle = _detect_cycle(graph)
        if cycle:
            key_map = {
                r["id"]: r["key"]
                for r in conn.execute("SELECT id, key FROM tickets WHERE project_id = ?", (project_id,)).fetchall()
            }
            if extra_key_map:
                key_map.update(extra_key_map)
            readable = " -> ".join(key_map.get(node, node) for node in cycle)
            raise ValidationError(f"Circular ticket dependency (precondition) detected: {readable}")

    def _ticket_blockers(self, conn: sqlite3.Connection, ticket_row: sqlite3.Row) -> list[dict[str, str]]:
        blockers: list[dict[str, str]] = []
        for pre in self._ticket_preconditions(conn, ticket_row):
            if not pre["satisfied"]:
                blockers.append(
                    {
                        "type": "ticket",
                        "id": pre["id"],
                        "key": pre["key"],
                        "title": pre["title"],
                        "status": pre["status"],
                    }
                )
        if ticket_row["subplan_id"]:
            dep_subplans = conn.execute(
                """
                SELECT s.id, s.key, s.title, s.status
                FROM subplan_dependencies d
                JOIN subplans s ON s.id = d.depends_on_subplan_id
                WHERE d.subplan_id = ?
                """,
                (ticket_row["subplan_id"],),
            ).fetchall()
            for ds in dep_subplans:
                if ds["status"] != SubplanStatus.DONE:
                    blockers.append(
                        {
                            "type": "subplan",
                            "id": ds["id"],
                            "key": ds["key"],
                            "title": ds["title"],
                            "status": ds["status"],
                        }
                    )
        return blockers

    # ------------------------------------------------------------------
    # Blocked status helpers
    # ------------------------------------------------------------------
    def _serialize_blocker(self, row: sqlite3.Row, now: datetime | None = None) -> dict[str, Any] | None:
        """Why a ticket is in 'blocked' and when someone should check again."""
        if row["status"] != TicketStatus.BLOCKED:
            return None
        category = row["blocked_category"] or BlockerCategory.OTHER
        recheck_at = row["blocked_recheck_at"]
        return {
            "category": category,
            "category_label": BLOCKER_CATEGORY_LABELS.get(category, category),
            "reason": row["blocked_reason"] or "",
            "blocked_at": row["blocked_at"],
            "blocked_by": row["blocked_by"],
            "resume_status": row["blocked_resume_status"] or TicketStatus.READY,
            "recheck_at": recheck_at,
            "recheck_due": _is_due(recheck_at, now),
            "last_checked_at": row["blocked_last_checked_at"],
            "last_checked_by": row["blocked_last_checked_by"],
            "last_check_note": row["blocked_last_check_note"],
            "check_count": row["blocked_check_count"] or 0,
        }

    def _blocked_summary(self, conn: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> dict[str, Any]:
        tier = conn.execute("SELECT code FROM capability_tiers WHERE id = ?", (row["tier_id"],)).fetchone()
        return {
            "key": row["key"],
            "title": row["title"],
            "tier_code": tier["code"] if tier else None,
            "blocker": self._serialize_blocker(row, now),
        }

    def _list_blocked(self, conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
        """Blocked tickets, due checks first, then by next check time."""
        now = datetime.now(UTC)
        rows = conn.execute(
            "SELECT * FROM tickets WHERE project_id = ? AND status = ? ORDER BY blocked_recheck_at ASC, sort_order ASC",
            (project_id, TicketStatus.BLOCKED),
        ).fetchall()
        items = [self._blocked_summary(conn, r, now) for r in rows]
        items.sort(key=lambda i: not i["blocker"]["recheck_due"])
        return items

    def _recheck_at(self, project_row: sqlite3.Row, minutes: int | None) -> str:
        interval = minutes or self._project_config(project_row).blocked_recheck_minutes
        return (datetime.now(UTC) + timedelta(minutes=interval)).isoformat()

    def _require_lease_owner(self, conn: sqlite3.Connection, ticket: sqlite3.Row, resolved: ResolvedIdentity) -> None:
        if not ticket["active_lease_id"]:
            return
        lease = conn.execute("SELECT * FROM leases WHERE id = ?", (ticket["active_lease_id"],)).fetchone()
        if lease and lease["released_at"] is None and lease["agent_session_id"] != resolved.session_id:
            holder = lease["worker_label"] or lease["agent_session_id"]
            raise ConflictError(
                f"Ticket {ticket['key']} is leased by {holder} (session '{lease['agent_session_id']}'), "
                f"not '{resolved.session_id}'.",
                hint="Only the lease holder can block a ticket it is working on. Comment instead.",
            )

    def _apply_block(
        self,
        conn: sqlite3.Connection,
        *,
        project_row: sqlite3.Row,
        ticket: sqlite3.Row,
        category: str,
        reason: str,
        recheck_after_minutes: int | None,
        actor_type: str,
        actor_label: str,
        model_snapshot: dict[str, Any] | None = None,
    ) -> str:
        """Move a ticket to 'blocked' (or update an existing blocker). Returns the event type recorded."""
        clean_reason = reason.strip()
        if not clean_reason:
            raise ValidationError("A blocked ticket needs a reason explaining what prevents progress.")
        try:
            category = BlockerCategory(category).value
        except ValueError as exc:
            allowed = ", ".join(c.value for c in BlockerCategory)
            raise ValidationError(f"Unknown blocker category '{category}'. Use one of: {allowed}.") from exc
        already_blocked = ticket["status"] == TicketStatus.BLOCKED
        if not already_blocked and ticket["status"] not in BLOCKABLE_STATUSES:
            raise ConflictError(
                f"Ticket {ticket['key']} cannot be blocked from status '{ticket['status']}'.",
                hint="Only unfinished tickets can be blocked.",
            )
        now = utc_now_iso()
        recheck_at = self._recheck_at(project_row, recheck_after_minutes)
        if already_blocked:
            conn.execute(
                """
                UPDATE tickets SET blocked_category = ?, blocked_reason = ?, blocked_recheck_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (category, clean_reason, recheck_at, now, ticket["id"]),
            )
            event_type = "ticket_blocker_updated"
            payload = {
                "category": category, "reason": clean_reason, "recheck_at": recheck_at,
                "previous_category": ticket["blocked_category"], "previous_reason": ticket["blocked_reason"],
            }
        else:
            if ticket["active_lease_id"]:
                conn.execute(
                    "UPDATE leases SET released_at = ?, release_reason = 'blocked' WHERE id = ? AND released_at IS NULL",
                    (now, ticket["active_lease_id"]),
                )
            resume = _resume_status(ticket)
            conn.execute(
                f"""
                UPDATE tickets
                SET status = ?, active_lease_id = NULL, updated_at = ?, {_CLEAR_BLOCKER_SQL},
                    blocked_category = ?, blocked_reason = ?, blocked_at = ?, blocked_by = ?,
                    blocked_resume_status = ?, blocked_recheck_at = ?
                WHERE id = ?
                """,
                (TicketStatus.BLOCKED, now, category, clean_reason, now, actor_label, resume, recheck_at, ticket["id"]),
            )
            event_type = "ticket_blocked"
            payload = {
                "category": category, "reason": clean_reason, "previous_status": ticket["status"],
                "resume_status": resume, "recheck_at": recheck_at, "released_lease_id": ticket["active_lease_id"],
            }
        self._record_event(
            conn,
            project_id=project_row["id"],
            entity_type="ticket",
            entity_id=ticket["id"],
            event_type=event_type,
            actor_type=actor_type,
            actor_label=actor_label,
            model_snapshot=model_snapshot,
            payload=payload,
        )
        return event_type

    def _clear_block(
        self,
        conn: sqlite3.Connection,
        *,
        project_row: sqlite3.Row,
        ticket: sqlite3.Row,
        note: str,
        actor_type: str,
        actor_label: str,
        target_status: str | None = None,
        model_snapshot: dict[str, Any] | None = None,
    ) -> str:
        """Leave 'blocked' and return the ticket to its previous queue (or target_status)."""
        new_status = target_status or ticket["blocked_resume_status"] or TicketStatus.READY
        conn.execute(
            f"UPDATE tickets SET status = ?, updated_at = ?, {_CLEAR_BLOCKER_SQL} WHERE id = ?",
            (new_status, utc_now_iso(), ticket["id"]),
        )
        self._record_event(
            conn,
            project_id=project_row["id"],
            entity_type="ticket",
            entity_id=ticket["id"],
            event_type="ticket_unblocked",
            actor_type=actor_type,
            actor_label=actor_label,
            model_snapshot=model_snapshot,
            payload={
                "note": note.strip(),
                "returned_to": new_status,
                "category": ticket["blocked_category"],
                "reason": ticket["blocked_reason"],
                "blocked_at": ticket["blocked_at"],
                "check_count": ticket["blocked_check_count"] or 0,
            },
        )
        return new_status

    def _recompute_plan_progress(self, conn: sqlite3.Connection, project_row: sqlite3.Row, plan_id: str) -> None:
        plan = conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
        if not plan or plan["status"] != PlanStatus.ACTIVE:
            return
        gates = self._effective_plan_gates(project_row, plan)
        now = utc_now_iso()

        subplans = conn.execute(
            "SELECT * FROM subplans WHERE plan_id = ? ORDER BY sort_order ASC", (plan_id,)
        ).fetchall()
        all_tickets = conn.execute("SELECT * FROM tickets WHERE plan_id = ?", (plan_id,)).fetchall()
        if not all_tickets:
            return

        # Check individual subplan readiness
        multi_subplan = len(subplans) > 1
        for sp in subplans:
            if sp["status"] != SubplanStatus.ACTIVE:
                continue
            sp_tickets = [t for t in all_tickets if t["subplan_id"] == sp["id"]]
            if not sp_tickets:
                continue
            if all(t["status"] in (TicketStatus.QA_PASSED, TicketStatus.DONE) for t in sp_tickets):
                if gates["align_subplans"] and multi_subplan:
                    conn.execute(
                        "UPDATE subplans SET status = ?, updated_at = ? WHERE id = ?",
                        (SubplanStatus.READY_FOR_ALIGNMENT, now, sp["id"]),
                    )
                    self._record_event(
                        conn,
                        project_id=project_row["id"],
                        entity_type="subplan",
                        entity_id=sp["id"],
                        event_type="subplan_ready_for_alignment",
                        actor_type="system",
                        actor_label="Workflow Engine",
                        payload={"subplan_key": sp["key"], "ticket_count": len(sp_tickets)},
                    )
                else:
                    conn.execute(
                        "UPDATE subplans SET status = ?, updated_at = ? WHERE id = ?",
                        (SubplanStatus.DONE, now, sp["id"]),
                    )

        # Re-read subplans and check whole-plan readiness for final Plan Alignment
        subplans_refreshed = conn.execute("SELECT * FROM subplans WHERE plan_id = ?", (plan_id,)).fetchall()
        all_subplans_done = all(sp["status"] == SubplanStatus.DONE for sp in subplans_refreshed)
        all_tickets_qa_passed = all(
            t["status"] in (TicketStatus.QA_PASSED, TicketStatus.DONE) for t in all_tickets
        )
        if all_subplans_done and all_tickets_qa_passed:
            conn.execute(
                "UPDATE plans SET status = ?, updated_at = ? WHERE id = ?",
                (PlanStatus.READY_FOR_ALIGNMENT, now, plan_id),
            )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="plan",
                entity_id=plan_id,
                event_type="plan_ready_for_alignment",
                actor_type="system",
                actor_label="Workflow Engine",
                payload={"plan_key": plan["key"], "ticket_count": len(all_tickets)},
            )

    def _serialize_project(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "slug": row["slug"],
            "name": row["name"],
            "repo_path": row["repo_path"],
            "description": row["description"],
            "config": self._project_config(row).model_dump(),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _serialize_ticket(
        self, conn: sqlite3.Connection, row: sqlite3.Row,
        *, milestones: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        tier = conn.execute("SELECT * FROM capability_tiers WHERE id = ?", (row["tier_id"],)).fetchone()
        initial_tier = conn.execute(
            "SELECT code, name FROM capability_tiers WHERE id = ?", (row["initial_tier_id"],)
        ).fetchone()
        plan = conn.execute("SELECT id, key, title, status FROM plans WHERE id = ?", (row["plan_id"],)).fetchone()
        milestone = None
        if row["milestone_id"]:
            milestone = (milestones[row["milestone_id"]] if milestones is not None
                         else get_milestone_row(conn, row["project_id"], row["milestone_id"]))
        subplan = (
            conn.execute("SELECT id, key, title, status FROM subplans WHERE id = ?", (row["subplan_id"],)).fetchone()
            if row["subplan_id"]
            else None
        )
        preconditions = self._ticket_preconditions(conn, row)
        blockers = self._ticket_blockers(conn, row)
        criteria = self._get_ticket_criteria(conn, row["id"])
        criteria_checked = sum(1 for c in criteria if c["checked"])
        comment_count = conn.execute(
            "SELECT COUNT(*) FROM comments WHERE entity_type = 'ticket' AND entity_id = ?",
            (row["id"],),
        ).fetchone()[0]
        active_lease = self._serialize_lease(conn, row["active_lease_id"])
        is_being_worked_on = active_lease is not None or row["status"] in (
            TicketStatus.IN_DEV,
            TicketStatus.IN_QA,
        )
        worked_on_by = (
            active_lease["worker_label"]
            if active_lease
            else ("In progress" if is_being_worked_on else None)
        )
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "plan_id": row["plan_id"],
            "plan_key": plan["key"] if plan else None,
            "plan_title": plan["title"] if plan else None,
            "milestone_id": row["milestone_id"],
            "milestone_key": milestone["key"] if milestone else None,
            "milestone_title": milestone["title"] if milestone else None,
            "subplan_id": row["subplan_id"],
            "subplan_key": subplan["key"] if subplan else None,
            "subplan_title": subplan["title"] if subplan else None,
            "key": row["key"],
            "title": row["title"],
            "description_md": row["description_md"],
            "acceptance_criteria": criteria,
            "acceptance_criteria_total": len(criteria),
            "acceptance_criteria_checked": criteria_checked,
            "all_acceptance_criteria_checked": len(criteria) > 0 and criteria_checked == len(criteria),
            "file_hints": _jloads(row["file_hints_json"], []),
            "kind": row["kind"],
            "tier": {
                "id": tier["id"],
                "code": tier["code"],
                "name": tier["name"],
                "rank": tier["rank"],
                "color": tier["color"],
            },
            "initial_tier_code": initial_tier["code"] if initial_tier else tier["code"],
            "escalated": row["tier_id"] != row["initial_tier_id"],
            "status": row["status"],
            "rework_count": row["rework_count"],
            "tier_rework_count": row["tier_rework_count"],
            "last_dev_session_id": row["last_dev_session_id"],
            "active_lease": active_lease,
            "is_being_worked_on": is_being_worked_on,
            "worked_on_by": worked_on_by,
            "preconditions": preconditions,
            "unmet_preconditions_count": sum(1 for p in preconditions if not p["satisfied"]),
            "blockers": blockers,
            "is_blocked": len(blockers) > 0,
            "blocker": self._serialize_blocker(row),
            "comment_count": comment_count,
            "sort_order": row["sort_order"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _serialize_plan(self, conn: sqlite3.Connection, project_row: sqlite3.Row, row: sqlite3.Row) -> dict[str, Any]:
        milestone = plan_milestone(conn, row["id"])
        subplans = conn.execute(
            "SELECT * FROM subplans WHERE plan_id = ? ORDER BY sort_order ASC", (row["id"],)
        ).fetchall()
        tickets = conn.execute("SELECT * FROM tickets WHERE plan_id = ?", (row["id"],)).fetchall()
        done_count = sum(1 for t in tickets if t["status"] == TicketStatus.DONE)
        qa_passed_count = sum(1 for t in tickets if t["status"] in (TicketStatus.QA_PASSED, TicketStatus.DONE))
        sp_list = []
        for sp in subplans:
            sp_tickets = [t for t in tickets if t["subplan_id"] == sp["id"]]
            deps = [
                r["key"]
                for r in conn.execute(
                    """
                    SELECT s.key FROM subplan_dependencies d
                    JOIN subplans s ON s.id = d.depends_on_subplan_id
                    WHERE d.subplan_id = ?
                    """,
                    (sp["id"],),
                ).fetchall()
            ]
            sp_list.append(
                {
                    "id": sp["id"],
                    "key": sp["key"],
                    "title": sp["title"],
                    "scope_md": sp["scope_md"],
                    "interfaces_md": sp["interfaces_md"],
                    "status": sp["status"],
                    "sort_order": sp["sort_order"],
                    "depends_on": deps,
                    "active_lease": self._serialize_lease(conn, sp["active_lease_id"]),
                    "ticket_total": len(sp_tickets),
                    "ticket_done": sum(
                        1 for t in sp_tickets if t["status"] in (TicketStatus.QA_PASSED, TicketStatus.DONE)
                    ),
                }
            )
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "key": row["key"],
            "title": row["title"],
            "raw_request": row["raw_request"],
            "milestone_id": milestone["id"] if milestone else None,
            "milestone_key": milestone["key"] if milestone else None,
            "milestone_title": milestone["title"] if milestone else None,
            "spec_md": row["spec_md"],
            "goals": _jloads(row["goals_json"], []),
            "non_goals": _jloads(row["non_goals_json"], []),
            "acceptance_criteria": _jloads(row["acceptance_criteria_json"], []),
            "status": row["status"],
            "gate_overrides": _jloads(row["gate_overrides_json"], {}),
            "effective_gates": self._effective_plan_gates(project_row, row),
            "active_lease": self._serialize_lease(conn, row["active_lease_id"]),
            "subplans": sp_list,
            "ticket_total": len(tickets),
            "ticket_qa_passed": qa_passed_count,
            "ticket_done": done_count,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------
    # Projects
    # ------------------------------------------------------------------
    def list_projects(self) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at ASC").fetchall()
            result = []
            for row in rows:
                data = self._serialize_project(row)
                counts = conn.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM plans WHERE project_id = ? AND status != 'archived') AS plan_count,
                        (SELECT COUNT(*) FROM tickets WHERE project_id = ?) AS ticket_count,
                        (SELECT COUNT(*) FROM tickets WHERE project_id = ? AND status = 'done') AS done_count,
                        (SELECT COUNT(*) FROM leases WHERE project_id = ? AND released_at IS NULL) AS active_leases
                    """,
                    (row["id"], row["id"], row["id"], row["id"]),
                ).fetchone()
                data["stats"] = dict(counts)
                result.append(data)
            return result

    def create_project(
        self,
        *,
        name: str,
        repo_path: str,
        slug: str | None = None,
        description: str = "",
        config: ProjectConfig | None = None,
    ) -> dict[str, Any]:
        if not name.strip():
            raise ValidationError("Project name cannot be empty.")
        if not repo_path.strip():
            raise ValidationError("Repository path cannot be empty.")
        norm = normalize_repo_path(repo_path)
        clean_slug = _slugify(slug or name)
        cfg = config or ProjectConfig()
        now = utc_now_iso()
        pid = f"prj_{uuid.uuid4().hex[:10]}"
        with self.db.transaction() as conn:
            self._get_tier_row(conn, cfg.min_planning_tier_code)
            existing_path = conn.execute(
                "SELECT slug FROM projects WHERE repo_path_norm = ?", (norm,)
            ).fetchone()
            if existing_path:
                raise ConflictError(
                    f"Repository path '{repo_path}' is already registered under project '{existing_path['slug']}'."
                )
            existing_slug = conn.execute("SELECT id FROM projects WHERE slug = ?", (clean_slug,)).fetchone()
            if existing_slug:
                clean_slug = f"{clean_slug}-{uuid.uuid4().hex[:4]}"
            conn.execute(
                """
                INSERT INTO projects
                    (id, slug, name, repo_path, repo_path_norm, description, config_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (pid, clean_slug, name.strip(), repo_path.strip(), norm, description.strip(), cfg.model_dump_json(), now, now),
            )
            self._record_event(
                conn,
                project_id=pid,
                entity_type="project",
                entity_id=pid,
                event_type="project_created",
                actor_type="system",
                actor_label="Hub",
                payload={"slug": clean_slug, "name": name.strip()},
            )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
            return self._serialize_project(row)

    def update_project(
        self,
        project_ref: str,
        *,
        name: str | None = None,
        description: str | None = None,
        repo_path: str | None = None,
        config_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            row = self._get_project_row(conn, project_ref)
            new_name = name.strip() if name is not None else row["name"]
            if not new_name:
                raise ValidationError("Project name cannot be empty.")
            new_desc = description.strip() if description is not None else row["description"]
            new_repo = repo_path.strip() if repo_path is not None else row["repo_path"]
            if not new_repo:
                raise ValidationError("Repository path cannot be empty.")
            new_norm = normalize_repo_path(new_repo)
            existing_path = conn.execute(
                "SELECT slug FROM projects WHERE repo_path_norm = ? AND id != ?",
                (new_norm, row["id"]),
            ).fetchone()
            if existing_path:
                raise ConflictError(
                    f"Repository path '{new_repo}' is already registered under project '{existing_path['slug']}'."
                )
            cfg_dict = self._project_config(row).model_dump()
            if config_patch:
                cfg_dict.update({k: v for k, v in config_patch.items() if v is not None})
            cfg = ProjectConfig(**cfg_dict)
            # Validate min_planning_tier_code
            self._get_tier_row(conn, cfg.min_planning_tier_code)
            now = utc_now_iso()
            conn.execute(
                """
                UPDATE projects
                SET name = ?, description = ?, repo_path = ?, repo_path_norm = ?, config_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_name, new_desc, new_repo, new_norm, cfg.model_dump_json(), now, row["id"]),
            )
            self._record_event(
                conn,
                project_id=row["id"],
                entity_type="project",
                entity_id=row["id"],
                event_type="project_updated",
                actor_type="system",
                actor_label="Hub",
                payload={"slug": row["slug"], "name": new_name},
            )
            updated = conn.execute("SELECT * FROM projects WHERE id = ?", (row["id"],)).fetchone()
            return self._serialize_project(updated)

    def delete_project(self, project_ref: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            row = self._get_project_row(conn, project_ref)
            conn.execute("DELETE FROM projects WHERE id = ?", (row["id"],))
            self._record_event(
                conn,
                project_id=None,
                entity_type="project",
                entity_id=row["id"],
                event_type="project_deleted",
                actor_type="system",
                actor_label="Hub",
                payload={"slug": row["slug"], "name": row["name"]},
            )
            return {"deleted": True, "id": row["id"], "slug": row["slug"]}

    # ------------------------------------------------------------------
    # Project plan (roadmap) and milestones
    # ------------------------------------------------------------------
    def get_project_plan(self, project_ref: str) -> dict[str, Any]:
        with self.db.read() as conn:
            conn.execute("BEGIN")
            return serialize_project_plan(conn, self._get_project_row(conn, project_ref))

    def put_project_plan(
        self, project_ref: str, plan: ProjectPlanInput, *, actor_type: str = "human", actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            project = self._get_project_row(conn, project_ref)
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO project_plans (project_id, title, overview_md, goals_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET title = excluded.title, overview_md = excluded.overview_md,
                    goals_json = excluded.goals_json, updated_at = excluded.updated_at
                """,
                (project["id"], plan.title, plan.overview_md.strip(), _jdumps(plan.goals), now, now),
            )
            self._record_event(
                conn, project_id=project["id"], entity_type="project_plan", entity_id=project["id"],
                event_type="project_plan_updated", actor_type=actor_type, actor_label=actor_label,
                payload={"title": plan.title},
            )
            return serialize_project_plan(conn, project)

    def get_milestone(self, project_ref: str, milestone_ref: str) -> dict[str, Any]:
        with self.db.read() as conn:
            conn.execute("BEGIN")
            project = self._get_project_row(conn, project_ref)
            return serialize_milestone(conn, get_milestone_row(conn, project["id"], milestone_ref))

    def _set_milestone_plan(
        self, conn: sqlite3.Connection, milestone: sqlite3.Row, plan_ref: str | None,
        actor_type: str, actor_label: str, *, include_unassigned: bool = True,
    ) -> None:
        pid, mid = milestone["project_id"], milestone["id"]
        plan = self._get_plan_row(conn, pid, plan_ref) if plan_ref is not None else None
        plan_id = plan["id"] if plan else None
        previous = milestone["plan_id"]
        if previous == plan_id:
            return
        if plan:
            linked = plan_milestone(conn, plan_id)
            if linked:
                raise ConflictError(
                    f"Plan {plan['key']} already belongs to {linked['key']}.",
                    hint="Unlink it there first by setting plan_ref to null. Existing ticket assignments are kept.",
                )
        conn.execute("UPDATE milestones SET plan_id = ?, updated_at = ? WHERE id = ?", (plan_id, utc_now_iso(), mid))
        for affected, old, new in ((previous, mid, None), (plan_id, None, mid)):
            if affected:
                self._record_event(
                    conn, project_id=pid, entity_type="plan", entity_id=affected,
                    event_type="plan_milestone_changed", actor_type=actor_type, actor_label=actor_label,
                    payload={"from": old, "to": new, "milestone_key": milestone["key"]},
                )
        if plan_id and include_unassigned:
            tickets = conn.execute(
                "SELECT id, key, milestone_id FROM tickets WHERE plan_id = ? AND milestone_id IS NULL",
                (plan_id,),
            ).fetchall()
            for ticket in tickets:
                self._move_milestone_ticket(conn, pid, ticket, mid, actor_type, actor_label)

    def _move_milestone_ticket(
        self, conn: sqlite3.Connection, project_id: str, ticket: sqlite3.Row, new_id: str | None,
        actor_type: str, actor_label: str,
    ) -> None:
        conn.execute(
            "UPDATE tickets SET milestone_id = ?, updated_at = ? WHERE id = ?", (new_id, utc_now_iso(), ticket["id"])
        )
        self._record_event(
            conn, project_id=project_id, entity_type="ticket", entity_id=ticket["id"],
            event_type="ticket_milestone_changed", actor_type=actor_type, actor_label=actor_label,
            payload={"ticket_key": ticket["key"], "from": ticket["milestone_id"], "to": new_id},
        )

    def _replace_milestone_members(
        self, conn: sqlite3.Connection, milestone: sqlite3.Row, refs: list[str], actor_type: str, actor_label: str,
    ) -> None:
        """Only change the grouping. Keep workflow state and leases intact, including for completed tickets."""
        project_id = milestone["project_id"]
        members = {
            t["id"]: t for t in conn.execute(
                "SELECT id, key, milestone_id FROM tickets WHERE milestone_id = ?", (milestone["id"],)
            )
        }
        requested = {}
        for ref in refs:
            ticket = self._get_ticket_row(conn, project_id, ref)
            if ticket["id"] in requested:
                raise ValidationError(f"Duplicate ticket '{ticket['key']}' in ticket_refs.")
            requested[ticket["id"]] = ticket
        for tid in members.keys() ^ requested.keys():
            ticket = requested.get(tid) or members[tid]
            new_id = milestone["id"] if tid in requested else None
            self._move_milestone_ticket(conn, project_id, ticket, new_id, actor_type, actor_label)

    def _set_milestone_membership(
        self, conn: sqlite3.Connection, row: sqlite3.Row, changes: MilestoneUpdate, actor_type: str, actor_label: str,
    ) -> None:
        if "plan_ref" in changes.model_fields_set:
            self._set_milestone_plan(
                conn, row, changes.plan_ref, actor_type, actor_label, include_unassigned=changes.ticket_refs is None,
            )
        if changes.ticket_refs is not None:
            self._replace_milestone_members(conn, row, changes.ticket_refs, actor_type, actor_label)

    def create_milestone(
        self, project_ref: str, draft: MilestoneCreate, *, actor_type: str = "human", actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            project = self._get_project_row(conn, project_ref)
            pid = project["id"]
            key = f"MS-{project['next_milestone_seq']}"
            mid = f"ms_{uuid.uuid4().hex[:10]}"
            now = utc_now_iso()
            order = draft.sort_order
            if order is None:
                order = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM milestones WHERE project_id = ?", (pid,),
                ).fetchone()[0]
            conn.execute(
                "UPDATE projects SET next_milestone_seq = next_milestone_seq + 1, updated_at = ? WHERE id = ?",
                (now, pid),
            )
            conn.execute(
                """
                INSERT INTO milestones
                    (id, project_id, key, title, description_md, target_date, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, pid, key, draft.title, (draft.description_md or "").strip(),
                 draft.target_date.isoformat() if draft.target_date else None, order, now, now),
            )
            row = get_milestone_row(conn, pid, mid)
            self._set_milestone_membership(conn, row, draft, actor_type, actor_label)
            self._record_event(
                conn, project_id=pid, entity_type="milestone", entity_id=mid, event_type="milestone_created",
                actor_type=actor_type, actor_label=actor_label, payload={"key": key, "title": draft.title},
            )
            return serialize_milestone(conn, get_milestone_row(conn, pid, mid))

    def update_milestone(
        self, project_ref: str, milestone_ref: str, changes: MilestoneUpdate,
        *, actor_type: str = "human", actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            pid = self._get_project_row(conn, project_ref)["id"]
            row = get_milestone_row(conn, pid, milestone_ref)
            fields = changes.model_dump(mode="json", exclude_unset=True)
            self._set_milestone_membership(conn, row, changes, actor_type, actor_label)
            conn.execute(
                """
                UPDATE milestones SET title = ?, description_md = ?, target_date = ?, sort_order = ?, updated_at = ?
                WHERE id = ?
                """,
                (fields.get("title", row["title"]), fields.get("description_md", row["description_md"]).strip(),
                 fields.get("target_date", row["target_date"]), fields.get("sort_order", row["sort_order"]),
                 utc_now_iso(), row["id"]),
            )
            self._record_event(
                conn, project_id=pid, entity_type="milestone", entity_id=row["id"], event_type="milestone_updated",
                actor_type=actor_type, actor_label=actor_label, payload={"key": row["key"], "fields": list(fields)},
            )
            return serialize_milestone(conn, get_milestone_row(conn, pid, row["id"]))

    def delete_milestone(
        self, project_ref: str, milestone_ref: str, *, actor_type: str = "human", actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            pid = self._get_project_row(conn, project_ref)["id"]
            row = get_milestone_row(conn, pid, milestone_ref)
            self._set_milestone_plan(conn, row, None, actor_type, actor_label)
            self._replace_milestone_members(conn, row, [], actor_type, actor_label)
            conn.execute("DELETE FROM milestones WHERE id = ?", (row["id"],))
            self._record_event(
                conn, project_id=pid, entity_type="milestone", entity_id=row["id"], event_type="milestone_deleted",
                actor_type=actor_type, actor_label=actor_label, payload={"key": row["key"]},
            )
            return {"deleted": True, "key": row["key"], "id": row["id"]}

    # ------------------------------------------------------------------
    # Capability Tiers & (Model, Effort) Matrix
    # ------------------------------------------------------------------
    def list_tiers(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM capability_tiers ORDER BY rank ASC").fetchall()
            return [dict(r) for r in rows]

    def update_tier(
        self,
        tier_ref: str,
        *,
        name: str | None = None,
        color: str | None = None,
        description: str | None = None,
        sizing_guidance: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            row = self._get_tier_row(conn, tier_ref)
            now = utc_now_iso()
            conn.execute(
                """
                UPDATE capability_tiers
                SET name = ?, color = ?, description = ?, sizing_guidance = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name.strip() if name is not None else row["name"],
                    color.strip() if color is not None else row["color"],
                    description.strip() if description is not None else row["description"],
                    sizing_guidance.strip() if sizing_guidance is not None else row["sizing_guidance"],
                    now,
                    row["id"],
                ),
            )
            return dict(conn.execute("SELECT * FROM capability_tiers WHERE id = ?", (row["id"],)).fetchone())

    def list_model_mappings(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT m.*, t.code AS tier_code, t.name AS tier_name, t.color AS tier_color, t.rank AS tier_rank
                FROM model_mappings m
                JOIN capability_tiers t ON t.id = m.tier_id
                ORDER BY m.display_name ASC, m.priority DESC, m.effort_level ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_model_mapping(
        self,
        *,
        model_pattern: str,
        display_name: str,
        effort_level: str,
        tier_code: str,
        priority: int = 100,
        notes: str = "",
        category: str | None = None,
    ) -> dict[str, Any]:
        pattern = model_pattern.strip()
        if not pattern:
            raise ValidationError("model_pattern cannot be empty.")
        effort = "*" if effort_level.strip() == "*" else (normalize_effort(effort_level) or "")
        if not effort:
            raise ValidationError("effort_level cannot be empty.")
        valid_categories = {"proprietary", "open_source", "custom"}
        if category is not None and category not in valid_categories:
            raise ValidationError(
                f"Invalid category '{category}'. Expected one of: {', '.join(sorted(valid_categories))}."
            )
        with self.db.transaction() as conn:
            tier = self._get_tier_row(conn, tier_code)
            now = utc_now_iso()
            existing = conn.execute(
                "SELECT id, category FROM model_mappings WHERE model_pattern = ? AND effort_level = ?",
                (pattern, effort),
            ).fetchone()
            if existing:
                mid = existing["id"]
                eff_category = category if category is not None else existing["category"]
                conn.execute(
                    """
                    UPDATE model_mappings
                    SET display_name = ?, tier_id = ?, category = ?, priority = ?, notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (display_name.strip() or pattern, tier["id"], eff_category, priority, notes.strip(), now, mid),
                )
            else:
                mid = f"map_{uuid.uuid4().hex[:12]}"
                eff_category = category if category is not None else "custom"
                conn.execute(
                    """
                    INSERT INTO model_mappings
                        (id, model_pattern, display_name, effort_level, tier_id, category, notes, priority, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mid,
                        pattern,
                        display_name.strip() or pattern,
                        effort,
                        tier["id"],
                        eff_category,
                        notes.strip(),
                        priority,
                        now,
                    ),
                )
            row = conn.execute(
                """
                SELECT m.*, t.code AS tier_code, t.name AS tier_name, t.color AS tier_color, t.rank AS tier_rank
                FROM model_mappings m JOIN capability_tiers t ON t.id = m.tier_id
                WHERE m.id = ?
                """,
                (mid,),
            ).fetchone()
            return dict(row)

    def reset_model_mappings(self, *, replace_all: bool = True) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            reset_default_model_mappings(conn, replace_all=replace_all)
        return self.list_model_mappings()

    def delete_model_mapping(self, mapping_id: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT id FROM model_mappings WHERE id = ?", (mapping_id,)).fetchone()
            if not existing:
                raise NotFoundError(f"Model mapping '{mapping_id}' not found.")
            conn.execute("DELETE FROM model_mappings WHERE id = ?", (mapping_id,))
            return {"deleted": True, "id": mapping_id}

    def list_unmapped_sightings(self, include_resolved: bool = False) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            query = "SELECT * FROM unmapped_sightings"
            if not include_resolved:
                query += " WHERE resolved = 0"
            query += " ORDER BY last_seen_at DESC"
            return [dict(r) for r in conn.execute(query).fetchall()]

    def resolve_unmapped_sighting(
        self,
        sighting_id: str,
        *,
        tier_code: str,
        display_name: str | None = None,
        model_pattern: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM unmapped_sightings WHERE id = ?", (sighting_id,)).fetchone()
            if not row:
                raise NotFoundError(f"Sighting '{sighting_id}' not found.")
            pattern = (model_pattern or row["reported_model"]).strip()
            disp = (display_name or row["reported_model"]).strip()
            tier = self._get_tier_row(conn, tier_code)
            now = utc_now_iso()
            existing = conn.execute(
                "SELECT id FROM model_mappings WHERE model_pattern = ? AND effort_level = ?",
                (pattern, row["reported_effort"]),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE model_mappings SET tier_id = ?, display_name = ?, updated_at = ? WHERE id = ?",
                    (tier["id"], disp, now, existing["id"]),
                )
                mid = existing["id"]
            else:
                mid = f"map_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO model_mappings
                        (id, model_pattern, display_name, effort_level, tier_id, notes, priority, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'Assigned from unmapped sighting', 110, ?)
                    """,
                    (mid, pattern, disp, row["reported_effort"], tier["id"], now),
                )
            conn.execute("UPDATE unmapped_sightings SET resolved = 1 WHERE id = ?", (sighting_id,))
            return {"sighting_id": sighting_id, "mapping_id": mid, "tier_code": tier["code"]}

    # ------------------------------------------------------------------
    # Playbooks
    # ------------------------------------------------------------------
    def list_playbooks(self, project_ref: str | None = None) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            project_id = self._get_project_row(conn, project_ref)["id"] if project_ref else None
            stages = [
                r["stage_key"]
                for r in conn.execute(
                    "SELECT DISTINCT stage_key FROM playbooks ORDER BY stage_key ASC"
                ).fetchall()
            ]
            return [self._get_effective_playbook(conn, st, project_id) for st in stages]

    def get_playbook(self, stage_key: str, project_ref: str | None = None) -> dict[str, Any]:
        with self.db.read() as conn:
            project_id = self._get_project_row(conn, project_ref)["id"] if project_ref else None
            return self._get_effective_playbook(conn, stage_key, project_id)

    def upsert_playbook(
        self,
        *,
        stage_key: str,
        content_md: str,
        title: str | None = None,
        project_ref: str | None = None,
    ) -> dict[str, Any]:
        if not content_md.strip():
            raise ValidationError("Playbook content cannot be empty.")
        with self.db.transaction() as conn:
            project_id = self._get_project_row(conn, project_ref)["id"] if project_ref else None
            now = utc_now_iso()
            if project_id:
                existing = conn.execute(
                    "SELECT * FROM playbooks WHERE project_id = ? AND stage_key = ?",
                    (project_id, stage_key),
                ).fetchone()
            else:
                existing = conn.execute(
                    "SELECT * FROM playbooks WHERE project_id IS NULL AND stage_key = ?",
                    (stage_key,),
                ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE playbooks
                    SET title = ?, content_md = ?, version = version + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (title or existing["title"], content_md.strip(), now, existing["id"]),
                )
            else:
                global_pb = conn.execute(
                    "SELECT title FROM playbooks WHERE project_id IS NULL AND stage_key = ?",
                    (stage_key,),
                ).fetchone()
                final_title = title or (global_pb["title"] if global_pb else stage_key.title())
                conn.execute(
                    """
                    INSERT INTO playbooks (id, project_id, stage_key, title, content_md, version, updated_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (f"pb_{uuid.uuid4().hex[:10]}", project_id, stage_key, final_title, content_md.strip(), now),
                )
            return self._get_effective_playbook(conn, stage_key, project_id)

    def reset_project_playbook(self, project_ref: str, stage_key: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            project = self._get_project_row(conn, project_ref)
            conn.execute(
                "DELETE FROM playbooks WHERE project_id = ? AND stage_key = ?",
                (project["id"], stage_key),
            )
            return self._get_effective_playbook(conn, stage_key, project["id"])

    # ------------------------------------------------------------------
    # Agent Onboarding (`prime`) & Work Discovery
    # ------------------------------------------------------------------
    def _build_eligible_work(
        self,
        conn: sqlite3.Connection,
        project_row: sqlite3.Row,
        resolved: ResolvedIdentity,
        stage_filter: str | None = None,
    ) -> dict[str, Any]:
        cfg = self._project_config(project_row)
        min_plan_tier = self._get_tier_row(conn, cfg.min_planning_tier_code)
        can_plan_or_align = (resolved.tier_rank or 0) >= min_plan_tier["rank"]

        planning_queue: list[dict[str, Any]] = []
        alignment_queue: list[dict[str, Any]] = []
        dev_queue: list[dict[str, Any]] = []
        qa_queue: list[dict[str, Any]] = []
        other_tiers_counts: dict[str, int] = {}

        # Planning plans
        needs_plan_rows = conn.execute(
            "SELECT * FROM plans WHERE project_id = ? AND status = ? ORDER BY created_at ASC",
            (project_row["id"], PlanStatus.NEEDS_PLAN),
        ).fetchall()
        if can_plan_or_align:
            for p in needs_plan_rows:
                planning_queue.append(
                    {
                        "entity_type": "plan",
                        "id": p["id"],
                        "key": p["key"],
                        "title": p["title"],
                        "raw_request": p["raw_request"],
                        "required_min_tier": min_plan_tier["code"],
                    }
                )
        elif needs_plan_rows:
            key = f"{min_plan_tier['code']}+ (Planning)"
            other_tiers_counts[key] = other_tiers_counts.get(key, 0) + len(needs_plan_rows)

        # Alignment items (subplans first, then plans)
        sp_align = conn.execute(
            """
            SELECT s.*, p.key AS plan_key, p.title AS plan_title
            FROM subplans s JOIN plans p ON p.id = s.plan_id
            WHERE s.project_id = ? AND s.status = ?
            ORDER BY s.updated_at ASC
            """,
            (project_row["id"], SubplanStatus.READY_FOR_ALIGNMENT),
        ).fetchall()
        pl_align = conn.execute(
            "SELECT * FROM plans WHERE project_id = ? AND status = ? ORDER BY updated_at ASC",
            (project_row["id"], PlanStatus.READY_FOR_ALIGNMENT),
        ).fetchall()
        if can_plan_or_align:
            for sp in sp_align:
                alignment_queue.append(
                    {
                        "entity_type": "subplan",
                        "id": sp["id"],
                        "key": sp["key"],
                        "title": sp["title"],
                        "plan_key": sp["plan_key"],
                        "plan_title": sp["plan_title"],
                        "required_min_tier": min_plan_tier["code"],
                    }
                )
            for p in pl_align:
                alignment_queue.append(
                    {
                        "entity_type": "plan",
                        "id": p["id"],
                        "key": p["key"],
                        "title": p["title"],
                        "required_min_tier": min_plan_tier["code"],
                    }
                )
        elif sp_align or pl_align:
            key = f"{min_plan_tier['code']}+ (Plan Alignment)"
            other_tiers_counts[key] = other_tiers_counts.get(key, 0) + len(sp_align) + len(pl_align)

        # Tickets: strict tier matching for Dev & QA
        candidate_tickets = conn.execute(
            """
            SELECT * FROM tickets
            WHERE project_id = ? AND status IN (?, ?, ?)
            ORDER BY CASE status WHEN 'rework' THEN 0 WHEN 'ready_for_qa' THEN 1 ELSE 2 END, sort_order ASC, created_at ASC
            """,
            (project_row["id"], TicketStatus.READY, TicketStatus.REWORK, TicketStatus.READY_FOR_QA),
        ).fetchall()
        tiers_by_id = {
            r["id"]: r for r in conn.execute("SELECT * FROM capability_tiers").fetchall()
        }
        for t in candidate_tickets:
            t_tier = tiers_by_id[t["tier_id"]]
            if t["status"] in (TicketStatus.READY, TicketStatus.REWORK):
                blockers = self._ticket_blockers(conn, t)
                if blockers:
                    continue
                if t["tier_id"] == resolved.tier_id:
                    dev_queue.append(self._serialize_ticket(conn, t))
                else:
                    label = f"{t_tier['code']} {t_tier['name']} (Dev)"
                    other_tiers_counts[label] = other_tiers_counts.get(label, 0) + 1
            elif t["status"] == TicketStatus.READY_FOR_QA:
                if t["tier_id"] == resolved.tier_id:
                    self_qa_blocked = cfg.prevent_self_qa and t["last_dev_session_id"] == resolved.session_id
                    item = self._serialize_ticket(conn, t)
                    item["self_qa_blocked"] = self_qa_blocked
                    qa_queue.append(item)
                else:
                    label = f"{t_tier['code']} {t_tier['name']} (QA)"
                    other_tiers_counts[label] = other_tiers_counts.get(label, 0) + 1

        queues = {
            "planning": planning_queue,
            "alignment": alignment_queue,
            "qa": [q for q in qa_queue if not q.get("self_qa_blocked")],
            "qa_self_blocked": [q for q in qa_queue if q.get("self_qa_blocked")],
            "dev": dev_queue,
        }
        if stage_filter and stage_filter in ("planning", "alignment", "qa", "dev", "blocked"):
            queues = {k: (v if k == stage_filter else []) for k, v in queues.items()}

        # Recommend highest-leverage next action (due blocker check > Alignment > QA > Dev > Planning).
        # A blocker check is quick, needs no lease or tier match and may return work to the queues.
        blocked = self._list_blocked(conn, project_row["id"])
        due_checks = [b for b in blocked if b["blocker"]["recheck_due"]]
        next_action: dict[str, Any] | None = None
        if due_checks and stage_filter in (None, "", "blocked"):
            first = due_checks[0]
            next_action = {
                "action": "check_blocker",
                "stage": "blocked",
                "entity_type": "ticket",
                "key": first["key"],
                "title": first["title"],
                "reason": (
                    f"Blocker check due ({first['blocker']['category']}): {first['blocker']['reason']} "
                    "Verify whether it still applies, record the result, then prime again."
                ),
            }
        elif queues["alignment"]:
            first = queues["alignment"][0]
            next_action = {
                "action": "claim_alignment",
                "stage": "alignment",
                "entity_type": first["entity_type"],
                "key": first["key"],
                "title": first["title"],
                "reason": "Unblocks plan/subplan completion and catches spec drift early.",
            }
        elif queues["qa"]:
            first = queues["qa"][0]
            next_action = {
                "action": "claim_ticket",
                "stage": "qa",
                "entity_type": "ticket",
                "key": first["key"],
                "title": first["title"],
                "reason": "Verifying completed dev work clears downstream blockers.",
            }
        elif queues["dev"]:
            first = queues["dev"][0]
            next_action = {
                "action": "claim_ticket",
                "stage": "dev",
                "entity_type": "ticket",
                "key": first["key"],
                "title": first["title"],
                "reason": "Rework ticket ready for immediate fix." if first["status"] == TicketStatus.REWORK else "Next unblocked dev ticket in your tier.",
            }
        elif queues["planning"]:
            first = queues["planning"][0]
            next_action = {
                "action": "claim_planning",
                "stage": "planning",
                "entity_type": "plan",
                "key": first["key"],
                "title": first["title"],
                "reason": "Raw plan awaiting top-tier decomposition into subplans and tickets.",
            }

        in_progress_rows = conn.execute(
            """
            SELECT * FROM tickets
            WHERE project_id = ? AND status IN (?, ?)
            ORDER BY updated_at DESC
            """,
            (project_row["id"], TicketStatus.IN_DEV, TicketStatus.IN_QA),
        ).fetchall()
        in_progress = []
        for ip in in_progress_rows:
            ip_lease = self._serialize_lease(conn, ip["active_lease_id"])
            in_progress.append(
                {
                    "id": ip["id"],
                    "key": ip["key"],
                    "title": ip["title"],
                    "status": ip["status"],
                    "worked_on_by": ip_lease["worker_label"] if ip_lease else "In progress",
                    "session_id": ip_lease["agent_session_id"] if ip_lease else None,
                    "branch_or_worktree": ip_lease["branch_or_worktree"] if ip_lease else None,
                    "manual_lock": ip_lease["manual_lock"] if ip_lease else False,
                    "claimed_at": ip_lease["claimed_at"] if ip_lease else ip["updated_at"],
                }
            )

        return {
            "can_plan_or_align": can_plan_or_align,
            "min_planning_tier": min_plan_tier["code"],
            "queues": queues,
            "in_progress": in_progress,
            "other_tiers_waiting": other_tiers_counts,
            "blocked": blocked,
            "blocker_checks_due": len(due_checks),
            "next_action": next_action,
        }

    def prime(
        self,
        *,
        repo_path: str | None = None,
        project_ref: str | None = None,
        identity: AgentIdentityInput | None = None,
    ) -> dict[str, Any]:
        """Single entry point for external agents: resolves project, capability tier, rules, and eligible work."""
        ident = identity or AgentIdentityInput()
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = resolve_identity(conn, ident)
            tiers = [dict(r) for r in conn.execute("SELECT code, name, rank, color, description FROM capability_tiers ORDER BY rank ASC").fetchall()]

            workflow_overview = (
                "Workflow: Idea/Plan (Top Tier Planning) -> Independent Subplans -> Atomic Dev Tickets "
                "(Strict Tier Match) -> QA Verification (Strict Tier Match, fresh session) -> "
                "Plan Alignment Check (Top Tier) -> Done. Claiming any item returns the exact stage playbook."
            )

            if not resolved.resolved:
                return {
                    "ok": False,
                    "project": self._serialize_project(project_row),
                    "identity": resolved.model_dump(),
                    "capability_tiers": tiers,
                    "workflow_overview": workflow_overview,
                    "instructions": resolved.hint,
                }

            work = self._build_eligible_work(conn, project_row, resolved)
            return {
                "ok": True,
                "project": self._serialize_project(project_row),
                "identity": resolved.model_dump(),
                "capability_tiers": tiers,
                "workflow_overview": workflow_overview,
                **work,
            }

    def list_work(
        self,
        *,
        repo_path: str | None = None,
        project_ref: str | None = None,
        identity: AgentIdentityInput,
        stage: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = self._require_resolved_identity(conn, identity)
            work = self._build_eligible_work(conn, project_row, resolved, stage_filter=stage)
            return {
                "ok": True,
                "project": {"id": project_row["id"], "slug": project_row["slug"], "name": project_row["name"]},
                "identity": resolved.model_dump(),
                **work,
            }

    # ------------------------------------------------------------------
    # Plans & Planning Phase
    # ------------------------------------------------------------------
    def create_plan(
        self,
        *,
        project_ref: str | None = None,
        repo_path: str | None = None,
        title: str,
        raw_request: str = "",
        gate_overrides: PlanGateOverrides | None = None,
        milestone_ref: str | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        if not title.strip():
            raise ValidationError("Plan title cannot be empty.")
        with self.db.transaction() as conn:
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            seq = project_row["next_plan_seq"]
            key = f"PLN-{seq}"
            plan_id = f"pln_{uuid.uuid4().hex[:10]}"
            now = utc_now_iso()
            overrides_dict = (
                {k: v for k, v in gate_overrides.model_dump().items() if v is not None}
                if gate_overrides
                else {}
            )
            conn.execute(
                "UPDATE projects SET next_plan_seq = ?, updated_at = ? WHERE id = ?",
                (seq + 1, now, project_row["id"]),
            )
            conn.execute(
                """
                INSERT INTO plans
                    (id, project_id, key, title, raw_request, status, gate_overrides_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    project_row["id"],
                    key,
                    title.strip(),
                    raw_request.strip(),
                    PlanStatus.NEEDS_PLAN,
                    _jdumps(overrides_dict),
                    now,
                    now,
                ),
            )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="plan",
                entity_id=plan_id,
                event_type="plan_created",
                actor_type=actor_type,
                actor_label=actor_label,
                payload={"key": key, "title": title.strip()},
            )
            if milestone_ref is not None:
                milestone = get_milestone_row(conn, project_row["id"], milestone_ref)
                if milestone["plan_id"]:
                    raise ConflictError(f"Milestone {milestone['key']} already has plan {milestone['plan_key']}.")
                self._set_milestone_plan(conn, milestone, plan_id, actor_type, actor_label)
            row = conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
            return self._serialize_plan(conn, project_row, row)

    def claim_planning(
        self,
        *,
        plan_ref: str,
        identity: AgentIdentityInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = self._require_resolved_identity(conn, identity)
            self._require_planning_tier(conn, project_row, resolved)

            plan = self._get_plan_row(conn, project_row["id"], plan_ref)
            if plan["status"] != PlanStatus.NEEDS_PLAN:
                raise ConflictError(
                    f"Plan {plan['key']} cannot be claimed for planning from status '{plan['status']}'.",
                    hint="Only plans in 'needs_plan' status can be claimed for planning.",
                )
            lease = self._create_lease(
                conn,
                project_row=project_row,
                entity_type="plan",
                entity_id=plan["id"],
                stage="planning",
                resolved=resolved,
            )
            now = utc_now_iso()
            conn.execute(
                "UPDATE plans SET status = ?, active_lease_id = ?, updated_at = ? WHERE id = ?",
                (PlanStatus.PLANNING, lease["id"], now, plan["id"]),
            )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="plan",
                entity_id=plan["id"],
                event_type="planning_claimed",
                actor_type="agent",
                actor_label=self._actor_label(resolved),
                model_snapshot=self._model_snapshot(resolved),
                payload={"lease_id": lease["id"]},
            )
            updated = conn.execute("SELECT * FROM plans WHERE id = ?", (plan["id"],)).fetchone()
            tiers = [dict(r) for r in conn.execute("SELECT code, name, rank, sizing_guidance FROM capability_tiers ORDER BY rank ASC").fetchall()]
            playbook = self._get_effective_playbook(conn, "planning", project_row["id"])
            return {
                "plan": self._serialize_plan(conn, project_row, updated),
                "lease": lease,
                "playbook": playbook,
                "playbooks": {
                    "planning": playbook,
                    "sizing_rubric": self._get_effective_playbook(conn, "sizing_rubric", project_row["id"]),
                },
                "capability_tiers": tiers,
            }

    def submit_plan(
        self,
        *,
        plan_ref: str,
        submission: PlanSubmissionInput,
        identity: AgentIdentityInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        if not submission.spec_md.strip():
            raise ValidationError("spec_md cannot be empty when submitting a plan.")
        if not submission.tickets:
            raise ValidationError(
                "A submitted plan must include at least one dev ticket.",
                hint="Break the plan into atomic tickets with acceptance_criteria and tier_code.",
            )
        for idx, t in enumerate(submission.tickets):
            if not t.title.strip():
                raise ValidationError(f"Ticket #{idx + 1} title cannot be empty.")
            if not t.acceptance_criteria or not any(c.strip() for c in t.acceptance_criteria):
                raise ValidationError(
                    f"Ticket '{t.title}' must include at least one concrete acceptance criterion.",
                    hint="Provide acceptance_criteria=[...] so Dev and QA can verify completion.",
                )

        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = self._require_resolved_identity(conn, identity)
            self._require_planning_tier(conn, project_row, resolved)

            plan = self._get_plan_row(conn, project_row["id"], plan_ref)
            if plan["status"] not in (PlanStatus.PLANNING, PlanStatus.NEEDS_PLAN):
                raise ConflictError(f"Plan {plan['key']} is in status '{plan['status']}', not accepting planning submission.")

            # Verify lease ownership if currently leased
            if plan["active_lease_id"]:
                lease = conn.execute("SELECT * FROM leases WHERE id = ?", (plan["active_lease_id"],)).fetchone()
                if lease and lease["released_at"] is None and lease["agent_session_id"] != resolved.session_id:
                    raise ConflictError(
                        f"Plan {plan['key']} is currently leased by another session ({lease['agent_session_id']})."
                    )

            now = utc_now_iso()
            gates = self._effective_plan_gates(project_row, plan)
            needs_approval = gates["require_plan_approval"]
            target_plan_status = PlanStatus.AWAITING_PLAN_APPROVAL if needs_approval else PlanStatus.ACTIVE
            target_subplan_status = SubplanStatus.DRAFT if needs_approval else SubplanStatus.ACTIVE
            target_ticket_status = TicketStatus.DRAFT if needs_approval else TicketStatus.READY

            # Build subplans (default to 1 implicit subplan if none provided)
            subplan_drafts = submission.subplans or [
                # Single-subplan default keeps hierarchy clean for small plans
                type("_DefaultSP", (), {
                    "ref": "default",
                    "title": submission.title or plan["title"],
                    "scope_md": "Primary implementation scope for this plan.",
                    "interfaces_md": "",
                    "depends_on_refs": [],
                })()
            ]

            subplan_seq = project_row["next_subplan_seq"]
            ticket_seq = project_row["next_ticket_seq"]

            subplan_ref_to_id: dict[str, str] = {}
            subplan_edges: dict[str, list[str]] = {}
            created_subplan_ids: list[str] = []

            for sort_idx, sp in enumerate(subplan_drafts):
                sp_ref = sp.ref or f"sp_{sort_idx + 1}"
                if sp_ref in subplan_ref_to_id:
                    raise ValidationError(f"Duplicate subplan ref '{sp_ref}'.")
                sp_id = f"sub_{uuid.uuid4().hex[:10]}"
                sp_key = f"SUB-{subplan_seq}"
                subplan_seq += 1
                subplan_ref_to_id[sp_ref] = sp_id
                subplan_edges[sp_ref] = list(sp.depends_on_refs)
                created_subplan_ids.append(sp_id)
                conn.execute(
                    """
                    INSERT INTO subplans
                        (id, project_id, plan_id, key, title, scope_md, interfaces_md, status, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sp_id,
                        project_row["id"],
                        plan["id"],
                        sp_key,
                        sp.title.strip(),
                        sp.scope_md.strip(),
                        sp.interfaces_md.strip(),
                        target_subplan_status,
                        sort_idx,
                        now,
                        now,
                    ),
                )

            # Validate & insert subplan dependencies
            for sp_ref, dep_refs in subplan_edges.items():
                for dep_ref in dep_refs:
                    if dep_ref not in subplan_ref_to_id:
                        raise ValidationError(f"Subplan '{sp_ref}' depends_on unknown ref '{dep_ref}'.")
            sp_cycle = _detect_cycle(subplan_edges)
            if sp_cycle:
                raise ValidationError(f"Circular subplan dependency detected: {' -> '.join(sp_cycle)}")
            for sp_ref, dep_refs in subplan_edges.items():
                for dep_ref in dep_refs:
                    conn.execute(
                        "INSERT INTO subplan_dependencies (subplan_id, depends_on_subplan_id) VALUES (?, ?)",
                        (subplan_ref_to_id[sp_ref], subplan_ref_to_id[dep_ref]),
                    )

            # Create tickets
            ticket_ref_to_id: dict[str, str] = {}
            ticket_id_to_key: dict[str, str] = {}
            ticket_edges: dict[str, list[str]] = {}
            default_subplan_id = created_subplan_ids[0]

            for sort_idx, t in enumerate(submission.tickets):
                t_ref = t.ref or f"t_{sort_idx + 1}"
                if t_ref in ticket_ref_to_id:
                    raise ValidationError(f"Duplicate ticket ref '{t_ref}'.")
                tier = self._get_tier_row(conn, t.tier_code)
                if t.subplan_ref:
                    if t.subplan_ref not in subplan_ref_to_id:
                        raise ValidationError(
                            f"Ticket '{t.title}' references unknown subplan_ref '{t.subplan_ref}'."
                        )
                    sp_id = subplan_ref_to_id[t.subplan_ref]
                else:
                    sp_id = default_subplan_id

                t_id = f"tkt_{uuid.uuid4().hex[:10]}"
                t_key = f"TKT-{ticket_seq}"
                ticket_seq += 1
                ticket_ref_to_id[t_ref] = t_id
                ticket_id_to_key[t_id] = t_key
                ticket_edges[t_ref] = t.all_precondition_refs()
                cleaned_ac = [c.strip() for c in t.acceptance_criteria if c.strip()]
                conn.execute(
                    """
                    INSERT INTO tickets
                        (id, project_id, plan_id, subplan_id, milestone_id, key, title, description_md,
                         acceptance_criteria_json, file_hints_json, kind, tier_id, initial_tier_id,
                         status, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t_id,
                        project_row["id"],
                        plan["id"],
                        sp_id,
                        draft_milestone_id(conn, plan, t),
                        t_key,
                        t.title.strip(),
                        t.description_md.strip(),
                        _jdumps(cleaned_ac),
                        _jdumps([f.strip() for f in t.file_hints if f.strip()]),
                        t.kind.value,
                        tier["id"],
                        tier["id"],
                        target_ticket_status,
                        sort_idx,
                        now,
                        now,
                    ),
                )
                self._insert_ticket_criteria(conn, t_id, cleaned_ac)

            # Validate & insert ticket preconditions (supports same-plan refs AND existing project ticket keys/IDs)
            resolved_edges: dict[str, list[str]] = {}
            for t_ref, blockers in ticket_edges.items():
                tid = ticket_ref_to_id[t_ref]
                dep_ids: list[str] = []
                for b_ref in blockers:
                    if b_ref in ticket_ref_to_id:
                        dep_id = ticket_ref_to_id[b_ref]
                    else:
                        existing_t = conn.execute(
                            "SELECT id FROM tickets WHERE project_id = ? AND (id = ? OR UPPER(key) = UPPER(?))",
                            (project_row["id"], b_ref, b_ref),
                        ).fetchone()
                        if not existing_t:
                            raise ValidationError(
                                f"Ticket '{t_ref}' precondition references unknown ref or ticket '{b_ref}'."
                            )
                        dep_id = existing_t["id"]
                    if dep_id not in dep_ids:
                        dep_ids.append(dep_id)
                resolved_edges[tid] = dep_ids
            self._validate_project_ticket_graph(
                conn, project_row["id"], resolved_edges, extra_key_map=ticket_id_to_key
            )
            for tid, dep_ids in resolved_edges.items():
                for dep_id in dep_ids:
                    conn.execute(
                        "INSERT INTO ticket_dependencies (ticket_id, blocked_by_ticket_id) VALUES (?, ?)",
                        (tid, dep_id),
                    )

            # Update project sequences & release planning lease
            conn.execute(
                "UPDATE projects SET next_subplan_seq = ?, next_ticket_seq = ?, updated_at = ? WHERE id = ?",
                (subplan_seq, ticket_seq, now, project_row["id"]),
            )
            if plan["active_lease_id"]:
                conn.execute(
                    "UPDATE leases SET released_at = ?, release_reason = 'completed' WHERE id = ?",
                    (now, plan["active_lease_id"]),
                )

            conn.execute(
                """
                UPDATE plans
                SET title = ?, spec_md = ?, goals_json = ?, non_goals_json = ?,
                    acceptance_criteria_json = ?, status = ?, active_lease_id = NULL, updated_at = ?
                WHERE id = ?
                """,
                (
                    (submission.title or plan["title"]).strip(),
                    submission.spec_md.strip(),
                    _jdumps([g.strip() for g in submission.goals if g.strip()]),
                    _jdumps([n.strip() for n in submission.non_goals if n.strip()]),
                    _jdumps([c.strip() for c in submission.acceptance_criteria if c.strip()]),
                    target_plan_status,
                    now,
                    plan["id"],
                ),
            )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="plan",
                entity_id=plan["id"],
                event_type="plan_submitted",
                actor_type="agent",
                actor_label=self._actor_label(resolved),
                model_snapshot=self._model_snapshot(resolved),
                payload={
                    "subplan_count": len(created_subplan_ids),
                    "ticket_count": len(ticket_ref_to_id),
                    "awaiting_approval": needs_approval,
                },
            )
            updated_plan = conn.execute("SELECT * FROM plans WHERE id = ?", (plan["id"],)).fetchone()
            created_tickets = [
                self._serialize_ticket(
                    conn, conn.execute("SELECT * FROM tickets WHERE id = ?", (tid,)).fetchone()
                )
                for tid in ticket_ref_to_id.values()
            ]
            return {
                "plan": self._serialize_plan(conn, project_row, updated_plan),
                "tickets": created_tickets,
            }

    def update_plan_gates(
        self,
        *,
        project_ref: str,
        plan_ref: str,
        overrides: PlanGateOverrides,
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            project_row = self._get_project_row(conn, project_ref)
            plan = self._get_plan_row(conn, project_row["id"], plan_ref)
            current = _jloads(plan["gate_overrides_json"], {})
            for field_name, val in overrides.model_dump(exclude_unset=True).items():
                if val is None:
                    current.pop(field_name, None)
                else:
                    current[field_name] = val
            now = utc_now_iso()
            conn.execute(
                "UPDATE plans SET gate_overrides_json = ?, updated_at = ? WHERE id = ?",
                (_jdumps(current), now, plan["id"]),
            )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="plan",
                entity_id=plan["id"],
                event_type="plan_gates_updated",
                actor_type="human",
                actor_label=actor_label,
                payload={"gate_overrides": current},
            )
            updated = conn.execute("SELECT * FROM plans WHERE id = ?", (plan["id"],)).fetchone()
            return self._serialize_plan(conn, project_row, updated)

    def approve_plan(
        self,
        *,
        project_ref: str,
        plan_ref: str,
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            project_row = self._get_project_row(conn, project_ref)
            plan = self._get_plan_row(conn, project_row["id"], plan_ref)
            now = utc_now_iso()
            if plan["status"] == PlanStatus.AWAITING_PLAN_APPROVAL:
                conn.execute(
                    "UPDATE plans SET status = ?, updated_at = ? WHERE id = ?",
                    (PlanStatus.ACTIVE, now, plan["id"]),
                )
                conn.execute(
                    "UPDATE subplans SET status = ?, updated_at = ? WHERE plan_id = ? AND status = ?",
                    (SubplanStatus.ACTIVE, now, plan["id"], SubplanStatus.DRAFT),
                )
                conn.execute(
                    "UPDATE tickets SET status = ?, updated_at = ? WHERE plan_id = ? AND status = ?",
                    (TicketStatus.READY, now, plan["id"], TicketStatus.DRAFT),
                )
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="plan",
                    entity_id=plan["id"],
                    event_type="plan_approved",
                    actor_type="human",
                    actor_label=actor_label,
                    payload={"plan_key": plan["key"]},
                )
            elif plan["status"] == PlanStatus.AWAITING_FINAL_APPROVAL:
                plan_tickets = conn.execute(
                    "SELECT * FROM tickets WHERE plan_id = ? AND status != ?",
                    (plan["id"], TicketStatus.DONE),
                ).fetchall()
                for pt in plan_tickets:
                    self._require_all_criteria_checked(conn, pt, "complete final sign-off")
                conn.execute(
                    "UPDATE plans SET status = ?, updated_at = ? WHERE id = ?",
                    (PlanStatus.DONE, now, plan["id"]),
                )
                conn.execute(
                    "UPDATE subplans SET status = ?, updated_at = ? WHERE plan_id = ?",
                    (SubplanStatus.DONE, now, plan["id"]),
                )
                conn.execute(
                    "UPDATE tickets SET status = ?, updated_at = ? WHERE plan_id = ? AND status = ?",
                    (TicketStatus.DONE, now, plan["id"], TicketStatus.QA_PASSED),
                )
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="plan",
                    entity_id=plan["id"],
                    event_type="plan_final_approved",
                    actor_type="human",
                    actor_label=actor_label,
                    payload={"plan_key": plan["key"]},
                )
            else:
                raise ConflictError(f"Plan {plan['key']} is not awaiting approval (status: {plan['status']}).")
            updated = conn.execute("SELECT * FROM plans WHERE id = ?", (plan["id"],)).fetchone()
            return self._serialize_plan(conn, project_row, updated)

    # ------------------------------------------------------------------
    # Tickets: Create, Claim (Dev / QA), Submit Dev, Submit QA
    # ------------------------------------------------------------------
    def create_ticket(
        self,
        *,
        project_ref: str | None = None,
        repo_path: str | None = None,
        plan_ref: str,
        subplan_ref: str | None = None,
        draft: TicketDraftInput,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        if not draft.title.strip():
            raise ValidationError("Ticket title cannot be empty.")
        if not draft.acceptance_criteria or not any(c.strip() for c in draft.acceptance_criteria):
            raise ValidationError("Ticket must include at least one acceptance criterion.")
        with self.db.transaction() as conn:
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            plan = self._get_plan_row(conn, project_row["id"], plan_ref)
            sp_id: str | None = None
            target_subplan = draft.subplan_ref or subplan_ref
            if target_subplan:
                sp_row = self._get_subplan_row(conn, project_row["id"], target_subplan)
                if subplan_ref and subplan_ref != sp_row["id"] and subplan_ref.upper() != sp_row["key"]:
                    raise ValidationError("subplan_ref and draft.subplan_ref must identify the same subplan.")
                if sp_row["plan_id"] != plan["id"]:
                    raise ValidationError(
                        f"Subplan '{sp_row['key']}' belongs to a different plan, not '{plan['key']}'."
                    )
                sp_id = sp_row["id"]
            else:
                first_sp = conn.execute(
                    "SELECT id FROM subplans WHERE plan_id = ? ORDER BY sort_order ASC LIMIT 1",
                    (plan["id"],),
                ).fetchone()
                if first_sp:
                    sp_id = first_sp["id"]
            tier = self._get_tier_row(conn, draft.tier_code)
            # Resolve preconditions before inserting the ticket so unknown/predicted keys fail cleanly
            precondition_rows: list[sqlite3.Row] = []
            seen_pre_ids: set[str] = set()
            for blocker_ref in draft.all_precondition_refs():
                b_row = self._get_ticket_row(conn, project_row["id"], blocker_ref)
                if b_row["id"] not in seen_pre_ids:
                    seen_pre_ids.add(b_row["id"])
                    precondition_rows.append(b_row)
            seq = project_row["next_ticket_seq"]
            t_key = f"TKT-{seq}"
            t_id = f"tkt_{uuid.uuid4().hex[:10]}"
            now = utc_now_iso()
            status = TicketStatus.DRAFT if plan["status"] == PlanStatus.AWAITING_PLAN_APPROVAL else TicketStatus.READY
            next_sort = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM tickets WHERE plan_id = ?",
                (plan["id"],),
            ).fetchone()[0]
            cleaned_ac = [c.strip() for c in draft.acceptance_criteria if c.strip()]
            conn.execute(
                "UPDATE projects SET next_ticket_seq = ?, updated_at = ? WHERE id = ?",
                (seq + 1, now, project_row["id"]),
            )
            conn.execute(
                """
                INSERT INTO tickets
                    (id, project_id, plan_id, subplan_id, milestone_id, key, title, description_md,
                     acceptance_criteria_json, file_hints_json, kind, tier_id, initial_tier_id,
                     status, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    t_id,
                    project_row["id"],
                    plan["id"],
                    sp_id,
                    draft_milestone_id(conn, plan, draft),
                    t_key,
                    draft.title.strip(),
                    draft.description_md.strip(),
                    _jdumps(cleaned_ac),
                    _jdumps([f.strip() for f in draft.file_hints if f.strip()]),
                    draft.kind.value,
                    tier["id"],
                    tier["id"],
                    status,
                    next_sort,
                    now,
                    now,
                ),
            )
            self._insert_ticket_criteria(conn, t_id, cleaned_ac)
            precondition_keys: list[str] = []
            for b_row in precondition_rows:
                precondition_keys.append(b_row["key"])
                conn.execute(
                    "INSERT INTO ticket_dependencies (ticket_id, blocked_by_ticket_id) VALUES (?, ?)",
                    (t_id, b_row["id"]),
                )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="ticket",
                entity_id=t_id,
                event_type="ticket_created",
                actor_type=actor_type,
                actor_label=actor_label,
                payload={
                    "key": t_key,
                    "tier": tier["code"],
                    "kind": draft.kind.value,
                    "preconditions": precondition_keys,
                    "acceptance_criteria_count": len(cleaned_ac),
                },
            )
            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (t_id,)).fetchone()
            return self._serialize_ticket(conn, row)

    def _active_work_conflict(self, conn: sqlite3.Connection, ticket: sqlite3.Row, action: str) -> ConflictError:
        lease = self._serialize_lease(conn, ticket["active_lease_id"])
        if lease:
            worker = lease["worker_label"]
            branch_info = f" on branch '{lease['branch_or_worktree']}'" if lease.get("branch_or_worktree") else ""
            return ConflictError(
                f"Ticket {ticket['key']} is already being worked on by {worker}{branch_info} "
                f"(status: '{ticket['status']}', claimed at {lease['claimed_at']}).",
                hint="Pick another unblocked ticket to avoid parallel work conflicts, or release the current lock first.",
                details={"active_lease": lease, "ticket_key": ticket["key"], "status": ticket["status"]},
            )
        return ConflictError(
            f"Ticket {ticket['key']} cannot {action} from status '{ticket['status']}'.",
            details={"ticket_key": ticket["key"], "status": ticket["status"]},
        )

    def claim_ticket(
        self,
        *,
        ticket_ref: str,
        stage: Literal["dev", "qa"],
        identity: AgentIdentityInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
        allow_self_qa: bool = False,
        ttl_minutes: int | None = None,
        manual_lock: bool = False,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = self._require_resolved_identity(conn, identity)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)

            # Strict capability tier check
            t_tier = conn.execute("SELECT * FROM capability_tiers WHERE id = ?", (ticket["tier_id"],)).fetchone()
            if ticket["tier_id"] != resolved.tier_id:
                raise PermissionTierError(
                    f"Ticket {ticket['key']} requires exact capability tier {t_tier['code']} ({t_tier['name']}). "
                    f"Your resolved tier is {resolved.tier_code} ({resolved.tier_name}).",
                    hint="Strict tier matching is active: only agents in the ticket's assigned tier may claim it.",
                    details={"ticket_tier": t_tier["code"], "agent_tier": resolved.tier_code},
                )

            cfg = self._project_config(project_row)
            now = utc_now_iso()

            if stage == "dev":
                if ticket["status"] not in (TicketStatus.READY, TicketStatus.REWORK) or ticket["active_lease_id"]:
                    raise self._active_work_conflict(conn, ticket, "be claimed for Dev")
                blockers = self._ticket_blockers(conn, ticket)
                if blockers:
                    b_list = ", ".join(f"{b['key']} ({b['status']})" for b in blockers)
                    raise ConflictError(
                        f"Ticket {ticket['key']} cannot start development until preconditions are done: {b_list}.",
                        hint="Finish the precondition ticket(s)/subplan(s) before claiming this ticket for Dev.",
                        details={
                            "blockers": blockers,
                            "preconditions": self._ticket_preconditions(conn, ticket),
                        },
                    )
                lease = self._create_lease(
                    conn,
                    project_row=project_row,
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    stage="dev",
                    resolved=resolved,
                    manual_lock=manual_lock,
                    ttl_minutes=ttl_minutes,
                )
                conn.execute(
                    "UPDATE tickets SET status = ?, active_lease_id = ?, updated_at = ? WHERE id = ?",
                    (TicketStatus.IN_DEV, lease["id"], now, ticket["id"]),
                )
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    event_type="dev_claimed",
                    actor_type="agent",
                    actor_label=self._actor_label(resolved),
                    model_snapshot=self._model_snapshot(resolved),
                    payload={"lease_id": lease["id"], "rework_count": ticket["rework_count"]},
                )
                playbook = self._get_effective_playbook(conn, "dev", project_row["id"])
            elif stage == "qa":
                if ticket["status"] != TicketStatus.READY_FOR_QA or ticket["active_lease_id"]:
                    raise self._active_work_conflict(conn, ticket, "be claimed for QA")
                if cfg.prevent_self_qa and not allow_self_qa and ticket["last_dev_session_id"] == resolved.session_id:
                    raise ConflictError(
                        f"Self-QA guard: session '{resolved.session_id}' implemented {ticket['key']} and cannot QA its own code.",
                        hint="Use a fresh agent session for independent QA, or pass allow_self_qa=True intentionally.",
                    )
                lease = self._create_lease(
                    conn,
                    project_row=project_row,
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    stage="qa",
                    resolved=resolved,
                    manual_lock=manual_lock,
                    ttl_minutes=ttl_minutes,
                )
                conn.execute(
                    "UPDATE tickets SET status = ?, active_lease_id = ?, updated_at = ? WHERE id = ?",
                    (TicketStatus.IN_QA, lease["id"], now, ticket["id"]),
                )
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    event_type="qa_claimed",
                    actor_type="agent",
                    actor_label=self._actor_label(resolved),
                    model_snapshot=self._model_snapshot(resolved),
                    payload={"lease_id": lease["id"]},
                )
                playbook = self._get_effective_playbook(conn, "qa", project_row["id"])
            else:
                raise ValidationError(f"Unsupported claim stage '{stage}'. Must be 'dev' or 'qa'.")

            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            plan = conn.execute("SELECT * FROM plans WHERE id = ?", (ticket["plan_id"],)).fetchone()
            subplan = (
                conn.execute("SELECT * FROM subplans WHERE id = ?", (ticket["subplan_id"],)).fetchone()
                if ticket["subplan_id"]
                else None
            )
            recent_handoffs = [
                {
                    "event_type": r["event_type"],
                    "actor_label": r["actor_label"],
                    "payload": _jloads(r["payload_json"], {}),
                    "created_at": r["created_at"],
                }
                for r in conn.execute(
                    """
                    SELECT event_type, actor_label, payload_json, created_at FROM events
                    WHERE entity_type = 'ticket' AND entity_id = ?
                      AND event_type IN ('dev_submitted', 'qa_failed', 'qa_passed', 'alignment_drift')
                    ORDER BY seq DESC LIMIT 6
                    """,
                    (ticket["id"],),
                ).fetchall()
            ]
            comments = [
                dict(r)
                for r in conn.execute(
                    "SELECT author_type, author_label, body_md, created_at FROM comments WHERE entity_type = 'ticket' AND entity_id = ? ORDER BY created_at ASC",
                    (ticket["id"],),
                ).fetchall()
            ]
            return {
                "ticket": self._serialize_ticket(conn, updated),
                "lease": lease,
                "playbook": playbook,
                "context": {
                    "plan": {
                        "key": plan["key"],
                        "title": plan["title"],
                        "spec_md": plan["spec_md"],
                        "goals": _jloads(plan["goals_json"], []),
                        "non_goals": _jloads(plan["non_goals_json"], []),
                        "acceptance_criteria": _jloads(plan["acceptance_criteria_json"], []),
                    },
                    "subplan": (
                        {
                            "key": subplan["key"],
                            "title": subplan["title"],
                            "scope_md": subplan["scope_md"],
                            "interfaces_md": subplan["interfaces_md"],
                        }
                        if subplan
                        else None
                    ),
                    "recent_handoffs": recent_handoffs,
                    "comments": comments,
                },
            }

    def start_work(
        self,
        *,
        ticket_ref: str,
        project_ref: str | None = None,
        repo_path: str | None = None,
        identity: AgentIdentityInput | None = None,
        worker_label: str | None = None,
        reported_model: str | None = None,
        reported_effort: str | None = None,
        branch_or_worktree: str | None = None,
        manual_lock: bool = True,
        ttl_minutes: int | None = None,
        harness: str | None = None,
    ) -> dict[str, Any]:
        """Atomically mark a ticket as being worked on so no other model picks it up in parallel."""
        if identity is not None:
            return self.claim_ticket(
                ticket_ref=ticket_ref,
                stage="dev",
                identity=identity,
                project_ref=project_ref,
                repo_path=repo_path,
                ttl_minutes=ttl_minutes,
                manual_lock=manual_lock,
            )

        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)

            if ticket["status"] in (TicketStatus.IN_DEV, TicketStatus.IN_QA) or ticket["active_lease_id"]:
                raise self._active_work_conflict(conn, ticket, "start work")
            if ticket["status"] == TicketStatus.BLOCKED:
                raise ConflictError(
                    f"Ticket {ticket['key']} is blocked: {ticket['blocked_reason']}",
                    hint="Resolve the blocker first, then unblock the ticket with a note on what changed.",
                    details={"blocker": self._serialize_blocker(ticket)},
                )
            if ticket["status"] not in (
                TicketStatus.READY,
                TicketStatus.REWORK,
                TicketStatus.DRAFT,
            ):
                raise ConflictError(
                    f"Ticket {ticket['key']} cannot be marked as being worked on from status '{ticket['status']}'."
                )

            blockers = self._ticket_blockers(conn, ticket)
            if blockers:
                b_list = ", ".join(f"{b['key']} ({b['status']})" for b in blockers)
                raise ConflictError(
                    f"Ticket {ticket['key']} cannot start development until preconditions are done: {b_list}.",
                    hint="Finish the precondition ticket(s) before marking this ticket as being worked on.",
                    details={
                        "blockers": blockers,
                        "preconditions": self._ticket_preconditions(conn, ticket),
                    },
                )

            label = (worker_label or reported_model or "Human").strip() or "Human"
            lease = self._create_lease(
                conn,
                project_row=project_row,
                entity_type="ticket",
                entity_id=ticket["id"],
                stage="dev",
                resolved=None,
                worker_label=label,
                reported_model=reported_model,
                reported_effort=reported_effort,
                branch_or_worktree=branch_or_worktree,
                manual_lock=manual_lock,
                ttl_minutes=ttl_minutes,
                harness=harness or "web-ui",
            )
            now = utc_now_iso()
            conn.execute(
                "UPDATE tickets SET status = ?, active_lease_id = ?, updated_at = ? WHERE id = ?",
                (TicketStatus.IN_DEV, lease["id"], now, ticket["id"]),
            )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="ticket",
                entity_id=ticket["id"],
                event_type="work_started",
                actor_type="human",
                actor_label=label,
                payload={
                    "lease_id": lease["id"],
                    "worker_label": label,
                    "manual_lock": manual_lock,
                    "branch_or_worktree": branch_or_worktree,
                },
            )
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {"ticket": self._serialize_ticket(conn, updated), "lease": lease}

    def stop_work(
        self,
        *,
        ticket_ref: str,
        project_ref: str | None = None,
        repo_path: str | None = None,
        reason: str = "stopped",
        identity: AgentIdentityInput | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
        force: bool = False,
    ) -> dict[str, Any]:
        """Release the active work lock on a ticket and return it to the queue."""
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)

            if ticket["status"] not in (TicketStatus.IN_DEV, TicketStatus.IN_QA) and not ticket["active_lease_id"]:
                raise ConflictError(
                    f"Ticket {ticket['key']} is not currently marked as being worked on (status: '{ticket['status']}')."
                )

            eff_actor_type = actor_type
            eff_actor_label = actor_label
            model_snapshot: dict[str, Any] | None = None
            if identity is not None:
                resolved = self._require_resolved_identity(conn, identity)
                eff_actor_type = "agent"
                eff_actor_label = self._actor_label(resolved)
                model_snapshot = self._model_snapshot(resolved)
                if ticket["active_lease_id"] and not force:
                    lease = conn.execute(
                        "SELECT * FROM leases WHERE id = ?", (ticket["active_lease_id"],)
                    ).fetchone()
                    if lease and lease["released_at"] is None and lease["agent_session_id"] != resolved.session_id:
                        holder = lease["worker_label"] or lease["agent_session_id"]
                        raise ConflictError(
                            f"Ticket {ticket['key']} is currently locked by {holder}, not session '{resolved.session_id}'."
                        )

            now = utc_now_iso()
            released_lease_id = ticket["active_lease_id"]
            if released_lease_id:
                conn.execute(
                    "UPDATE leases SET released_at = ?, release_reason = ? WHERE id = ?",
                    (now, reason, released_lease_id),
                )

            if ticket["status"] == TicketStatus.IN_DEV:
                new_status = TicketStatus.REWORK if ticket["rework_count"] > 0 else TicketStatus.READY
            elif ticket["status"] == TicketStatus.IN_QA:
                new_status = TicketStatus.READY_FOR_QA
            else:
                new_status = ticket["status"]

            conn.execute(
                "UPDATE tickets SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                (new_status, now, ticket["id"]),
            )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="ticket",
                entity_id=ticket["id"],
                event_type="work_stopped",
                actor_type=eff_actor_type,
                actor_label=eff_actor_label,
                model_snapshot=model_snapshot,
                payload={"lease_id": released_lease_id, "reason": reason, "returned_to": new_status},
            )
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {"stopped": True, "ticket": self._serialize_ticket(conn, updated)}

    def submit_dev(
        self,
        *,
        ticket_ref: str,
        submission: DevSubmissionInput,
        identity: AgentIdentityInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        if not submission.summary.strip():
            raise ValidationError("Dev submission requires a non-empty summary.")
        if not submission.tests_run or not any(t.strip() for t in submission.tests_run):
            raise ValidationError(
                "Dev submission requires tests_run (exact test commands/results executed).",
                hint="Run unit tests for your changes and include the commands/outcomes in tests_run.",
            )
        if submission.test_status.strip().lower() != "passed":
            raise ValidationError(
                f"Cannot hand off to QA with test_status='{submission.test_status}'. Unit tests must pass first."
            )

        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = self._require_resolved_identity(conn, identity)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            if ticket["status"] != TicketStatus.IN_DEV:
                raise ConflictError(f"Ticket {ticket['key']} is not in 'in_dev' status (current: {ticket['status']}).")
            if ticket["active_lease_id"]:
                lease = conn.execute("SELECT * FROM leases WHERE id = ?", (ticket["active_lease_id"],)).fetchone()
                if lease and lease["released_at"] is None and lease["agent_session_id"] != resolved.session_id:
                    holder = lease["worker_label"] or lease["agent_session_id"]
                    raise ConflictError(
                        f"Ticket {ticket['key']} is leased by {holder} (session '{lease['agent_session_id']}'), not '{resolved.session_id}'."
                    )

            # Apply any acceptance criterion checkmarks submitted with Dev handoff
            for item in submission.checked_criteria:
                if isinstance(item, CriterionCheckInput):
                    c_ref = item.criterion
                    c_checked = item.checked
                    c_note = item.evidence_note
                else:
                    c_ref = item
                    c_checked = True
                    c_note = None
                self._apply_criterion_check(
                    conn,
                    project_id=project_row["id"],
                    ticket_row=ticket,
                    criterion_ref=c_ref,
                    checked=c_checked,
                    evidence_note=c_note,
                    actor_type="agent",
                    actor_label=self._actor_label(resolved),
                    model_snapshot=self._model_snapshot(resolved),
                )

            # All acceptance criteria MUST be fulfilled & check-marked before Dev finishes
            self._require_all_criteria_checked(conn, ticket, "finish Dev and hand off to QA")

            if ticket["active_lease_id"]:
                conn.execute(
                    "UPDATE leases SET released_at = ?, release_reason = 'completed' WHERE id = ?",
                    (utc_now_iso(), ticket["active_lease_id"]),
                )

            now = utc_now_iso()
            conn.execute(
                """
                UPDATE tickets
                SET status = ?, last_dev_session_id = ?, active_lease_id = NULL, updated_at = ?
                WHERE id = ?
                """,
                (TicketStatus.READY_FOR_QA, resolved.session_id, now, ticket["id"]),
            )
            payload_data = submission.model_dump()
            payload_data["acceptance_criteria"] = self._get_ticket_criteria(conn, ticket["id"])
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="ticket",
                entity_id=ticket["id"],
                event_type="dev_submitted",
                actor_type="agent",
                actor_label=self._actor_label(resolved),
                model_snapshot=self._model_snapshot(resolved),
                payload=payload_data,
            )
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {"ticket": self._serialize_ticket(conn, updated)}

    def submit_qa(
        self,
        *,
        ticket_ref: str,
        submission: QaSubmissionInput,
        identity: AgentIdentityInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        outcome = submission.outcome.strip().lower()
        if outcome not in ("pass", "fail"):
            raise ValidationError("QA outcome must be 'pass' or 'fail'.")
        if not submission.verification_summary.strip():
            raise ValidationError("QA submission requires verification_summary.")
        if outcome == "pass" and (not submission.checks_run or not any(c.strip() for c in submission.checks_run)):
            raise ValidationError(
                "Passing QA requires checks_run listing the verification commands/checks performed."
            )
        if outcome == "fail":
            if not (submission.failure_reason or "").strip() or not (submission.repro_steps or "").strip():
                raise ValidationError(
                    "Failing QA requires both failure_reason and repro_steps so Dev can fix it cleanly."
                )

        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = self._require_resolved_identity(conn, identity)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            if ticket["status"] != TicketStatus.IN_QA:
                raise ConflictError(f"Ticket {ticket['key']} is not in 'in_qa' status (current: {ticket['status']}).")
            if ticket["active_lease_id"]:
                lease = conn.execute("SELECT * FROM leases WHERE id = ?", (ticket["active_lease_id"],)).fetchone()
                if lease and lease["released_at"] is None and lease["agent_session_id"] != resolved.session_id:
                    holder = lease["worker_label"] or lease["agent_session_id"]
                    raise ConflictError(
                        f"Ticket {ticket['key']} is leased by {holder} (session '{lease['agent_session_id']}'), not '{resolved.session_id}'."
                    )

            if outcome == "pass":
                self._require_all_criteria_checked(conn, ticket, "pass QA")

            if ticket["active_lease_id"]:
                conn.execute(
                    "UPDATE leases SET released_at = ?, release_reason = 'completed' WHERE id = ?",
                    (utc_now_iso(), ticket["active_lease_id"]),
                )

            now = utc_now_iso()
            escalated_to: str | None = None
            blocked = False

            if outcome == "pass":
                conn.execute(
                    "UPDATE tickets SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                    (TicketStatus.QA_PASSED, now, ticket["id"]),
                )
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    event_type="qa_passed",
                    actor_type="agent",
                    actor_label=self._actor_label(resolved),
                    model_snapshot=self._model_snapshot(resolved),
                    payload=submission.model_dump(),
                )
                self._recompute_plan_progress(conn, project_row, ticket["plan_id"])
            else:
                for uc_ref in submission.uncheck_criteria:
                    self._apply_criterion_check(
                        conn,
                        project_id=project_row["id"],
                        ticket_row=ticket,
                        criterion_ref=uc_ref,
                        checked=False,
                        evidence_note=f"Unchecked by QA: {(submission.failure_reason or '').strip()}",
                        actor_type="agent",
                        actor_label=self._actor_label(resolved),
                        model_snapshot=self._model_snapshot(resolved),
                    )
                cfg = self._project_config(project_row)
                new_rework = ticket["rework_count"] + 1
                new_tier_rework = ticket["tier_rework_count"] + 1
                new_tier_id = ticket["tier_id"]
                new_status = TicketStatus.REWORK

                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    event_type="qa_failed",
                    actor_type="agent",
                    actor_label=self._actor_label(resolved),
                    model_snapshot=self._model_snapshot(resolved),
                    payload={**submission.model_dump(), "rework_count": new_rework},
                )

                if cfg.max_rework_before_escalate > 0 and new_tier_rework >= cfg.max_rework_before_escalate:
                    current_tier = conn.execute(
                        "SELECT * FROM capability_tiers WHERE id = ?", (ticket["tier_id"],)
                    ).fetchone()
                    next_tier = conn.execute(
                        "SELECT * FROM capability_tiers WHERE rank > ? ORDER BY rank ASC LIMIT 1",
                        (current_tier["rank"],),
                    ).fetchone()
                    if next_tier:
                        new_tier_id = next_tier["id"]
                        new_tier_rework = 0
                        escalated_to = next_tier["code"]
                        self._record_event(
                            conn,
                            project_id=project_row["id"],
                            entity_type="ticket",
                            entity_id=ticket["id"],
                            event_type="ticket_auto_escalated",
                            actor_type="system",
                            actor_label="Workflow Engine",
                            payload={
                                "from_tier": current_tier["code"],
                                "to_tier": next_tier["code"],
                                "reason": f"Failed QA {cfg.max_rework_before_escalate} times at {current_tier['code']}",
                            },
                        )
                    else:
                        blocked = True
                        block_reason = (
                            f"Failed QA {cfg.max_rework_before_escalate} times at the top tier "
                            f"({current_tier['code']}). Human review needed. Latest failure: "
                            f"{(submission.failure_reason or '').strip()}"
                        )

                conn.execute(
                    """
                    UPDATE tickets
                    SET status = ?, tier_id = ?, rework_count = ?, tier_rework_count = ?,
                        active_lease_id = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_status, new_tier_id, new_rework, new_tier_rework, now, ticket["id"]),
                )
                if blocked:
                    self._apply_block(
                        conn,
                        project_row=project_row,
                        ticket=conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone(),
                        category=BlockerCategory.HUMAN_INPUT,
                        reason=block_reason,
                        recheck_after_minutes=None,
                        actor_type="system",
                        actor_label="Workflow Engine",
                    )

            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            plan_updated = conn.execute("SELECT * FROM plans WHERE id = ?", (ticket["plan_id"],)).fetchone()
            return {
                "ticket": self._serialize_ticket(conn, updated),
                "escalated_to": escalated_to,
                "blocked": blocked,
                "blocked_human": blocked,  # Deprecated alias of "blocked".
                "plan_status": plan_updated["status"],
            }

    # ------------------------------------------------------------------
    # Plan & Subplan Alignment Phase
    # ------------------------------------------------------------------
    def claim_alignment(
        self,
        *,
        entity_type: Literal["subplan", "plan"],
        entity_ref: str,
        identity: AgentIdentityInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = self._require_resolved_identity(conn, identity)
            self._require_planning_tier(conn, project_row, resolved)

            now = utc_now_iso()
            if entity_type == "subplan":
                sp = self._get_subplan_row(conn, project_row["id"], entity_ref)
                if sp["status"] != SubplanStatus.READY_FOR_ALIGNMENT:
                    raise ConflictError(
                        f"Subplan {sp['key']} is in status '{sp['status']}', not 'ready_for_alignment'."
                    )
                lease = self._create_lease(
                    conn,
                    project_row=project_row,
                    entity_type="subplan",
                    entity_id=sp["id"],
                    stage="alignment",
                    resolved=resolved,
                )
                conn.execute(
                    "UPDATE subplans SET status = ?, active_lease_id = ?, updated_at = ? WHERE id = ?",
                    (SubplanStatus.IN_ALIGNMENT, lease["id"], now, sp["id"]),
                )
                plan = conn.execute("SELECT * FROM plans WHERE id = ?", (sp["plan_id"],)).fetchone()
                ticket_rows = conn.execute(
                    "SELECT * FROM tickets WHERE subplan_id = ? ORDER BY sort_order ASC", (sp["id"],)
                ).fetchall()
                entity_id = sp["id"]
                target_payload: dict[str, Any] = {
                    "entity_type": "subplan",
                    "id": sp["id"],
                    "key": sp["key"],
                    "title": sp["title"],
                    "scope_md": sp["scope_md"],
                    "interfaces_md": sp["interfaces_md"],
                }
            elif entity_type == "plan":
                plan = self._get_plan_row(conn, project_row["id"], entity_ref)
                if plan["status"] != PlanStatus.READY_FOR_ALIGNMENT:
                    raise ConflictError(
                        f"Plan {plan['key']} is in status '{plan['status']}', not 'ready_for_alignment'."
                    )
                lease = self._create_lease(
                    conn,
                    project_row=project_row,
                    entity_type="plan",
                    entity_id=plan["id"],
                    stage="alignment",
                    resolved=resolved,
                )
                conn.execute(
                    "UPDATE plans SET status = ?, active_lease_id = ?, updated_at = ? WHERE id = ?",
                    (PlanStatus.IN_ALIGNMENT, lease["id"], now, plan["id"]),
                )
                ticket_rows = conn.execute(
                    "SELECT * FROM tickets WHERE plan_id = ? ORDER BY sort_order ASC", (plan["id"],)
                ).fetchall()
                entity_id = plan["id"]
                target_payload = {
                    "entity_type": "plan",
                    "id": plan["id"],
                    "key": plan["key"],
                    "title": plan["title"],
                }
            else:
                raise ValidationError("entity_type must be 'subplan' or 'plan'.")

            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type=entity_type,
                entity_id=entity_id,
                event_type="alignment_claimed",
                actor_type="agent",
                actor_label=self._actor_label(resolved),
                model_snapshot=self._model_snapshot(resolved),
                payload={"lease_id": lease["id"]},
            )

            ticket_summaries = []
            for t in ticket_rows:
                last_dev = conn.execute(
                    """
                    SELECT payload_json, actor_label, created_at FROM events
                    WHERE entity_type = 'ticket' AND entity_id = ? AND event_type = 'dev_submitted'
                    ORDER BY seq DESC LIMIT 1
                    """,
                    (t["id"],),
                ).fetchone()
                last_qa = conn.execute(
                    """
                    SELECT payload_json, actor_label, created_at FROM events
                    WHERE entity_type = 'ticket' AND entity_id = ? AND event_type = 'qa_passed'
                    ORDER BY seq DESC LIMIT 1
                    """,
                    (t["id"],),
                ).fetchone()
                ticket_summaries.append(
                    {
                        "key": t["key"],
                        "title": t["title"],
                        "status": t["status"],
                        "acceptance_criteria": self._get_ticket_criteria(conn, t["id"]),
                        "dev_report": _jloads(last_dev["payload_json"], {}) if last_dev else None,
                        "qa_report": _jloads(last_qa["payload_json"], {}) if last_qa else None,
                    }
                )

            playbook = self._get_effective_playbook(conn, "alignment", project_row["id"])
            return {
                "target": target_payload,
                "lease": lease,
                "playbook": playbook,
                "original_plan": self._serialize_plan(conn, project_row, plan),
                "child_tickets": ticket_summaries,
                "playbooks": {
                    "alignment": playbook,
                    "sizing_rubric": self._get_effective_playbook(conn, "sizing_rubric", project_row["id"]),
                },
            }

    def submit_alignment(
        self,
        *,
        entity_type: Literal["subplan", "plan"],
        entity_ref: str,
        submission: AlignmentSubmissionInput,
        identity: AgentIdentityInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        outcome = submission.outcome.strip().lower()
        if outcome not in ("aligned", "drift"):
            raise ValidationError("Alignment outcome must be 'aligned' or 'drift'.")
        if not submission.summary.strip():
            raise ValidationError("Alignment submission requires a non-empty summary.")
        if outcome == "drift":
            if not submission.drift_findings:
                raise ValidationError("Drift outcome requires drift_findings explaining how reality diverged from the plan.")
            if not submission.reopen_ticket_keys and not submission.remediation_tickets:
                raise ValidationError(
                    "Drift outcome must either reopen affected ticket(s) via reopen_ticket_keys or emit remediation_tickets."
                )

        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            resolved = self._require_resolved_identity(conn, identity)
            self._require_planning_tier(conn, project_row, resolved)

            now = utc_now_iso()
            if entity_type == "subplan":
                sp = self._get_subplan_row(conn, project_row["id"], entity_ref)
                if sp["status"] != SubplanStatus.IN_ALIGNMENT:
                    raise ConflictError(f"Subplan {sp['key']} is not in 'in_alignment' status.")
                if sp["active_lease_id"]:
                    lease = conn.execute("SELECT * FROM leases WHERE id = ?", (sp["active_lease_id"],)).fetchone()
                    if lease and lease["released_at"] is None and lease["agent_session_id"] != resolved.session_id:
                        raise ConflictError("Subplan alignment lease is owned by another session.")
                    conn.execute(
                        "UPDATE leases SET released_at = ?, release_reason = 'completed' WHERE id = ?",
                        (now, sp["active_lease_id"]),
                    )
                plan = conn.execute("SELECT * FROM plans WHERE id = ?", (sp["plan_id"],)).fetchone()
                entity_id = sp["id"]
                default_sp_id = sp["id"]
            elif entity_type == "plan":
                plan = self._get_plan_row(conn, project_row["id"], entity_ref)
                if plan["status"] != PlanStatus.IN_ALIGNMENT:
                    raise ConflictError(f"Plan {plan['key']} is not in 'in_alignment' status.")
                if plan["active_lease_id"]:
                    lease = conn.execute("SELECT * FROM leases WHERE id = ?", (plan["active_lease_id"],)).fetchone()
                    if lease and lease["released_at"] is None and lease["agent_session_id"] != resolved.session_id:
                        raise ConflictError("Plan alignment lease is owned by another session.")
                    conn.execute(
                        "UPDATE leases SET released_at = ?, release_reason = 'completed' WHERE id = ?",
                        (now, plan["active_lease_id"]),
                    )
                sp = None
                entity_id = plan["id"]
                first_sp = conn.execute(
                    "SELECT id FROM subplans WHERE plan_id = ? ORDER BY sort_order ASC LIMIT 1",
                    (plan["id"],),
                ).fetchone()
                default_sp_id = first_sp["id"] if first_sp else None
            else:
                raise ValidationError("entity_type must be 'subplan' or 'plan'.")

            created_remediations: list[dict[str, Any]] = []
            reopened_keys: list[str] = []

            if outcome == "aligned":
                if entity_type == "subplan" and sp is not None:
                    sp_tickets = conn.execute(
                        "SELECT * FROM tickets WHERE subplan_id = ?", (sp["id"],)
                    ).fetchall()
                    for st in sp_tickets:
                        self._require_all_criteria_checked(conn, st, "complete subplan alignment")
                else:
                    pl_tickets = conn.execute(
                        "SELECT * FROM tickets WHERE plan_id = ?", (plan["id"],)
                    ).fetchall()
                    for pt in pl_tickets:
                        self._require_all_criteria_checked(conn, pt, "complete plan alignment")

                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type=entity_type,
                    entity_id=entity_id,
                    event_type="alignment_passed",
                    actor_type="agent",
                    actor_label=self._actor_label(resolved),
                    model_snapshot=self._model_snapshot(resolved),
                    payload=submission.model_dump(),
                )
                if entity_type == "subplan" and sp is not None:
                    conn.execute(
                        "UPDATE subplans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                        (SubplanStatus.DONE, now, sp["id"]),
                    )
                    self._recompute_plan_progress(conn, project_row, plan["id"])
                else:
                    gates = self._effective_plan_gates(project_row, plan)
                    if gates["require_final_approval"]:
                        conn.execute(
                            "UPDATE plans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                            (PlanStatus.AWAITING_FINAL_APPROVAL, now, plan["id"]),
                        )
                    else:
                        conn.execute(
                            "UPDATE plans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                            (PlanStatus.DONE, now, plan["id"]),
                        )
                        conn.execute(
                            "UPDATE subplans SET status = ?, updated_at = ? WHERE plan_id = ?",
                            (SubplanStatus.DONE, now, plan["id"]),
                        )
                        conn.execute(
                            "UPDATE tickets SET status = ?, updated_at = ? WHERE plan_id = ? AND status = ?",
                            (TicketStatus.DONE, now, plan["id"], TicketStatus.QA_PASSED),
                        )
            else:
                # Drift detected -> reopen affected tickets & emit alignment_fix tickets
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type=entity_type,
                    entity_id=entity_id,
                    event_type="alignment_drift",
                    actor_type="agent",
                    actor_label=self._actor_label(resolved),
                    model_snapshot=self._model_snapshot(resolved),
                    payload=submission.model_dump(),
                )
                affected_subplan_ids: set[str] = set()
                if sp is not None:
                    affected_subplan_ids.add(sp["id"])
                for rkey in submission.reopen_ticket_keys:
                    t_row = self._get_ticket_row(conn, project_row["id"], rkey)
                    if t_row["plan_id"] != plan["id"]:
                        raise ValidationError(
                            f"Cannot reopen ticket '{t_row['key']}' during alignment of '{plan['key']}' "
                            "because it belongs to a different plan."
                        )
                    if entity_type == "subplan" and sp is not None and t_row["subplan_id"] != sp["id"]:
                        raise ValidationError(
                            f"Cannot reopen ticket '{t_row['key']}' during subplan '{sp['key']}' alignment "
                            "because it belongs to a different subplan."
                        )
                    conn.execute(
                        "UPDATE tickets SET status = ?, rework_count = rework_count + 1, updated_at = ? WHERE id = ?",
                        (TicketStatus.REWORK, now, t_row["id"]),
                    )
                    reopened_keys.append(t_row["key"])
                    if t_row["subplan_id"]:
                        affected_subplan_ids.add(t_row["subplan_id"])
                    self._record_event(
                        conn,
                        project_id=project_row["id"],
                        entity_type="ticket",
                        entity_id=t_row["id"],
                        event_type="alignment_drift",
                        actor_type="agent",
                        actor_label=self._actor_label(resolved),
                        model_snapshot=self._model_snapshot(resolved),
                        payload={"summary": submission.summary, "drift_findings": submission.drift_findings},
                    )

                ticket_seq = project_row["next_ticket_seq"]
                next_rem_sort = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM tickets WHERE plan_id = ?",
                    (plan["id"],),
                ).fetchone()[0]
                rem_ref_to_id: dict[str, str] = {}
                rem_id_to_key: dict[str, str] = {}
                rem_edges: dict[str, list[str]] = {}
                created_rem_ids: list[str] = []
                for rem_idx, rem in enumerate(submission.remediation_tickets):
                    cleaned_rem_ac = [c.strip() for c in rem.acceptance_criteria if c.strip()]
                    if not cleaned_rem_ac:
                        raise ValidationError(f"Remediation ticket '{rem.title}' requires acceptance_criteria.")
                    tier = self._get_tier_row(conn, rem.tier_code)
                    rem_sp_id = default_sp_id
                    if rem.subplan_ref:
                        rem_sp = self._get_subplan_row(conn, project_row["id"], rem.subplan_ref)
                        if rem_sp["plan_id"] != plan["id"]:
                            raise ValidationError(
                                f"Remediation ticket '{rem.title}' references subplan '{rem_sp['key']}' from a different plan."
                            )
                        rem_sp_id = rem_sp["id"]
                    if rem_sp_id:
                        affected_subplan_ids.add(rem_sp_id)
                    t_id = f"tkt_{uuid.uuid4().hex[:10]}"
                    t_key = f"TKT-{ticket_seq}"
                    ticket_seq += 1
                    r_ref = rem.ref or f"rem_{rem_idx + 1}"
                    if r_ref in rem_ref_to_id:
                        raise ValidationError(f"Duplicate remediation ticket ref '{r_ref}'.")
                    rem_ref_to_id[r_ref] = t_id
                    rem_id_to_key[t_id] = t_key
                    rem_edges[r_ref] = rem.all_precondition_refs()
                    created_rem_ids.append(t_id)
                    conn.execute(
                        """
                        INSERT INTO tickets
                            (id, project_id, plan_id, subplan_id, milestone_id, key, title, description_md,
                             acceptance_criteria_json, file_hints_json, kind, tier_id, initial_tier_id,
                             status, sort_order, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            t_id,
                            project_row["id"],
                            plan["id"],
                            rem_sp_id,
                            draft_milestone_id(conn, plan, rem),
                            t_key,
                            rem.title.strip(),
                            rem.description_md.strip(),
                            _jdumps(cleaned_rem_ac),
                            _jdumps([f.strip() for f in rem.file_hints if f.strip()]),
                            TicketKind.ALIGNMENT_FIX.value,
                            tier["id"],
                            tier["id"],
                            TicketStatus.READY,
                            next_rem_sort + rem_idx,
                            now,
                            now,
                        ),
                    )
                    self._insert_ticket_criteria(conn, t_id, cleaned_rem_ac)

                resolved_rem_edges: dict[str, list[str]] = {}
                for r_ref, blockers in rem_edges.items():
                    tid = rem_ref_to_id[r_ref]
                    dep_ids: list[str] = []
                    for b_ref in blockers:
                        if b_ref in rem_ref_to_id:
                            dep_id = rem_ref_to_id[b_ref]
                        else:
                            existing_t = conn.execute(
                                "SELECT id FROM tickets WHERE project_id = ? AND (id = ? OR UPPER(key) = UPPER(?))",
                                (project_row["id"], b_ref, b_ref),
                            ).fetchone()
                            if not existing_t:
                                raise ValidationError(
                                    f"Remediation ticket '{r_ref}' precondition references unknown ref or ticket '{b_ref}'."
                                )
                            dep_id = existing_t["id"]
                        if dep_id not in dep_ids:
                            dep_ids.append(dep_id)
                    resolved_rem_edges[tid] = dep_ids
                if resolved_rem_edges:
                    self._validate_project_ticket_graph(
                        conn, project_row["id"], resolved_rem_edges, extra_key_map=rem_id_to_key
                    )
                    for tid, dep_ids in resolved_rem_edges.items():
                        for dep_id in dep_ids:
                            conn.execute(
                                "INSERT INTO ticket_dependencies (ticket_id, blocked_by_ticket_id) VALUES (?, ?)",
                                (tid, dep_id),
                            )

                for t_id in created_rem_ids:
                    created_remediations.append(
                        self._serialize_ticket(
                            conn, conn.execute("SELECT * FROM tickets WHERE id = ?", (t_id,)).fetchone()
                        )
                    )
                conn.execute(
                    "UPDATE projects SET next_ticket_seq = ?, updated_at = ? WHERE id = ?",
                    (ticket_seq, now, project_row["id"]),
                )
                for sp_id in affected_subplan_ids:
                    conn.execute(
                        "UPDATE subplans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                        (SubplanStatus.ACTIVE, now, sp_id),
                    )
                conn.execute(
                    "UPDATE plans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                    (PlanStatus.ACTIVE, now, plan["id"]),
                )

            refreshed_plan = conn.execute("SELECT * FROM plans WHERE id = ?", (plan["id"],)).fetchone()
            return {
                "outcome": outcome,
                "plan": self._serialize_plan(conn, project_row, refreshed_plan),
                "reopened_tickets": reopened_keys,
                "remediation_tickets": created_remediations,
            }

    # ------------------------------------------------------------------
    # Leases, Comments & Human Overrides
    # ------------------------------------------------------------------
    def heartbeat_lease(self, lease_id: str, extend_minutes: int | None = None) -> dict[str, Any]:
        with self.db.transaction() as conn:
            lease = conn.execute("SELECT * FROM leases WHERE id = ?", (lease_id,)).fetchone()
            if not lease:
                raise NotFoundError(f"Lease '{lease_id}' not found.")
            if lease["released_at"] is not None:
                raise ConflictError(f"Lease '{lease_id}' is already released ({lease['release_reason']}).")
            project = conn.execute("SELECT * FROM projects WHERE id = ?", (lease["project_id"],)).fetchone()
            ttl = extend_minutes or self._project_config(project).lease_ttl_minutes
            now_dt = datetime.now(UTC)
            now = now_dt.isoformat()
            expires = (now_dt + timedelta(minutes=ttl)).isoformat()
            conn.execute(
                "UPDATE leases SET heartbeat_at = ?, expires_at = ? WHERE id = ?",
                (now, expires, lease_id),
            )
            return self._serialize_lease(conn, lease_id) or {}

    def release_lease(
        self,
        lease_id: str,
        *,
        reason: str = "released",
        actor_type: str = "agent",
        actor_label: str = "Agent",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            lease = conn.execute("SELECT * FROM leases WHERE id = ?", (lease_id,)).fetchone()
            if not lease:
                raise NotFoundError(f"Lease '{lease_id}' not found.")
            if lease["released_at"] is not None:
                return {"released": False, "already_released": True, "lease_id": lease_id}
            now = utc_now_iso()
            conn.execute(
                "UPDATE leases SET released_at = ?, release_reason = ? WHERE id = ?",
                (now, reason, lease_id),
            )
            etype = lease["entity_type"]
            eid = lease["entity_id"]
            if etype == "plan":
                plan = conn.execute("SELECT status FROM plans WHERE id = ?", (eid,)).fetchone()
                if plan:
                    new_st = plan["status"]
                    if plan["status"] == PlanStatus.PLANNING:
                        new_st = PlanStatus.NEEDS_PLAN
                    elif plan["status"] == PlanStatus.IN_ALIGNMENT:
                        new_st = PlanStatus.READY_FOR_ALIGNMENT
                    conn.execute(
                        "UPDATE plans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                        (new_st, now, eid),
                    )
            elif etype == "subplan":
                sp = conn.execute("SELECT status FROM subplans WHERE id = ?", (eid,)).fetchone()
                if sp:
                    new_st = (
                        SubplanStatus.READY_FOR_ALIGNMENT
                        if sp["status"] == SubplanStatus.IN_ALIGNMENT
                        else sp["status"]
                    )
                    conn.execute(
                        "UPDATE subplans SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                        (new_st, now, eid),
                    )
            elif etype == "ticket":
                tkt = conn.execute("SELECT status, rework_count FROM tickets WHERE id = ?", (eid,)).fetchone()
                if tkt:
                    if tkt["status"] == TicketStatus.IN_DEV:
                        new_st = TicketStatus.REWORK if tkt["rework_count"] > 0 else TicketStatus.READY
                    elif tkt["status"] == TicketStatus.IN_QA:
                        new_st = TicketStatus.READY_FOR_QA
                    else:
                        new_st = tkt["status"]
                    conn.execute(
                        "UPDATE tickets SET status = ?, active_lease_id = NULL, updated_at = ? WHERE id = ?",
                        (new_st, now, eid),
                    )
            self._record_event(
                conn,
                project_id=lease["project_id"],
                entity_type=etype,
                entity_id=eid,
                event_type="lease_released",
                actor_type=actor_type,
                actor_label=actor_label,
                payload={"lease_id": lease_id, "reason": reason},
            )
            return {"released": True, "lease_id": lease_id, "entity_type": etype, "entity_id": eid}

    def add_comment(
        self,
        *,
        entity_type: Literal["plan", "subplan", "ticket"],
        entity_ref: str,
        body_md: str,
        project_ref: str | None = None,
        repo_path: str | None = None,
        author_type: str = "human",
        author_label: str = "Human",
        flag_blocked_human: bool = False,
    ) -> dict[str, Any]:
        if not body_md.strip():
            raise ValidationError("Comment body cannot be empty.")
        with self.db.transaction() as conn:
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            if entity_type == "plan":
                entity_id = self._get_plan_row(conn, project_row["id"], entity_ref)["id"]
            elif entity_type == "subplan":
                entity_id = self._get_subplan_row(conn, project_row["id"], entity_ref)["id"]
            elif entity_type == "ticket":
                t_row = self._get_ticket_row(conn, project_row["id"], entity_ref)
                entity_id = t_row["id"]
                if flag_blocked_human:
                    # Legacy shortcut: block the ticket as needing human input, using the comment as reason.
                    self._apply_block(
                        conn,
                        project_row=project_row,
                        ticket=t_row,
                        category=BlockerCategory.HUMAN_INPUT,
                        reason=body_md,
                        recheck_after_minutes=None,
                        actor_type=author_type,
                        actor_label=author_label,
                    )
            else:
                raise ValidationError("entity_type must be 'plan', 'subplan', or 'ticket'.")
            cid = f"cmt_{uuid.uuid4().hex[:10]}"
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO comments (id, project_id, entity_type, entity_id, author_type, author_label, body_md, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, project_row["id"], entity_type, entity_id, author_type, author_label, body_md.strip(), now),
            )
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type=entity_type,
                entity_id=entity_id,
                event_type="comment_added",
                actor_type=author_type,
                actor_label=author_label,
                payload={"comment_id": cid, "preview": body_md.strip()[:140]},
            )
            return dict(conn.execute("SELECT * FROM comments WHERE id = ?", (cid,)).fetchone())

    # ------------------------------------------------------------------
    # Blocked tickets: block, periodic blocker checks, unblock
    # ------------------------------------------------------------------
    def _blocker_actor(
        self,
        conn: sqlite3.Connection,
        ticket: sqlite3.Row,
        identity: AgentIdentityInput | None,
        actor_type: str,
        actor_label: str,
        *,
        require_lease_owner: bool,
    ) -> tuple[str, str, dict[str, Any] | None]:
        if identity is None:
            return actor_type, (actor_label or "").strip() or ("Agent" if actor_type == "agent" else "Human"), None
        resolved = self._require_resolved_identity(conn, identity)
        if require_lease_owner:
            self._require_lease_owner(conn, ticket, resolved)
        return "agent", self._actor_label(resolved), self._model_snapshot(resolved)

    def block_ticket(
        self,
        *,
        ticket_ref: str,
        block: BlockTicketInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
        identity: AgentIdentityInput | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        """Move a ticket to 'blocked' with a category and reason, releasing any active lease.

        Blocking an already blocked ticket updates its category, reason and next check time.
        """
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            eff_type, eff_label, snapshot = self._blocker_actor(
                conn, ticket, identity, actor_type, actor_label, require_lease_owner=True
            )
            event_type = self._apply_block(
                conn,
                project_row=project_row,
                ticket=ticket,
                category=block.category,
                reason=block.reason,
                recheck_after_minutes=block.recheck_after_minutes,
                actor_type=eff_type,
                actor_label=eff_label,
                model_snapshot=snapshot,
            )
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {
                "ticket": self._serialize_ticket(conn, updated),
                "updated_existing_blocker": event_type == "ticket_blocker_updated",
            }

    def check_blocker(
        self,
        *,
        ticket_ref: str,
        check: BlockerCheckInput,
        project_ref: str | None = None,
        repo_path: str | None = None,
        identity: AgentIdentityInput | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        """Record whether a blocked ticket's reason still applies. Resolved blockers return the ticket to its queue."""
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            if ticket["status"] != TicketStatus.BLOCKED:
                raise ConflictError(
                    f"Ticket {ticket['key']} is not blocked (status: '{ticket['status']}').",
                    hint="Refresh the board. Someone may already have unblocked it.",
                )
            eff_type, eff_label, snapshot = self._blocker_actor(
                conn, ticket, identity, actor_type, actor_label, require_lease_owner=False
            )
            note = check.note.strip()
            if check.still_blocked:
                now = utc_now_iso()
                recheck_at = self._recheck_at(project_row, check.recheck_after_minutes)
                conn.execute(
                    """
                    UPDATE tickets
                    SET blocked_last_checked_at = ?, blocked_last_checked_by = ?, blocked_last_check_note = ?,
                        blocked_check_count = blocked_check_count + 1, blocked_recheck_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (now, eff_label, note, recheck_at, now, ticket["id"]),
                )
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    event_type="blocker_checked",
                    actor_type=eff_type,
                    actor_label=eff_label,
                    model_snapshot=snapshot,
                    payload={
                        "still_blocked": True, "note": note, "category": ticket["blocked_category"],
                        "reason": ticket["blocked_reason"], "next_check_at": recheck_at,
                    },
                )
            else:
                self._clear_block(
                    conn,
                    project_row=project_row,
                    ticket=ticket,
                    note=note,
                    actor_type=eff_type,
                    actor_label=eff_label,
                    model_snapshot=snapshot,
                )
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {"ticket": self._serialize_ticket(conn, updated), "unblocked": not check.still_blocked}

    def unblock_ticket(
        self,
        *,
        ticket_ref: str,
        note: str,
        status: str | None = None,
        project_ref: str | None = None,
        repo_path: str | None = None,
        identity: AgentIdentityInput | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        """Clear a blocker. Optionally choose the queue (draft, ready, rework or ready_for_qa) to return to."""
        if not note.strip():
            raise ValidationError("Unblocking requires a note describing what changed.")
        allowed = (TicketStatus.DRAFT, TicketStatus.READY, TicketStatus.REWORK, TicketStatus.READY_FOR_QA)
        if status is not None and status not in allowed:
            raise ValidationError(
                f"Cannot unblock into '{status}'. Use one of: {', '.join(allowed)}, or omit it to resume."
            )
        if status is None:
            return self.check_blocker(
                ticket_ref=ticket_ref,
                check=BlockerCheckInput(still_blocked=False, note=note),
                project_ref=project_ref,
                repo_path=repo_path,
                identity=identity,
                actor_type=actor_type,
                actor_label=actor_label,
            )
        with self.db.transaction() as conn:
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            if ticket["status"] != TicketStatus.BLOCKED:
                raise ConflictError(f"Ticket {ticket['key']} is not blocked (status: '{ticket['status']}').")
            if status == TicketStatus.READY_FOR_QA:
                self._require_all_criteria_checked(conn, ticket, "return to 'ready_for_qa'")
            eff_type, eff_label, snapshot = self._blocker_actor(
                conn, ticket, identity, actor_type, actor_label, require_lease_owner=False
            )
            self._clear_block(
                conn,
                project_row=project_row,
                ticket=ticket,
                note=note,
                actor_type=eff_type,
                actor_label=eff_label,
                target_status=status,
                model_snapshot=snapshot,
            )
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {"ticket": self._serialize_ticket(conn, updated), "unblocked": True}

    def list_blocked(
        self, *, project_ref: str | None = None, repo_path: str | None = None, due_only: bool = False
    ) -> dict[str, Any]:
        """Blocked tickets with reasons and check schedule, for workers and dispatchers that recheck blockers."""
        with self.db.transaction() as conn:
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            items = self._list_blocked(conn, project_row["id"])
            due = [i for i in items if i["blocker"]["recheck_due"]]
            return {
                "project": {"id": project_row["id"], "slug": project_row["slug"], "name": project_row["name"]},
                "blocked": due if due_only else items,
                "total": len(items),
                "due_for_check": len(due),
                "blocked_recheck_minutes": self._project_config(project_row).blocked_recheck_minutes,
            }

    # ------------------------------------------------------------------
    # Acceptance Criteria Checkmarks & Ticket Preconditions
    # ------------------------------------------------------------------
    def check_acceptance_criterion(
        self,
        *,
        ticket_ref: str,
        criterion_ref: str | int,
        checked: bool | None = None,
        evidence_note: str | None = None,
        text: str | None = None,
        project_ref: str | None = None,
        repo_path: str | None = None,
        identity: AgentIdentityInput | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)

            eff_actor_type = actor_type
            eff_actor_label = actor_label
            model_snapshot: dict[str, Any] | None = None
            if identity is not None:
                resolved = self._require_resolved_identity(conn, identity)
                if ticket["status"] not in (TicketStatus.IN_DEV, TicketStatus.IN_QA):
                    raise ConflictError(
                        f"Agent can only check or uncheck acceptance criteria while ticket {ticket['key']} "
                        f"is 'in_dev' or 'in_qa' (current status: '{ticket['status']}').",
                        hint="Claim the ticket for Dev or QA first.",
                    )
                if ticket["active_lease_id"]:
                    lease = conn.execute(
                        "SELECT * FROM leases WHERE id = ?", (ticket["active_lease_id"],)
                    ).fetchone()
                    if lease and lease["released_at"] is None and lease["agent_session_id"] != resolved.session_id:
                        raise ConflictError(
                            f"Ticket {ticket['key']} is leased by session '{lease['agent_session_id']}', not '{resolved.session_id}'."
                        )
                eff_actor_type = "agent"
                eff_actor_label = self._actor_label(resolved)
                model_snapshot = self._model_snapshot(resolved)

            row, index = self._resolve_criterion_row(conn, ticket["id"], criterion_ref)
            now = utc_now_iso()

            if text is not None:
                clean_text = text.strip()
                if not clean_text:
                    raise ValidationError("Acceptance criterion text cannot be empty.")
                if clean_text != row["text"]:
                    conn.execute(
                        "UPDATE ticket_acceptance_criteria SET text = ? WHERE id = ?",
                        (clean_text, row["id"]),
                    )
                    self._sync_ticket_criteria_json(conn, ticket["id"])
                    conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, ticket["id"]))
                    self._record_event(
                        conn,
                        project_id=project_row["id"],
                        entity_type="ticket",
                        entity_id=ticket["id"],
                        event_type="acceptance_criterion_updated",
                        actor_type=eff_actor_type,
                        actor_label=eff_actor_label,
                        model_snapshot=model_snapshot,
                        payload={"criterion_id": row["id"], "index": index, "from": row["text"], "to": clean_text},
                    )

            target_checked = bool(row["checked"]) if checked is None else checked
            if checked is not None or evidence_note is not None:
                criterion = self._apply_criterion_check(
                    conn,
                    project_id=project_row["id"],
                    ticket_row=ticket,
                    criterion_ref=row["id"],
                    checked=target_checked,
                    evidence_note=evidence_note,
                    actor_type=eff_actor_type,
                    actor_label=eff_actor_label,
                    model_snapshot=model_snapshot,
                )
            else:
                criteria_all = self._get_ticket_criteria(conn, ticket["id"])
                criterion = next(c for c in criteria_all if c["id"] == row["id"])

            updated_ticket = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {
                "ticket": self._serialize_ticket(conn, updated_ticket),
                "criterion": criterion,
            }

    def add_acceptance_criterion(
        self,
        *,
        ticket_ref: str,
        text: str,
        project_ref: str | None = None,
        repo_path: str | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        clean = text.strip()
        if not clean:
            raise ValidationError("Acceptance criterion text cannot be empty.")
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM ticket_acceptance_criteria WHERE ticket_id = ?",
                (ticket["id"],),
            ).fetchone()[0]
            cid = f"ac_{uuid.uuid4().hex[:10]}"
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO ticket_acceptance_criteria
                    (id, ticket_id, sort_order, text, checked, evidence_note)
                VALUES (?, ?, ?, ?, 0, '')
                """,
                (cid, ticket["id"], max_order + 1, clean),
            )
            self._sync_ticket_criteria_json(conn, ticket["id"])
            conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, ticket["id"]))
            criteria_all = self._get_ticket_criteria(conn, ticket["id"])
            created = next(c for c in criteria_all if c["id"] == cid)
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="ticket",
                entity_id=ticket["id"],
                event_type="acceptance_criterion_added",
                actor_type=actor_type,
                actor_label=actor_label,
                payload={"criterion_id": cid, "index": created["index"], "text": clean},
            )
            updated_ticket = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {
                "ticket": self._serialize_ticket(conn, updated_ticket),
                "criterion": created,
            }

    def delete_acceptance_criterion(
        self,
        *,
        ticket_ref: str,
        criterion_ref: str | int,
        project_ref: str | None = None,
        repo_path: str | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            total = conn.execute(
                "SELECT COUNT(*) FROM ticket_acceptance_criteria WHERE ticket_id = ?",
                (ticket["id"],),
            ).fetchone()[0]
            if total <= 1:
                raise ValidationError("A ticket must keep at least one acceptance criterion.")
            row, index = self._resolve_criterion_row(conn, ticket["id"], criterion_ref)
            now = utc_now_iso()
            conn.execute("DELETE FROM ticket_acceptance_criteria WHERE id = ?", (row["id"],))
            remaining = conn.execute(
                "SELECT id FROM ticket_acceptance_criteria WHERE ticket_id = ? ORDER BY sort_order ASC, id ASC",
                (ticket["id"],),
            ).fetchall()
            for new_idx, rem in enumerate(remaining):
                conn.execute(
                    "UPDATE ticket_acceptance_criteria SET sort_order = ? WHERE id = ?",
                    (new_idx, rem["id"]),
                )
            self._sync_ticket_criteria_json(conn, ticket["id"])
            conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, ticket["id"]))
            self._record_event(
                conn,
                project_id=project_row["id"],
                entity_type="ticket",
                entity_id=ticket["id"],
                event_type="acceptance_criterion_removed",
                actor_type=actor_type,
                actor_label=actor_label,
                payload={"criterion_id": row["id"], "index": index, "text": row["text"]},
            )
            updated_ticket = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {
                "ticket": self._serialize_ticket(conn, updated_ticket),
                "deleted_id": row["id"],
            }

    def set_ticket_preconditions(
        self,
        *,
        ticket_ref: str,
        precondition_refs: list[str],
        project_ref: str | None = None,
        repo_path: str | None = None,
        actor_type: str = "human",
        actor_label: str = "Human",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._resolve_project_row(conn, repo_path=repo_path, project_ref=project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)

            old_pre = self._ticket_preconditions(conn, ticket)
            old_keys = [p["key"] for p in old_pre]

            new_ids: list[str] = []
            new_keys: list[str] = []
            for raw_ref in precondition_refs:
                ref = raw_ref.strip()
                if not ref:
                    continue
                dep = self._get_ticket_row(conn, project_row["id"], ref)
                if dep["id"] == ticket["id"]:
                    raise ValidationError(f"Ticket {ticket['key']} cannot be a precondition of itself.")
                if dep["id"] not in new_ids:
                    new_ids.append(dep["id"])
                    new_keys.append(dep["key"])

            self._validate_project_ticket_graph(conn, project_row["id"], {ticket["id"]: new_ids})

            now = utc_now_iso()
            conn.execute("DELETE FROM ticket_dependencies WHERE ticket_id = ?", (ticket["id"],))
            for dep_id in new_ids:
                conn.execute(
                    "INSERT INTO ticket_dependencies (ticket_id, blocked_by_ticket_id) VALUES (?, ?)",
                    (ticket["id"], dep_id),
                )
            conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, ticket["id"]))
            added = [k for k in new_keys if k not in old_keys]
            removed = [k for k in old_keys if k not in new_keys]
            if added or removed:
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    event_type="ticket_preconditions_updated",
                    actor_type=actor_type,
                    actor_label=actor_label,
                    payload={"added": added, "removed": removed, "preconditions": new_keys},
                )
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return {"ticket": self._serialize_ticket(conn, updated)}

    def human_update_ticket(
        self,
        *,
        project_ref: str,
        ticket_ref: str,
        status: str | None = None,
        tier_code: str | None = None,
        title: str | None = None,
        description_md: str | None = None,
        acceptance_criteria: list[str] | None = None,
        precondition_refs: list[str] | None = None,
        milestone_ref: str | None | EllipsisType = ...,
        actor_label: str = "Human",
        blocked_reason: str | None = None,
        blocked_category: str | None = None,
        recheck_after_minutes: int | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._get_project_row(conn, project_ref)
            ticket = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            now = utc_now_iso()
            changes: dict[str, Any] = {}
            blocking = status == TicketStatus.BLOCKED or (status is None and ticket["status"] == TicketStatus.BLOCKED)
            if (blocked_reason is not None or blocked_category is not None) and not blocking:
                raise ValidationError(
                    "blocked_reason and blocked_category only apply to blocked tickets.",
                    hint="Send \"status\": \"blocked\" together with blocked_reason.",
                )

            # Omission preserves membership. Explicit null sends the ticket back to the backlog.
            new_milestone_id = ticket["milestone_id"]
            if milestone_ref is not ...:
                new_milestone_id = milestone_id(conn, project_row["id"], milestone_ref)
                if new_milestone_id != ticket["milestone_id"]:
                    changes["milestone_id"] = {"from": ticket["milestone_id"], "to": new_milestone_id}

            # Update preconditions first so status validation reflects latest dependency graph
            if precondition_refs is not None:
                old_keys = [p["key"] for p in self._ticket_preconditions(conn, ticket)]
                new_ids: list[str] = []
                new_keys: list[str] = []
                for raw_ref in precondition_refs:
                    ref = raw_ref.strip()
                    if not ref:
                        continue
                    dep = self._get_ticket_row(conn, project_row["id"], ref)
                    if dep["id"] == ticket["id"]:
                        raise ValidationError(f"Ticket {ticket['key']} cannot be a precondition of itself.")
                    if dep["id"] not in new_ids:
                        new_ids.append(dep["id"])
                        new_keys.append(dep["key"])
                self._validate_project_ticket_graph(conn, project_row["id"], {ticket["id"]: new_ids})
                conn.execute("DELETE FROM ticket_dependencies WHERE ticket_id = ?", (ticket["id"],))
                for dep_id in new_ids:
                    conn.execute(
                        "INSERT INTO ticket_dependencies (ticket_id, blocked_by_ticket_id) VALUES (?, ?)",
                        (ticket["id"], dep_id),
                    )
                if new_keys != old_keys:
                    changes["preconditions"] = {"from": old_keys, "to": new_keys}

            # Reconcile acceptance criteria list if provided (preserving checkmarks on matching text)
            if acceptance_criteria is not None:
                cleaned_ac = [c.strip() for c in acceptance_criteria if c.strip()]
                if not cleaned_ac:
                    raise ValidationError("Ticket must include at least one acceptance criterion.")
                existing_rows = conn.execute(
                    "SELECT * FROM ticket_acceptance_criteria WHERE ticket_id = ? ORDER BY sort_order ASC, id ASC",
                    (ticket["id"],),
                ).fetchall()
                existing_by_text: dict[str, list[sqlite3.Row]] = {}
                for er in existing_rows:
                    existing_by_text.setdefault(er["text"], []).append(er)
                conn.execute("DELETE FROM ticket_acceptance_criteria WHERE ticket_id = ?", (ticket["id"],))
                for idx, txt in enumerate(cleaned_ac):
                    pool = existing_by_text.get(txt)
                    matched = pool.pop(0) if pool else None
                    if matched is not None:
                        conn.execute(
                            """
                            INSERT INTO ticket_acceptance_criteria
                                (id, ticket_id, sort_order, text, checked, checked_at,
                                 checked_by_type, checked_by_label, evidence_note)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                matched["id"],
                                ticket["id"],
                                idx,
                                txt,
                                matched["checked"],
                                matched["checked_at"],
                                matched["checked_by_type"],
                                matched["checked_by_label"],
                                matched["evidence_note"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO ticket_acceptance_criteria
                                (id, ticket_id, sort_order, text, checked, evidence_note)
                            VALUES (?, ?, ?, ?, 0, '')
                            """,
                            (f"ac_{uuid.uuid4().hex[:10]}", ticket["id"], idx, txt),
                        )
                new_ac = _jdumps(cleaned_ac)
                changes["acceptance_criteria_count"] = len(cleaned_ac)
            else:
                new_ac = ticket["acceptance_criteria_json"]

            new_status = ticket["status"]
            if status is not None:
                try:
                    new_status = TicketStatus(status).value
                except ValueError as exc:
                    raise ValidationError(f"Invalid ticket status '{status}'.") from exc
                if new_status != ticket["status"]:
                    if new_status in (
                        TicketStatus.IN_DEV,
                        TicketStatus.READY_FOR_QA,
                        TicketStatus.IN_QA,
                        TicketStatus.QA_PASSED,
                        TicketStatus.DONE,
                    ) and ticket["status"] in (
                        TicketStatus.DRAFT,
                        TicketStatus.READY,
                        TicketStatus.REWORK,
                        TicketStatus.BLOCKED,
                    ):
                        blockers = self._ticket_blockers(conn, ticket)
                        if blockers:
                            b_list = ", ".join(f"{b['key']} ({b['status']})" for b in blockers)
                            raise ConflictError(
                                f"Ticket {ticket['key']} cannot start development until preconditions are done: {b_list}.",
                                hint="Finish the precondition ticket(s) (or remove them as preconditions) first.",
                                details={"blockers": blockers},
                            )
                    if new_status in (TicketStatus.READY_FOR_QA, TicketStatus.QA_PASSED, TicketStatus.DONE):
                        self._require_all_criteria_checked(conn, ticket, f"move to '{new_status}'")
                    if new_status == TicketStatus.BLOCKED and not (blocked_reason or "").strip():
                        raise ValidationError(
                            f"Moving {ticket['key']} to 'blocked' requires blocked_reason.",
                            hint="Explain what prevents progress, e.g. the image generation budget is exhausted.",
                        )
                    changes["status"] = {"from": ticket["status"], "to": new_status}
                    if ticket["active_lease_id"]:
                        conn.execute(
                            "UPDATE leases SET released_at = ?, release_reason = 'human_override' WHERE id = ?",
                            (now, ticket["active_lease_id"]),
                        )

            new_tier_id = ticket["tier_id"]
            new_tier_rework = ticket["tier_rework_count"]
            if tier_code is not None:
                tier = self._get_tier_row(conn, tier_code)
                if tier["id"] != ticket["tier_id"]:
                    old_tier = conn.execute(
                        "SELECT code FROM capability_tiers WHERE id = ?", (ticket["tier_id"],)
                    ).fetchone()
                    changes["tier"] = {"from": old_tier["code"], "to": tier["code"]}
                    new_tier_id = tier["id"]
                    new_tier_rework = 0

            if title is not None:
                new_title = title.strip()
                if not new_title:
                    raise ValidationError("Ticket title cannot be empty.")
                if new_title != ticket["title"]:
                    changes["title"] = {"from": ticket["title"], "to": new_title}
            else:
                new_title = ticket["title"]

            if description_md is not None:
                new_desc = description_md.strip()
                if new_desc != ticket["description_md"]:
                    changes["description_md"] = True
            else:
                new_desc = ticket["description_md"]
            new_lease_id: str | None = ticket["active_lease_id"]
            if "status" in changes:
                if new_status in (TicketStatus.IN_DEV, TicketStatus.IN_QA):
                    created_lease = self._create_lease(
                        conn,
                        project_row=project_row,
                        entity_type="ticket",
                        entity_id=ticket["id"],
                        stage="dev" if new_status == TicketStatus.IN_DEV else "qa",
                        resolved=None,
                        worker_label=actor_label,
                        manual_lock=True,
                        harness="web-ui",
                    )
                    new_lease_id = created_lease["id"]
                else:
                    new_lease_id = None

            # Entering, editing or leaving 'blocked' keeps the blocker metadata and audit events consistent.
            if blocking and ("status" in changes or blocked_reason is not None or blocked_category is not None):
                self._apply_block(
                    conn,
                    project_row=project_row,
                    ticket=ticket,
                    category=blocked_category or ticket["blocked_category"] or BlockerCategory.OTHER,
                    reason=blocked_reason if blocked_reason is not None else (ticket["blocked_reason"] or ""),
                    recheck_after_minutes=recheck_after_minutes,
                    actor_type="human",
                    actor_label=actor_label,
                )
            elif ticket["status"] == TicketStatus.BLOCKED and "status" in changes:
                self._clear_block(
                    conn,
                    project_row=project_row,
                    ticket=ticket,
                    note=f"Moved to '{new_status}' by {actor_label}.",
                    actor_type="human",
                    actor_label=actor_label,
                    target_status=new_status,
                )

            conn.execute(
                """
                UPDATE tickets
                SET status = ?, tier_id = ?, tier_rework_count = ?, title = ?, description_md = ?,
                    acceptance_criteria_json = ?, active_lease_id = ?, milestone_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_status, new_tier_id, new_tier_rework, new_title, new_desc, new_ac, new_lease_id,
                 new_milestone_id, now, ticket["id"]),
            )
            if changes:
                self._record_event(
                    conn,
                    project_id=project_row["id"],
                    entity_type="ticket",
                    entity_id=ticket["id"],
                    event_type="human_updated_ticket",
                    actor_type="human",
                    actor_label=actor_label,
                    payload=changes,
                )
            if status is not None and new_status in (TicketStatus.QA_PASSED, TicketStatus.DONE):
                self._recompute_plan_progress(conn, project_row, ticket["plan_id"])
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket["id"],)).fetchone()
            return self._serialize_ticket(conn, updated)

    # ------------------------------------------------------------------
    # Board & Detail Views + Live Event Feed (SSE)
    # ------------------------------------------------------------------
    def get_board(self, project_ref: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._get_project_row(conn, project_ref)
            plan_rows = conn.execute(
                "SELECT * FROM plans WHERE project_id = ? AND status != ? ORDER BY created_at DESC",
                (project_row["id"], PlanStatus.ARCHIVED),
            ).fetchall()
            plans = [self._serialize_plan(conn, project_row, p) for p in plan_rows]
            ticket_rows = conn.execute(
                "SELECT * FROM tickets WHERE project_id = ? ORDER BY sort_order ASC, created_at ASC",
                (project_row["id"],),
            ).fetchall()
            project_plan = serialize_project_plan(conn, project_row)
            milestones = {m["id"]: m for m in project_plan["milestones"]}
            tickets = [self._serialize_ticket(conn, t, milestones=milestones) for t in ticket_rows]
            latest_seq = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM events WHERE project_id = ?", (project_row["id"],)
            ).fetchone()[0]
            tiers = [dict(r) for r in conn.execute("SELECT * FROM capability_tiers ORDER BY rank ASC").fetchall()]
            unmapped_count = conn.execute(
                "SELECT COUNT(*) FROM unmapped_sightings WHERE resolved = 0"
            ).fetchone()[0]
            return {
                "project": self._serialize_project(project_row),
                "project_plan": project_plan,
                "plans": plans,
                "tickets": tickets,
                "tiers": tiers,
                "unmapped_sighting_count": unmapped_count,
                "latest_event_seq": latest_seq,
            }

    def get_ticket_detail(self, project_ref: str, ticket_ref: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._get_project_row(conn, project_ref)
            t_row = self._get_ticket_row(conn, project_row["id"], ticket_ref)
            ticket = self._serialize_ticket(conn, t_row)
            plan_row = conn.execute("SELECT * FROM plans WHERE id = ?", (t_row["plan_id"],)).fetchone()
            subplan_row = (
                conn.execute("SELECT * FROM subplans WHERE id = ?", (t_row["subplan_id"],)).fetchone()
                if t_row["subplan_id"]
                else None
            )
            blocking = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT t.id, t.key, t.title, t.status, p.key AS plan_key
                    FROM ticket_dependencies d
                    JOIN tickets t ON t.id = d.ticket_id
                    LEFT JOIN plans p ON p.id = t.plan_id
                    WHERE d.blocked_by_ticket_id = ?
                    ORDER BY t.created_at ASC, t.key ASC
                    """,
                    (t_row["id"],),
                ).fetchall()
            ]
            events = [
                {
                    "id": r["id"],
                    "seq": r["seq"],
                    "event_type": r["event_type"],
                    "actor_type": r["actor_type"],
                    "actor_label": r["actor_label"],
                    "model_snapshot": _jloads(r["model_snapshot_json"], {}),
                    "payload": _jloads(r["payload_json"], {}),
                    "created_at": r["created_at"],
                }
                for r in conn.execute(
                    "SELECT * FROM events WHERE entity_type = 'ticket' AND entity_id = ? ORDER BY seq DESC",
                    (t_row["id"],),
                ).fetchall()
            ]
            comments = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM comments WHERE entity_type = 'ticket' AND entity_id = ? ORDER BY created_at ASC",
                    (t_row["id"],),
                ).fetchall()
            ]
            return {
                "ticket": ticket,
                "plan": self._serialize_plan(conn, project_row, plan_row),
                "subplan": dict(subplan_row) if subplan_row else None,
                "blocking_tickets": blocking,
                "events": events,
                "comments": comments,
            }

    def get_plan_detail(self, project_ref: str, plan_ref: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._expire_stale_leases(conn)
            project_row = self._get_project_row(conn, project_ref)
            p_row = self._get_plan_row(conn, project_row["id"], plan_ref)
            plan = self._serialize_plan(conn, project_row, p_row)
            tickets = [
                self._serialize_ticket(conn, t)
                for t in conn.execute(
                    "SELECT * FROM tickets WHERE plan_id = ? ORDER BY sort_order ASC, created_at ASC",
                    (p_row["id"],),
                ).fetchall()
            ]
            events = [
                {
                    "id": r["id"],
                    "seq": r["seq"],
                    "entity_type": r["entity_type"],
                    "event_type": r["event_type"],
                    "actor_type": r["actor_type"],
                    "actor_label": r["actor_label"],
                    "model_snapshot": _jloads(r["model_snapshot_json"], {}),
                    "payload": _jloads(r["payload_json"], {}),
                    "created_at": r["created_at"],
                }
                for r in conn.execute(
                    """
                    SELECT * FROM events
                    WHERE (entity_type = 'plan' AND entity_id = ?)
                       OR (entity_type = 'subplan' AND entity_id IN (SELECT id FROM subplans WHERE plan_id = ?))
                    ORDER BY seq DESC
                    """,
                    (p_row["id"], p_row["id"]),
                ).fetchall()
            ]
            comments = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM comments WHERE entity_type = 'plan' AND entity_id = ? ORDER BY created_at ASC",
                    (p_row["id"],),
                ).fetchall()
            ]
            return {"plan": plan, "tickets": tickets, "events": events, "comments": comments}

    def get_latest_event_seq(self, project_ref: str | None = None) -> int:
        with self.db.read() as conn:
            if project_ref:
                proj = self._get_project_row(conn, project_ref)
                row = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM events WHERE project_id = ?", (proj["id"],)
                ).fetchone()
            else:
                row = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
            return int(row[0])

    def list_events_since(self, since_seq: int, project_ref: str | None = None) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            if project_ref:
                proj = self._get_project_row(conn, project_ref)
                rows = conn.execute(
                    "SELECT * FROM events WHERE project_id = ? AND seq > ? ORDER BY seq ASC LIMIT 100",
                    (proj["id"], since_seq),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events WHERE seq > ? ORDER BY seq ASC LIMIT 100",
                    (since_seq,),
                ).fetchall()
            return [
                {
                    "seq": r["seq"],
                    "id": r["id"],
                    "project_id": r["project_id"],
                    "entity_type": r["entity_type"],
                    "entity_id": r["entity_id"],
                    "event_type": r["event_type"],
                    "actor_type": r["actor_type"],
                    "actor_label": r["actor_label"],
                    "payload": _jloads(r["payload_json"], {}),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def expire_stale_leases_if_due(self, project_ref: str | None = None) -> int:
        now = utc_now_iso()
        with self.db.read() as conn:
            if project_ref:
                proj = self._get_project_row(conn, project_ref)
                due = conn.execute(
                    """
                    SELECT 1 FROM leases
                    WHERE project_id = ? AND released_at IS NULL AND manual_lock = 0 AND expires_at < ?
                    LIMIT 1
                    """,
                    (proj["id"], now),
                ).fetchone()
            else:
                due = conn.execute(
                    """
                    SELECT 1 FROM leases
                    WHERE released_at IS NULL AND manual_lock = 0 AND expires_at < ?
                    LIMIT 1
                    """,
                    (now,),
                ).fetchone()
        if not due:
            return 0
        with self.db.transaction() as conn:
            return self._expire_stale_leases(conn)
