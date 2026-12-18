"""Dedicated tests for ticket preconditions and acceptance criteria checkmarks."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from the_ticket.core.db import Database
from the_ticket.core.models import (
    AgentIdentityInput,
    AlignmentSubmissionInput,
    ConflictError,
    CriterionCheckInput,
    DevSubmissionInput,
    PlanGateOverrides,
    PlanSubmissionInput,
    QaSubmissionInput,
    TicketDraftInput,
    ValidationError,
)
from the_ticket.core.service import TicketHubService


def _planner(session: str = "planner-1") -> AgentIdentityInput:
    return AgentIdentityInput(model="gemini-4-neon", effort="xhigh", session_id=session)


def _dev_t2(session: str = "dev-t2-1") -> AgentIdentityInput:
    return AgentIdentityInput(model="claude-sonnet-4-6", effort="medium", session_id=session)


def _qa_t2(session: str = "qa-t2-1") -> AgentIdentityInput:
    return AgentIdentityInput(model="gpt-5.3-codex", effort="medium", session_id=session)


def test_preconditions_block_dev_until_finished_and_unlock_across_plans(
    service: TicketHubService, project: dict, sample_repo: Path
) -> None:
    # Plan 1 with two tickets: TKT-2 requires TKT-1 (via precondition_refs)
    p1 = service.create_plan(repo_path=str(sample_repo), title="Auth Foundation")
    service.claim_planning(plan_ref=p1["key"], repo_path=str(sample_repo), identity=_planner("p1"))
    sub1 = service.submit_plan(
        plan_ref=p1["key"],
        repo_path=str(sample_repo),
        identity=_planner("p1"),
        submission=PlanSubmissionInput(
            spec_md="Build token service then middleware.",
            tickets=[
                TicketDraftInput(
                    ref="token",
                    title="Token signer",
                    acceptance_criteria=["Signs JWT", "Verifies expiry"],
                    tier_code="T2",
                ),
                TicketDraftInput(
                    ref="middleware",
                    title="Auth middleware",
                    acceptance_criteria=["Rejects invalid token"],
                    tier_code="T2",
                    precondition_refs=["token"],
                ),
            ],
        ),
    )
    t1, t2 = sub1["tickets"]
    assert t1["preconditions"] == []
    assert t2["is_blocked"] is True
    assert t2["unmet_preconditions_count"] == 1
    assert t2["preconditions"][0]["key"] == t1["key"]
    assert t2["preconditions"][0]["satisfied"] is False

    # Plan 2 creates TKT-3 whose precondition is existing TKT-2 from Plan 1!
    p2 = service.create_plan(repo_path=str(sample_repo), title="Admin Endpoints")
    service.claim_planning(plan_ref=p2["key"], repo_path=str(sample_repo), identity=_planner("p2"))
    sub2 = service.submit_plan(
        plan_ref=p2["key"],
        repo_path=str(sample_repo),
        identity=_planner("p2"),
        submission=PlanSubmissionInput(
            spec_md="Add admin route gated by auth middleware.",
            tickets=[
                TicketDraftInput(
                    ref="admin",
                    title="Admin stats endpoint",
                    acceptance_criteria=["Requires admin role"],
                    tier_code="T2",
                    precondition_refs=[t2["key"]],
                ),
            ],
        ),
    )
    t3 = sub2["tickets"][0]
    assert t3["is_blocked"] is True
    assert t3["preconditions"][0]["key"] == t2["key"]
    assert t3["preconditions"][0]["plan_key"] == p1["key"]

    # Prime/list_work only exposes unblocked TKT-1 to Dev
    work = service.list_work(repo_path=str(sample_repo), identity=_dev_t2("d1"))
    assert [t["key"] for t in work["queues"]["dev"]] == [t1["key"]]

    # Direct Dev claim AND human drag to in_dev/done are blocked for TKT-2
    with pytest.raises(ConflictError, match="preconditions"):
        service.claim_ticket(ticket_ref=t2["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t2("d1"))
    with pytest.raises(ConflictError, match="preconditions"):
        service.human_update_ticket(project_ref=project["slug"], ticket_ref=t2["key"], status="in_dev")

    # Complete TKT-1 (Dev + check all criteria + QA pass) -> unblocks TKT-2, keeps TKT-3 blocked!
    service.claim_ticket(ticket_ref=t1["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t2("d1"))
    service.submit_dev(
        ticket_ref=t1["key"],
        repo_path=str(sample_repo),
        identity=_dev_t2("d1"),
        submission=DevSubmissionInput(
            summary="Built JWT signer",
            tests_run=["pytest test_jwt.py"],
            checked_criteria=[
                CriterionCheckInput(criterion=1, evidence_note="test_sign passed"),
                CriterionCheckInput(criterion=2, evidence_note="test_expiry passed"),
            ],
        ),
    )
    service.claim_ticket(ticket_ref=t1["key"], stage="qa", repo_path=str(sample_repo), identity=_qa_t2("q1"))
    service.submit_qa(
        ticket_ref=t1["key"],
        repo_path=str(sample_repo),
        identity=_qa_t2("q1"),
        submission=QaSubmissionInput(outcome="pass", verification_summary="Verified", checks_run=["pytest"]),
    )

    detail_t2 = service.get_ticket_detail(project["slug"], t2["key"])
    assert detail_t2["ticket"]["is_blocked"] is False
    assert detail_t2["ticket"]["unmet_preconditions_count"] == 0
    assert detail_t2["ticket"]["preconditions"][0]["satisfied"] is True
    assert detail_t2["blocking_tickets"][0]["key"] == t3["key"]

    work_after_t1 = service.list_work(repo_path=str(sample_repo), identity=_dev_t2("d2"))
    assert [t["key"] for t in work_after_t1["queues"]["dev"]] == [t2["key"]]

    # Complete TKT-2 -> unblocks cross-plan TKT-3!
    service.claim_ticket(ticket_ref=t2["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t2("d2"))
    service.submit_dev(
        ticket_ref=t2["key"],
        repo_path=str(sample_repo),
        identity=_dev_t2("d2"),
        submission=DevSubmissionInput(summary="Middleware ready", tests_run=["pytest"], checked_criteria=[1]),
    )
    service.claim_ticket(ticket_ref=t2["key"], stage="qa", repo_path=str(sample_repo), identity=_qa_t2("q2"))
    service.submit_qa(
        ticket_ref=t2["key"],
        repo_path=str(sample_repo),
        identity=_qa_t2("q2"),
        submission=QaSubmissionInput(outcome="pass", verification_summary="Verified", checks_run=["pytest"]),
    )

    work_after_t2 = service.list_work(repo_path=str(sample_repo), identity=_dev_t2("d3"))
    assert [t["key"] for t in work_after_t2["queues"]["dev"]] == [t3["key"]]


def test_preconditions_editing_and_cycle_prevention(service: TicketHubService, project: dict) -> None:
    plan = service.create_plan(project_ref=project["slug"], title="Dependency Graph")
    t1 = service.create_ticket(
        project_ref=project["slug"],
        plan_ref=plan["key"],
        draft=TicketDraftInput(title="Step 1", acceptance_criteria=["A1"], tier_code="T2"),
    )
    t2 = service.create_ticket(
        project_ref=project["slug"],
        plan_ref=plan["key"],
        draft=TicketDraftInput(
            title="Step 2", acceptance_criteria=["A2"], tier_code="T2", precondition_refs=[t1["key"]]
        ),
    )
    t3 = service.create_ticket(
        project_ref=project["slug"],
        plan_ref=plan["key"],
        draft=TicketDraftInput(
            title="Step 3", acceptance_criteria=["A3"], tier_code="T2", precondition_refs=[t2["key"]]
        ),
    )

    # Self-precondition rejected
    with pytest.raises(ValidationError, match="precondition of itself"):
        service.set_ticket_preconditions(
            project_ref=project["slug"], ticket_ref=t1["key"], precondition_refs=[t1["key"]]
        )

    # Transitive 3-node cycle TKT-1 -> TKT-3 -> TKT-2 -> TKT-1 rejected!
    with pytest.raises(ValidationError, match="Circular ticket dependency"):
        service.set_ticket_preconditions(
            project_ref=project["slug"], ticket_ref=t1["key"], precondition_refs=[t3["key"]]
        )

    # Removing TKT-1 from TKT-2 immediately unblocks TKT-2
    updated = service.set_ticket_preconditions(
        project_ref=project["slug"], ticket_ref=t2["key"], precondition_refs=[]
    )
    assert updated["ticket"]["preconditions"] == []
    assert updated["ticket"]["is_blocked"] is False

    # Standalone tickets receive monotonically increasing sort_order
    board = service.get_board(project["slug"])
    assert [t["key"] for t in board["tickets"]] == [t1["key"], t2["key"], t3["key"]]
    assert [t["sort_order"] for t in board["tickets"]] == [0, 1, 2]


def test_acceptance_criteria_builder_checkmarks_and_completion_gates(
    service: TicketHubService, project: dict
) -> None:
    plan = service.create_plan(
        project_ref=project["slug"],
        title="Checkout Validation",
        gate_overrides=PlanGateOverrides(require_final_approval=True),
    )
    # Ticket creator MUST add acceptance criteria
    with pytest.raises(ValidationError, match="at least one acceptance criterion"):
        service.create_ticket(
            project_ref=project["slug"],
            plan_ref=plan["key"],
            draft=TicketDraftInput(title="Bad ticket", acceptance_criteria=["   "], tier_code="T2"),
        )

    tkt = service.create_ticket(
        project_ref=project["slug"],
        plan_ref=plan["key"],
        draft=TicketDraftInput(
            title="Validate cart totals",
            acceptance_criteria=["Rejects negative qty", "Applies promo code", "Rounds tax to 2 decimals"],
            tier_code="T2",
        ),
    )
    assert tkt["acceptance_criteria_total"] == 3
    assert tkt["acceptance_criteria_checked"] == 0
    assert tkt["all_acceptance_criteria_checked"] is False
    assert [c["index"] for c in tkt["acceptance_criteria"]] == [1, 2, 3]
    assert all(c["checked"] is False for c in tkt["acceptance_criteria"])

    # Agent cannot check criteria before claiming the ticket
    with pytest.raises(ConflictError, match="in_dev"):
        service.check_acceptance_criterion(
            project_ref=project["slug"],
            ticket_ref=tkt["key"],
            criterion_ref=1,
            checked=True,
            identity=_dev_t2("d1"),
        )

    # Human cannot finish ticket (done / ready_for_qa / qa_passed) while criteria remain unchecked
    for target in ("ready_for_qa", "qa_passed", "done"):
        with pytest.raises(ValidationError, match="acceptance criteria are not checked off"):
            service.human_update_ticket(project_ref=project["slug"], ticket_ref=tkt["key"], status=target)

    # Builder claims ticket for Dev
    service.claim_ticket(ticket_ref=tkt["key"], stage="dev", project_ref=project["slug"], identity=_dev_t2("d1"))

    # Another session cannot hijack criterion checks
    with pytest.raises(ConflictError, match="leased by session"):
        service.check_acceptance_criterion(
            project_ref=project["slug"],
            ticket_ref=tkt["key"],
            criterion_ref=1,
            checked=True,
            identity=_dev_t2("other-dev"),
        )

    # Check 2 of 3 criteria (by ID and by 1-based index)
    first_id = tkt["acceptance_criteria"][0]["id"]
    c1 = service.check_acceptance_criterion(
        project_ref=project["slug"],
        ticket_ref=tkt["key"],
        criterion_ref=first_id,
        checked=True,
        evidence_note="Added unit test for qty < 0",
        identity=_dev_t2("d1"),
    )
    assert c1["criterion"]["checked"] is True
    assert c1["criterion"]["evidence_note"] == "Added unit test for qty < 0"
    assert c1["ticket"]["acceptance_criteria_checked"] == 1

    service.check_acceptance_criterion(
        project_ref=project["slug"],
        ticket_ref=tkt["key"],
        criterion_ref=2,
        checked=True,
        identity=_dev_t2("d1"),
    )

    # Still 1 unchecked -> submit_dev MUST fail!
    with pytest.raises(ValidationError, match="1 of 3 acceptance criteria are not checked off"):
        service.submit_dev(
            ticket_ref=tkt["key"],
            project_ref=project["slug"],
            identity=_dev_t2("d1"),
            submission=DevSubmissionInput(summary="Almost done", tests_run=["pytest"]),
        )

    # Check 3rd criterion by exact text -> now submit_dev succeeds!
    service.check_acceptance_criterion(
        project_ref=project["slug"],
        ticket_ref=tkt["key"],
        criterion_ref="Rounds tax to 2 decimals",
        checked=True,
        identity=_dev_t2("d1"),
    )
    dev_done = service.submit_dev(
        ticket_ref=tkt["key"],
        project_ref=project["slug"],
        identity=_dev_t2("d1"),
        submission=DevSubmissionInput(summary="All criteria fulfilled", tests_run=["pytest (12 passed)"]),
    )
    assert dev_done["ticket"]["status"] == "ready_for_qa"
    assert dev_done["ticket"]["all_acceptance_criteria_checked"] is True

    # QA claims ticket, discovers criterion #2 fails, fails QA with uncheck_criteria=[2]!
    service.claim_ticket(ticket_ref=tkt["key"], stage="qa", project_ref=project["slug"], identity=_qa_t2("q1"))
    qa_fail = service.submit_qa(
        ticket_ref=tkt["key"],
        project_ref=project["slug"],
        identity=_qa_t2("q1"),
        submission=QaSubmissionInput(
            outcome="fail",
            verification_summary="Promo code case-sensitive bug",
            failure_reason="Lowercase promo codes are rejected",
            repro_steps="Apply 'save10' in cart",
            uncheck_criteria=[2],
        ),
    )
    assert qa_fail["ticket"]["status"] == "rework"
    assert qa_fail["ticket"]["acceptance_criteria_checked"] == 2
    assert qa_fail["ticket"]["acceptance_criteria"][1]["checked"] is False
    assert "Unchecked by QA" in qa_fail["ticket"]["acceptance_criteria"][1]["evidence_note"]

    # Dev re-claims, tries submitting without re-checking #2 -> blocked; re-checks #2 -> succeeds!
    service.claim_ticket(ticket_ref=tkt["key"], stage="dev", project_ref=project["slug"], identity=_dev_t2("d2"))
    with pytest.raises(ValidationError, match="1 of 3 acceptance criteria"):
        service.submit_dev(
            ticket_ref=tkt["key"],
            project_ref=project["slug"],
            identity=_dev_t2("d2"),
            submission=DevSubmissionInput(summary="Fixed promo case", tests_run=["pytest"]),
        )
    service.submit_dev(
        ticket_ref=tkt["key"],
        project_ref=project["slug"],
        identity=_dev_t2("d2"),
        submission=DevSubmissionInput(
            summary="Fixed promo case",
            tests_run=["pytest"],
            checked_criteria=[CriterionCheckInput(criterion=2, evidence_note="Normalized promo code uppercase")],
        ),
    )

    # Human adds a 4th criterion while in QA -> QA cannot pass until #4 is checked!
    service.claim_ticket(ticket_ref=tkt["key"], stage="qa", project_ref=project["slug"], identity=_qa_t2("q2"))
    added = service.add_acceptance_criterion(
        project_ref=project["slug"], ticket_ref=tkt["key"], text="Handles empty cart gracefully"
    )
    assert added["ticket"]["acceptance_criteria_total"] == 4
    assert added["ticket"]["all_acceptance_criteria_checked"] is False

    with pytest.raises(ValidationError, match="1 of 4 acceptance criteria"):
        service.submit_qa(
            ticket_ref=tkt["key"],
            project_ref=project["slug"],
            identity=_qa_t2("q2"),
            submission=QaSubmissionInput(outcome="pass", verification_summary="Looks good", checks_run=["pytest"]),
        )

    # Delete the added criterion? Allowed while >= 2 remain; cannot delete last remaining!
    service.delete_acceptance_criterion(
        project_ref=project["slug"], ticket_ref=tkt["key"], criterion_ref=added["criterion"]["id"]
    )
    passed = service.submit_qa(
        ticket_ref=tkt["key"],
        project_ref=project["slug"],
        identity=_qa_t2("q2"),
        submission=QaSubmissionInput(outcome="pass", verification_summary="All 3 verified", checks_run=["pytest"]),
    )
    assert passed["ticket"]["status"] == "qa_passed"

    # Human cannot delete criteria down to 0
    for _ in range(2):
        detail = service.get_ticket_detail(project["slug"], tkt["key"])
        service.delete_acceptance_criterion(
            project_ref=project["slug"],
            ticket_ref=tkt["key"],
            criterion_ref=detail["ticket"]["acceptance_criteria"][-1]["id"],
        )
    detail_one = service.get_ticket_detail(project["slug"], tkt["key"])
    with pytest.raises(ValidationError, match="at least one acceptance criterion"):
        service.delete_acceptance_criterion(
            project_ref=project["slug"],
            ticket_ref=tkt["key"],
            criterion_ref=detail_one["ticket"]["acceptance_criteria"][0]["id"],
        )


def test_legacy_database_migrates_acceptance_criteria_rows_automatically(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    repo = tmp_path / "legacy-repo"
    repo.mkdir()

    # Bootstrap schema via service first, then simulate pre-migration legacy ticket rows
    svc = TicketHubService(Database(db_path))
    proj = svc.create_project(name="Legacy", repo_path=str(repo))
    plan = svc.create_plan(project_ref=proj["slug"], title="Old Plan")
    t_open = svc.create_ticket(
        project_ref=proj["slug"],
        plan_ref=plan["key"],
        draft=TicketDraftInput(title="Open legacy", acceptance_criteria=["C1", "C2"], tier_code="T2"),
    )
    t_done = svc.create_ticket(
        project_ref=proj["slug"],
        plan_ref=plan["key"],
        draft=TicketDraftInput(title="Done legacy", acceptance_criteria=["D1"], tier_code="T2"),
    )

    # Wipe ticket_acceptance_criteria and mark t_done as done directly in SQLite to mimic old schema
    conn = sqlite3.connect(str(db_path))
    conn.execute("DELETE FROM ticket_acceptance_criteria")
    conn.execute("UPDATE tickets SET status = 'done' WHERE id = ?", (t_done["id"],))
    conn.execute(
        "UPDATE tickets SET acceptance_criteria_json = ? WHERE id = ?",
        (json.dumps(["Legacy C1", "Legacy C2"]), t_open["id"]),
    )
    conn.commit()
    conn.close()

    # Re-opening Database triggers automatic idempotent backfill migration
    svc_reopened = TicketHubService(Database(db_path))
    open_detail = svc_reopened.get_ticket_detail(proj["slug"], t_open["key"])["ticket"]
    done_detail = svc_reopened.get_ticket_detail(proj["slug"], t_done["key"])["ticket"]

    assert [c["text"] for c in open_detail["acceptance_criteria"]] == ["Legacy C1", "Legacy C2"]
    assert open_detail["acceptance_criteria_checked"] == 0
    assert open_detail["all_acceptance_criteria_checked"] is False

    assert [c["text"] for c in done_detail["acceptance_criteria"]] == ["D1"]
    assert done_detail["acceptance_criteria_checked"] == 1
    assert done_detail["all_acceptance_criteria_checked"] is True
