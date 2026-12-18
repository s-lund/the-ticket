"""Concurrency and lease recovery tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from the_ticket.core.db import Database
from the_ticket.core.models import (
    AgentIdentityInput,
    ConflictError,
    DevSubmissionInput,
    PlanSubmissionInput,
    TicketDraftInput,
)
from the_ticket.core.service import TicketHubService


def test_atomic_claim_prevents_double_claim_under_concurrency(db_path: Path, sample_repo: Path) -> None:
    svc = TicketHubService(Database(db_path))
    proj = svc.create_project(name="Race Test", repo_path=str(sample_repo))
    plan = svc.create_plan(project_ref=proj["slug"], title="Concurrent Plan")
    planner = AgentIdentityInput(model="gemini-4-neon", effort="xhigh", session_id="p1")
    svc.claim_planning(plan_ref=plan["key"], project_ref=proj["slug"], identity=planner)
    sub = svc.submit_plan(
        plan_ref=plan["key"],
        project_ref=proj["slug"],
        identity=planner,
        submission=PlanSubmissionInput(
            spec_md="Single ticket race",
            tickets=[TicketDraftInput(title="Hot ticket", acceptance_criteria=["Works"], tier_code="T2")],
        ),
    )
    t_key = sub["tickets"][0]["key"]

    def attempt(idx: int) -> str:
        worker_svc = TicketHubService(Database(db_path))
        try:
            worker_svc.claim_ticket(
                ticket_ref=t_key,
                stage="dev",
                project_ref=proj["slug"],
                identity=AgentIdentityInput(model="claude-sonnet-4-6", effort="medium", session_id=f"w-{idx}"),
            )
            return "claimed"
        except ConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(8)))

    assert results.count("claimed") == 1
    assert results.count("conflict") == 7


def test_expired_lease_automatically_returns_ticket_to_queue(
    service: TicketHubService, project: dict
) -> None:
    plan = service.create_plan(project_ref=project["slug"], title="Lease Plan")
    planner = AgentIdentityInput(model="gemini-4-neon", effort="xhigh", session_id="p1")
    service.claim_planning(plan_ref=plan["key"], project_ref=project["slug"], identity=planner)
    sub = service.submit_plan(
        plan_ref=plan["key"],
        project_ref=project["slug"],
        identity=planner,
        submission=PlanSubmissionInput(
            spec_md="Spec",
            tickets=[TicketDraftInput(title="Recoverable ticket", acceptance_criteria=["Done"], tier_code="T2")],
        ),
    )
    t_key = sub["tickets"][0]["key"]
    claimed = service.claim_ticket(
        ticket_ref=t_key,
        stage="dev",
        project_ref=project["slug"],
        identity=AgentIdentityInput(model="claude-sonnet-4-6", effort="medium", session_id="crashed-agent"),
    )
    lease_id = claimed["lease"]["id"]

    # Backdate expires_at to simulate a crashed session
    past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    with service.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = ? WHERE id = ?", (past, lease_id))

    # A fresh agent can now prime and claim the recovered ticket immediately
    fresh = AgentIdentityInput(model="gpt-5.3-codex", effort="medium", session_id="fresh-agent")
    primed = service.prime(project_ref=project["slug"], identity=fresh)
    assert len(primed["queues"]["dev"]) == 1
    assert primed["queues"]["dev"][0]["key"] == t_key

    reclaimed = service.claim_ticket(ticket_ref=t_key, stage="dev", project_ref=project["slug"], identity=fresh)
    assert reclaimed["lease"]["agent_session_id"] == "fresh-agent"


def test_manual_work_lock_prevents_parallel_model_pickup_and_does_not_auto_expire(
    service: TicketHubService, project: dict
) -> None:
    plan = service.create_plan(project_ref=project["slug"], title="Work Lock Plan")
    t1 = service.create_ticket(
        project_ref=project["slug"],
        plan_ref=plan["key"],
        draft=TicketDraftInput(title="Core lock target", acceptance_criteria=["Works"], tier_code="T2"),
    )

    # Mark ticket as being worked on manually (e.g. from UI or interactive session)
    started = service.start_work(
        project_ref=project["slug"],
        ticket_ref=t1["key"],
        worker_label="Gemini 4 Neon (interactive)",
        branch_or_worktree="feat/core-lock",
        manual_lock=True,
    )
    assert started["ticket"]["status"] == "in_dev"
    assert started["ticket"]["is_being_worked_on"] is True
    assert started["ticket"]["worked_on_by"] == "Gemini 4 Neon (interactive)"
    assert started["lease"]["manual_lock"] is True

    # Backdate expires_at in DB: manual lock MUST NOT auto-expire!
    past = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    with service.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = ? WHERE id = ?", (past, started["lease"]["id"]))

    # Another model priming sees it under in_progress, NOT in queues["dev"]
    other_model = AgentIdentityInput(model="claude-sonnet-4-6", effort="medium", session_id="parallel-model-2")
    primed = service.prime(project_ref=project["slug"], identity=other_model)
    assert primed["queues"]["dev"] == []
    assert len(primed["in_progress"]) == 1
    assert primed["in_progress"][0]["key"] == t1["key"]
    assert primed["in_progress"][0]["worked_on_by"] == "Gemini 4 Neon (interactive)"
    assert primed["in_progress"][0]["manual_lock"] is True

    # Parallel model cannot claim, check criteria, submit dev, or stop another worker's lock
    with pytest.raises(ConflictError, match="already being worked on by Gemini 4 Neon"):
        service.claim_ticket(ticket_ref=t1["key"], stage="dev", project_ref=project["slug"], identity=other_model)
    with pytest.raises(ConflictError, match="Gemini 4 Neon"):
        service.submit_dev(
            ticket_ref=t1["key"],
            project_ref=project["slug"],
            identity=other_model,
            submission=DevSubmissionInput(summary="Hijack", tests_run=["pytest"], checked_criteria=[1]),
        )
    with pytest.raises(ConflictError, match="locked by Gemini 4 Neon"):
        service.stop_work(ticket_ref=t1["key"], project_ref=project["slug"], identity=other_model)

    # Second manual start_work also rejected with ConflictError
    with pytest.raises(ConflictError, match="already being worked on"):
        service.start_work(project_ref=project["slug"], ticket_ref=t1["key"], worker_label="Someone Else")

    # Explicitly stopping work unlocks the ticket and puts it back in ready queue for other models!
    stopped = service.stop_work(project_ref=project["slug"], ticket_ref=t1["key"], reason="hand_off")
    assert stopped["stopped"] is True
    assert stopped["ticket"]["status"] == "ready"
    assert stopped["ticket"]["is_being_worked_on"] is False
    assert stopped["ticket"]["active_lease"] is None

    # Now the other model can pick it up cleanly
    claimed = service.claim_ticket(ticket_ref=t1["key"], stage="dev", project_ref=project["slug"], identity=other_model)
    assert claimed["ticket"]["status"] == "in_dev"
    assert claimed["ticket"]["is_being_worked_on"] is True

