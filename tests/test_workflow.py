"""End-to-end workflow tests: Planning, Subplans, Strict Tiers, QA Rework/Escalation, Alignment & Gates."""

from __future__ import annotations

from pathlib import Path

import pytest

from the_ticket.core.models import (
    AgentIdentityInput,
    AlignmentSubmissionInput,
    ConflictError,
    DevSubmissionInput,
    PermissionTierError,
    PlanGateOverrides,
    PlanSubmissionInput,
    QaSubmissionInput,
    SubplanDraftInput,
    TicketDraftInput,
    ValidationError,
)
from the_ticket.core.service import TicketHubService


def _planner(session: str = "planner-1") -> AgentIdentityInput:
    return AgentIdentityInput(model="gemini-4-neon", effort="xhigh", session_id=session, harness="antigravity")


def _dev_t2(session: str = "dev-t2-1") -> AgentIdentityInput:
    return AgentIdentityInput(model="claude-sonnet-5-5", effort="medium", session_id=session, harness="claude-code")


def _qa_t2(session: str = "qa-t2-1") -> AgentIdentityInput:
    return AgentIdentityInput(model="gpt-6.3-sol", effort="medium", session_id=session, harness="codex")


def _dev_t3(session: str = "dev-t3-1") -> AgentIdentityInput:
    return AgentIdentityInput(model="claude-sonnet-5-5", effort="high", session_id=session, harness="opencode")


def _qa_t3(session: str = "qa-t3-1") -> AgentIdentityInput:
    return AgentIdentityInput(model="gemini-4-neon", effort="medium", session_id=session, harness="cursor")


def test_full_autonomous_multi_subplan_workflow_with_rework_escalation_and_drift(
    service: TicketHubService, project: dict, sample_repo: Path
) -> None:
    # 1. Create raw idea/plan
    plan = service.create_plan(
        repo_path=str(sample_repo),
        title="Dark Mode & Theme Persistence",
        raw_request="Add dark/light theme switching with localStorage persistence.",
    )
    assert plan["key"] == "PLN-1"
    assert plan["status"] == "needs_plan"

    # 2. Lower tier cannot claim planning!
    with pytest.raises(PermissionTierError):
        service.claim_planning(plan_ref="PLN-1", repo_path=str(sample_repo), identity=_dev_t2())

    # 3. Top tier primes from a subdirectory inside repo and claims planning
    sub_dir = sample_repo / "src" / "components"
    sub_dir.mkdir(parents=True)
    primed = service.prime(repo_path=str(sub_dir), identity=_planner())
    assert primed["ok"] is True
    assert primed["identity"]["tier_code"] == "T4"
    assert len(primed["queues"]["planning"]) == 1

    claimed_plan = service.claim_planning(plan_ref="PLN-1", repo_path=str(sub_dir), identity=_planner())
    assert "planning" in claimed_plan["playbooks"]
    assert "sizing_rubric" in claimed_plan["playbooks"]

    # 4. Submit Plan with 2 Subplans (SP2 depends on SP1) and 2 Tickets
    submitted = service.submit_plan(
        plan_ref="PLN-1",
        repo_path=str(sample_repo),
        identity=_planner(),
        submission=PlanSubmissionInput(
            spec_md="Implement theme store in SP1, then wire UI toggle in SP2.",
            goals=["Theme switches cleanly", "Preference persists across reload"],
            non_goals=["Custom user color palettes"],
            acceptance_criteria=["Toggle flips theme immediately", "Reload keeps theme"],
            subplans=[
                SubplanDraftInput(ref="sp1", title="Theme Store", scope_md="State + persistence"),
                SubplanDraftInput(
                    ref="sp2",
                    title="Header Toggle UI",
                    scope_md="Toggle button + CSS vars",
                    depends_on_refs=["sp1"],
                ),
            ],
            tickets=[
                TicketDraftInput(
                    ref="t1",
                    subplan_ref="sp1",
                    title="Build theme store & persistence",
                    description_md="Read/write localStorage theme key.",
                    acceptance_criteria=["Reads saved theme", "Defaults to system preference"],
                    tier_code="T2",
                ),
                TicketDraftInput(
                    ref="t2",
                    subplan_ref="sp2",
                    title="Add header theme toggle",
                    description_md="Render toggle button connected to theme store.",
                    acceptance_criteria=["Button flips dark/light class"],
                    tier_code="T2",
                ),
            ],
        ),
    )
    # Default mode is fully autonomous -> immediately active & ready!
    assert submitted["plan"]["status"] == "active"
    t1, t2 = submitted["tickets"]
    assert t1["status"] == "ready"
    assert t2["is_blocked"] is True  # blocked because sp2 depends_on sp1

    # 5. Strict tier matching: T3 cannot claim a T2 ticket (even though T3 is stronger!)
    with pytest.raises(PermissionTierError):
        service.claim_ticket(ticket_ref=t1["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t3())

    # 6. T2 cannot claim blocked TKT-2 yet
    with pytest.raises(ConflictError):
        service.claim_ticket(ticket_ref=t2["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t2())

    # 7. Dev T2 claims TKT-1, submits passing tests; self-QA is blocked!
    dev_claim = service.claim_ticket(ticket_ref=t1["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t2("dev-a"))
    assert dev_claim["playbook"]["stage_key"] == "dev"

    # Reject dev submit with failing test_status
    with pytest.raises(ValidationError):
        service.submit_dev(
            ticket_ref=t1["key"],
            repo_path=str(sample_repo),
            identity=_dev_t2("dev-a"),
            submission=DevSubmissionInput(summary="wip", tests_run=["pytest"], test_status="failed"),
        )

    # Reject dev submit when acceptance criteria are not all checked off yet
    with pytest.raises(ValidationError, match="acceptance criteria are not checked off"):
        service.submit_dev(
            ticket_ref=t1["key"],
            repo_path=str(sample_repo),
            identity=_dev_t2("dev-a"),
            submission=DevSubmissionInput(
                summary="Implemented localStorage theme store",
                tests_run=["vitest run theme.test.ts (4 passed)"],
                test_status="passed",
            ),
        )

    # Builder checks off each acceptance criterion after verifying fulfillment
    service.check_acceptance_criterion(
        ticket_ref=t1["key"],
        criterion_ref=1,
        checked=True,
        evidence_note="Covered by theme.test.ts",
        repo_path=str(sample_repo),
        identity=_dev_t2("dev-a"),
    )
    service.check_acceptance_criterion(
        ticket_ref=t1["key"],
        criterion_ref=2,
        checked=True,
        evidence_note="Falls back to prefers-color-scheme",
        repo_path=str(sample_repo),
        identity=_dev_t2("dev-a"),
    )

    service.submit_dev(
        ticket_ref=t1["key"],
        repo_path=str(sample_repo),
        identity=_dev_t2("dev-a"),
        submission=DevSubmissionInput(
            summary="Implemented localStorage theme store",
            tests_run=["vitest run theme.test.ts (4 passed)"],
            test_status="passed",
        ),
    )
    # Same session cannot QA its own code
    with pytest.raises(ConflictError):
        service.claim_ticket(ticket_ref=t1["key"], stage="qa", repo_path=str(sample_repo), identity=_dev_t2("dev-a"))

    # 8. QA T2 fails TKT-1 twice -> triggers automatic escalation T2 -> T3!
    for attempt in (1, 2):
        if attempt == 2:
            service.claim_ticket(ticket_ref=t1["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t2("dev-b"))
            service.submit_dev(
                ticket_ref=t1["key"],
                repo_path=str(sample_repo),
                identity=_dev_t2("dev-b"),
                submission=DevSubmissionInput(summary="Attempt 2 fix", tests_run=["vitest (4 passed)"]),
            )
        service.claim_ticket(ticket_ref=t1["key"], stage="qa", repo_path=str(sample_repo), identity=_qa_t2(f"qa-{attempt}"))
        qa_res = service.submit_qa(
            ticket_ref=t1["key"],
            repo_path=str(sample_repo),
            identity=_qa_t2(f"qa-{attempt}"),
            submission=QaSubmissionInput(
                outcome="fail",
                verification_summary="SSR crash when window is undefined",
                failure_reason="ReferenceError: window is not defined",
                repro_steps="Run store import in Node SSR test",
            ),
        )
        if attempt == 1:
            assert qa_res["escalated_to"] is None
            assert qa_res["ticket"]["tier"]["code"] == "T2"
            assert qa_res["ticket"]["status"] == "rework"
        else:
            assert qa_res["escalated_to"] == "T3"
            assert qa_res["ticket"]["tier"]["code"] == "T3"
            assert qa_res["ticket"]["escalated"] is True
            assert qa_res["ticket"]["status"] == "rework"

    # 9. Now T3 claims escalated TKT-1, fixes it, and T3 QA passes it -> triggers SUB-1 Alignment!
    service.claim_ticket(ticket_ref=t1["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t3("dev-t3"))
    service.submit_dev(
        ticket_ref=t1["key"],
        repo_path=str(sample_repo),
        identity=_dev_t3("dev-t3"),
        submission=DevSubmissionInput(summary="Added SSR guard", tests_run=["vitest (6 passed)"]),
    )
    service.claim_ticket(ticket_ref=t1["key"], stage="qa", repo_path=str(sample_repo), identity=_qa_t3("qa-t3"))
    qa_pass_1 = service.submit_qa(
        ticket_ref=t1["key"],
        repo_path=str(sample_repo),
        identity=_qa_t3("qa-t3"),
        submission=QaSubmissionInput(
            outcome="pass",
            verification_summary="Verified SSR + browser persistence",
            checks_run=["vitest run", "node ssr-check.mjs"],
        ),
    )
    assert qa_pass_1["ticket"]["status"] == "qa_passed"

    # Top tier aligns SUB-1 -> unlocks SUB-2 & TKT-2!
    primed_align = service.prime(repo_path=str(sample_repo), identity=_planner("align-1"))
    assert len(primed_align["queues"]["alignment"]) == 1
    assert primed_align["queues"]["alignment"][0]["key"] == "SUB-1"

    service.claim_alignment(entity_type="subplan", entity_ref="SUB-1", repo_path=str(sample_repo), identity=_planner("align-1"))
    service.submit_alignment(
        entity_type="subplan",
        entity_ref="SUB-1",
        repo_path=str(sample_repo),
        identity=_planner("align-1"),
        submission=AlignmentSubmissionInput(outcome="aligned", summary="Theme store matches SP1 contract."),
    )

    # 10. TKT-2 is now unblocked -> Dev T2 + QA T2 complete it -> SUB-2 alignment detects DRIFT!
    service.claim_ticket(ticket_ref=t2["key"], stage="dev", repo_path=str(sample_repo), identity=_dev_t2("dev-2"))
    service.submit_dev(
        ticket_ref=t2["key"],
        repo_path=str(sample_repo),
        identity=_dev_t2("dev-2"),
        submission=DevSubmissionInput(
            summary="Added header toggle",
            tests_run=["vitest (3 passed)"],
            checked_criteria=[1],
        ),
    )
    service.claim_ticket(ticket_ref=t2["key"], stage="qa", repo_path=str(sample_repo), identity=_qa_t2("qa-2"))
    service.submit_qa(
        ticket_ref=t2["key"],
        repo_path=str(sample_repo),
        identity=_qa_t2("qa-2"),
        submission=QaSubmissionInput(outcome="pass", verification_summary="Toggle works", checks_run=["vitest"]),
    )

    service.claim_alignment(entity_type="subplan", entity_ref="SUB-2", repo_path=str(sample_repo), identity=_planner("align-2"))
    drift_res = service.submit_alignment(
        entity_type="subplan",
        entity_ref="SUB-2",
        repo_path=str(sample_repo),
        identity=_planner("align-2"),
        submission=AlignmentSubmissionInput(
            outcome="drift",
            summary="Toggle lacks aria-pressed label and keyboard shortcut requested in spec.",
            drift_findings=["Missing aria-pressed on toggle button"],
            remediation_tickets=[
                TicketDraftInput(
                    title="Add aria-pressed to theme toggle",
                    description_md="Ensure accessibility attribute updates on flip.",
                    acceptance_criteria=["Button exposes aria-pressed=true/false"],
                    tier_code="T1",
                )
            ],
        ),
    )
    assert drift_res["outcome"] == "drift"
    assert len(drift_res["remediation_tickets"]) == 1
    fix_tkt = drift_res["remediation_tickets"][0]
    assert fix_tkt["kind"] == "alignment_fix"
    assert fix_tkt["tier"]["code"] == "T1"

    # 11. T1 agent completes remediation ticket -> SUB-2 aligns -> Final PLN-1 alignment -> DONE!
    dev_t1 = AgentIdentityInput(model="gemini-3.8-flash", effort="low", session_id="dev-t1")
    qa_t1 = AgentIdentityInput(model="claude-haiku-5-5", effort="low", session_id="qa-t1")
    service.claim_ticket(ticket_ref=fix_tkt["key"], stage="dev", repo_path=str(sample_repo), identity=dev_t1)
    service.submit_dev(
        ticket_ref=fix_tkt["key"],
        repo_path=str(sample_repo),
        identity=dev_t1,
        submission=DevSubmissionInput(
            summary="Added aria-pressed",
            tests_run=["vitest (4 passed)"],
            checked_criteria=[1],
        ),
    )
    service.claim_ticket(ticket_ref=fix_tkt["key"], stage="qa", repo_path=str(sample_repo), identity=qa_t1)
    service.submit_qa(
        ticket_ref=fix_tkt["key"],
        repo_path=str(sample_repo),
        identity=qa_t1,
        submission=QaSubmissionInput(outcome="pass", verification_summary="Verified a11y", checks_run=["vitest"]),
    )

    service.claim_alignment(entity_type="subplan", entity_ref="SUB-2", repo_path=str(sample_repo), identity=_planner("align-3"))
    service.submit_alignment(
        entity_type="subplan",
        entity_ref="SUB-2",
        repo_path=str(sample_repo),
        identity=_planner("align-3"),
        submission=AlignmentSubmissionInput(outcome="aligned", summary="SUB-2 fully aligned now."),
    )

    # Whole Plan PLN-1 is now ready_for_alignment!
    service.claim_alignment(entity_type="plan", entity_ref="PLN-1", repo_path=str(sample_repo), identity=_planner("align-final"))
    final = service.submit_alignment(
        entity_type="plan",
        entity_ref="PLN-1",
        repo_path=str(sample_repo),
        identity=_planner("align-final"),
        submission=AlignmentSubmissionInput(outcome="aligned", summary="End-to-end dark mode matches original plan."),
    )
    assert final["plan"]["status"] == "done"
    board = service.get_board(project["slug"])
    assert all(t["status"] == "done" for t in board["tickets"])


def test_optional_human_review_gates_per_plan(
    service: TicketHubService, project: dict, sample_repo: Path
) -> None:
    plan = service.create_plan(
        project_ref=project["slug"],
        title="Billing Migration",
        raw_request="Sensitive billing migration requiring human gates.",
        gate_overrides=PlanGateOverrides(require_plan_approval=True, require_final_approval=True),
    )
    service.claim_planning(plan_ref=plan["key"], project_ref=project["slug"], identity=_planner())
    sub = service.submit_plan(
        plan_ref=plan["key"],
        project_ref=project["slug"],
        identity=_planner(),
        submission=PlanSubmissionInput(
            spec_md="Single-subplan billing migration",
            tickets=[
                TicketDraftInput(
                    title="Migrate invoice column",
                    acceptance_criteria=["Migration is idempotent"],
                    tier_code="T2",
                )
            ],
        ),
    )
    assert sub["plan"]["status"] == "awaiting_plan_approval"
    assert sub["tickets"][0]["status"] == "draft"

    # Human approves plan -> tickets become ready
    approved = service.approve_plan(project_ref=project["slug"], plan_ref=plan["key"])
    assert approved["status"] == "active"

    t_key = sub["tickets"][0]["key"]
    service.claim_ticket(ticket_ref=t_key, stage="dev", project_ref=project["slug"], identity=_dev_t2("d1"))
    service.submit_dev(
        ticket_ref=t_key,
        project_ref=project["slug"],
        identity=_dev_t2("d1"),
        submission=DevSubmissionInput(summary="Done", tests_run=["pytest"], checked_criteria=[1]),
    )
    service.claim_ticket(ticket_ref=t_key, stage="qa", project_ref=project["slug"], identity=_qa_t2("q1"))
    service.submit_qa(
        ticket_ref=t_key,
        project_ref=project["slug"],
        identity=_qa_t2("q1"),
        submission=QaSubmissionInput(outcome="pass", verification_summary="Verified", checks_run=["pytest"]),
    )
    # Single-subplan plan skips redundant subplan alignment and goes straight to plan alignment
    service.claim_alignment(entity_type="plan", entity_ref=plan["key"], project_ref=project["slug"], identity=_planner("a1"))
    aligned = service.submit_alignment(
        entity_type="plan",
        entity_ref=plan["key"],
        project_ref=project["slug"],
        identity=_planner("a1"),
        submission=AlignmentSubmissionInput(outcome="aligned", summary="All good."),
    )
    assert aligned["plan"]["status"] == "awaiting_final_approval"

    done_plan = service.approve_plan(project_ref=project["slug"], plan_ref=plan["key"])
    assert done_plan["status"] == "done"


def test_top_tier_repeated_qa_failure_blocks_for_human_and_cycle_detection_rejects(
    service: TicketHubService, project: dict
) -> None:
    plan = service.create_plan(project_ref=project["slug"], title="Cycle & Top-Tier Test")
    service.claim_planning(plan_ref=plan["key"], project_ref=project["slug"], identity=_planner("p1"))

    # Circular ticket dependency must be rejected
    with pytest.raises(ValidationError, match="Circular ticket dependency"):
        service.submit_plan(
            plan_ref=plan["key"],
            project_ref=project["slug"],
            identity=_planner("p1"),
            submission=PlanSubmissionInput(
                spec_md="Cyclic spec",
                tickets=[
                    TicketDraftInput(ref="a", title="A", acceptance_criteria=["x"], tier_code="T4", blocked_by_refs=["b"]),
                    TicketDraftInput(ref="b", title="B", acceptance_criteria=["y"], tier_code="T4", blocked_by_refs=["a"]),
                ],
            ),
        )

    sub = service.submit_plan(
        plan_ref=plan["key"],
        project_ref=project["slug"],
        identity=_planner("p1"),
        submission=PlanSubmissionInput(
            spec_md="Top-tier hard ticket",
            tickets=[TicketDraftInput(title="Crypto core", acceptance_criteria=["Audited"], tier_code="T4")],
        ),
    )
    t_key = sub["tickets"][0]["key"]

    for i in (1, 2):
        dev_id = AgentIdentityInput(model="gemini-4-neon", effort="xhigh", session_id=f"t4-dev-{i}")
        qa_id = AgentIdentityInput(model="claude-opus-5-5", effort="max", session_id=f"t4-qa-{i}")
        service.claim_ticket(ticket_ref=t_key, stage="dev", project_ref=project["slug"], identity=dev_id)
        service.submit_dev(
            ticket_ref=t_key,
            project_ref=project["slug"],
            identity=dev_id,
            submission=DevSubmissionInput(summary=f"Try {i}", tests_run=["pytest"], checked_criteria=[1]),
        )
        service.claim_ticket(ticket_ref=t_key, stage="qa", project_ref=project["slug"], identity=qa_id)
        qa_res = service.submit_qa(
            ticket_ref=t_key,
            project_ref=project["slug"],
            identity=qa_id,
            submission=QaSubmissionInput(
                outcome="fail",
                verification_summary="Still fails invariant",
                failure_reason="Nonce reuse detected",
                repro_steps="Run fuzz_nonce.py",
            ),
        )
        if i == 1:
            assert qa_res["blocked"] is False
            assert qa_res["ticket"]["status"] == "rework"
        else:
            assert qa_res["blocked"] is True and qa_res["blocked_human"] is True
            assert qa_res["ticket"]["status"] == "blocked"
            blocker = qa_res["ticket"]["blocker"]
            assert blocker["category"] == "human_input"
            assert "Failed QA 2 times at the top tier" in blocker["reason"] and "Nonce reuse" in blocker["reason"]
            assert blocker["resume_status"] == "rework" and blocker["blocked_by"] == "Workflow Engine"

