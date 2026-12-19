"""MCP stdio server exposing the-ticket workflow tools and self-teaching playbooks."""

from __future__ import annotations

import json
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import ValidationError as PydanticValidationError

from the_ticket.core.db import Database
from the_ticket.core.models import (
    AgentIdentityInput,
    AlignmentSubmissionInput,
    BlockerCheckInput,
    BlockTicketInput,
    CriterionCheckInput,
    DevSubmissionInput,
    MilestoneCreate,
    MilestoneUpdate,
    PlanGateOverrides,
    PlanSubmissionInput,
    ProjectPlanInput,
    QaSubmissionInput,
    SubplanDraftInput,
    TicketDraftInput,
    TicketHubError,
    TicketKind,
)
from the_ticket.core.service import TicketHubService


def create_mcp_server(db_path: str | None = None) -> MCPServer:
    mcp = MCPServer(
        "the-ticket",
        instructions=(
            "the-ticket is an agent-first local ticketing hub. Always start by calling `ticket_prime` "
            "with the current repository path and your (model, thinking_effort) pair. Strictly follow "
            "the capability tier matching rules and the stage playbook returned on claim. If something outside "
            "your control stops a ticket (budget exhausted, human input needed, tool or access missing), call "
            "`ticket_block` with a reason. When `next_action` is `check_blocker`, verify that blocker and record "
            "the result with `ticket_check_blocker` before continuing."
        ),
    )

    def _service() -> TicketHubService:
        return TicketHubService(Database(db_path) if db_path else None)

    def _run(fn) -> str:
        try:
            return json.dumps(fn(), indent=2, ensure_ascii=False)
        except TicketHubError as exc:
            return json.dumps(exc.to_dict(), indent=2, ensure_ascii=False)
        except PydanticValidationError as exc:
            payload = {"error": "validation_error", "message": str(exc.errors()[0]["msg"]), "detail": exc.errors()}
            return json.dumps(payload, indent=2, ensure_ascii=False, default=str)

    @mcp.tool()
    def ticket_prime(
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
        harness: str | None = None,
    ) -> str:
        """Onboard an agent: resolve project from repo_path, resolve (model, thinking_effort) to capability tier, and list eligible work queues."""
        return _run(
            lambda: _service().prime(
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model,
                    effort=effort,
                    tier_override=tier_override,
                    session_id=session_id,
                    harness=harness or "mcp",
                ),
            )
        )

    @mcp.tool()
    def ticket_list_work(
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
        stage: str | None = None,
    ) -> str:
        """List eligible unblocked work strictly matching your resolved capability tier (optional stage: planning|dev|qa|alignment|blocked)."""
        return _run(
            lambda: _service().list_work(
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
                stage=stage,
            )
        )

    @mcp.tool()
    def ticket_get_project_plan(project: str) -> str:
        """Read a project roadmap by slug or ID, including ordered milestones, ticket keys and progress."""
        return _run(lambda: _service().get_project_plan(project))

    @mcp.tool()
    def ticket_put_project_plan(project: str, plan: ProjectPlanInput) -> str:
        """Replace the roadmap title, overview_md and goals. Keeps all milestones and execution plans."""
        return _run(lambda: _service().put_project_plan(project, plan, actor_type="agent", actor_label="Agent (MCP)"))

    @mcp.tool()
    def ticket_create_milestone(project: str, draft: MilestoneCreate) -> str:
        """Create a milestone. plan_ref links a plan and includes unassigned tickets. ticket_refs sets exact membership."""
        return _run(lambda: _service().create_milestone(project, draft, actor_type="agent", actor_label="Agent (MCP)"))

    @mcp.tool()
    def ticket_get_milestone(project: str, milestone_key: str) -> str:
        """Read a milestone by key or ID, including member ticket keys and progress."""
        return _run(lambda: _service().get_milestone(project, milestone_key))

    @mcp.tool()
    def ticket_update_milestone(project: str, milestone_key: str, changes: MilestoneUpdate) -> str:
        """Link a plan via plan_ref or unlink with null. ticket_refs overrides automatic inclusion with exact membership."""
        return _run(lambda: _service().update_milestone(
            project, milestone_key, changes, actor_type="agent", actor_label="Agent (MCP)",
        ))

    @mcp.tool()
    def ticket_delete_milestone(project: str, milestone_key: str) -> str:
        """Remove a work package, leaving its tickets intact and unassigned."""
        return _run(lambda: _service().delete_milestone(
            project, milestone_key, actor_type="agent", actor_label="Agent (MCP)",
        ))

    @mcp.tool()
    def ticket_create_plan(
        title: str,
        raw_request: str = "",
        repo_path: str | None = None,
        project: str | None = None,
        require_plan_approval: bool | None = None,
        require_final_approval: bool | None = None,
        milestone_ref: str | None = None,
    ) -> str:
        """Create a new Plan in needs_plan. Optionally link a milestone that has no plan yet."""
        return _run(
            lambda: _service().create_plan(
                repo_path=repo_path,
                project_ref=project,
                title=title,
                raw_request=raw_request,
                milestone_ref=milestone_ref,
                gate_overrides=PlanGateOverrides(
                    require_plan_approval=require_plan_approval,
                    require_final_approval=require_final_approval,
                ),
                actor_type="agent",
                actor_label="Agent (MCP)",
            )
        )

    @mcp.tool()
    def ticket_claim_planning(
        plan_key: str,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Claim a `needs_plan` Plan (requires top/Planning capability tier). Returns the Planning & Slicing Playbook and Tier Sizing Rubric."""
        return _run(
            lambda: _service().claim_planning(
                plan_ref=plan_key,
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
            )
        )

    @mcp.tool()
    def ticket_submit_plan(
        plan_key: str,
        spec_md: str,
        tickets: list[dict[str, Any]],
        goals: list[str] | None = None,
        non_goals: list[str] | None = None,
        acceptance_criteria: list[str] | None = None,
        subplans: list[dict[str, Any]] | None = None,
        title: str | None = None,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Submit the execution Plan, Subplans and tiered Tickets with acceptance_criteria, optional milestone_ref and precondition_refs."""
        return _run(
            lambda: _service().submit_plan(
                plan_ref=plan_key,
                submission=PlanSubmissionInput(
                    title=title,
                    spec_md=spec_md,
                    goals=goals or [],
                    non_goals=non_goals or [],
                    acceptance_criteria=acceptance_criteria or [],
                    subplans=[SubplanDraftInput(**sp) for sp in (subplans or [])],
                    tickets=[TicketDraftInput(**t) for t in tickets],
                ),
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
            )
        )

    @mcp.tool()
    def ticket_create_ticket(
        plan_key: str,
        title: str,
        acceptance_criteria: list[str],
        description_md: str = "",
        subplan_key: str | None = None,
        milestone_ref: str | None = None,
        precondition_refs: list[str] | None = None,
        file_hints: list[str] | None = None,
        tier_code: str = "T2",
        kind: Literal["feature", "bug", "chore", "alignment_fix"] = "feature",
        repo_path: str | None = None,
        project: str | None = None,
    ) -> str:
        """Create a standalone ticket in a Plan with required acceptance_criteria and optional precondition_refs (tickets that must finish before Dev starts)."""
        return _run(
            lambda: _service().create_ticket(
                repo_path=repo_path,
                project_ref=project,
                plan_ref=plan_key,
                subplan_ref=subplan_key,
                draft=TicketDraftInput(
                    title=title,
                    **({"milestone_ref": milestone_ref} if milestone_ref is not None else {}),
                    description_md=description_md,
                    acceptance_criteria=acceptance_criteria,
                    file_hints=file_hints or [],
                    tier_code=tier_code,
                    kind=TicketKind(kind),
                    precondition_refs=precondition_refs or [],
                ),
                actor_type="agent",
                actor_label="Agent (MCP)",
            )
        )

    @mcp.tool()
    def ticket_set_preconditions(
        ticket_key: str,
        precondition_refs: list[str],
        repo_path: str | None = None,
        project: str | None = None,
    ) -> str:
        """Replace the precondition tickets that must finish before development on this ticket can start (validates against circular dependencies)."""
        return _run(
            lambda: _service().set_ticket_preconditions(
                ticket_ref=ticket_key,
                precondition_refs=precondition_refs,
                repo_path=repo_path,
                project_ref=project,
                actor_type="agent",
                actor_label="Agent (MCP)",
            )
        )

    @mcp.tool()
    def ticket_check_criterion(
        ticket_key: str,
        criterion: str | int,
        checked: bool = True,
        evidence_note: str | None = None,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Check or uncheck an acceptance criterion (by criterion id `ac_...`, 1-based index, or exact text) while holding the active Dev or QA lease. All criteria must be check-marked to finish a ticket."""
        return _run(
            lambda: _service().check_acceptance_criterion(
                ticket_ref=ticket_key,
                criterion_ref=criterion,
                checked=checked,
                evidence_note=evidence_note,
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
            )
        )

    @mcp.tool()
    def ticket_start_work(
        ticket_key: str,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
        branch_or_worktree: str | None = None,
        worker_label: str | None = None,
        manual_lock: bool = False,
        ttl_minutes: int | None = None,
    ) -> str:
        """Atomically mark a ticket as being worked on (`in_dev` + active lock) so no other model picks it up in parallel. Pass your (model, effort, session_id) for standard agent claiming, or set worker_label + manual_lock=True for an explicit manual lock."""
        use_manual = manual_lock and not model and not tier_override and not effort
        ident = (
            None
            if use_manual
            else AgentIdentityInput(
                model=model,
                effort=effort,
                tier_override=tier_override,
                session_id=session_id,
                harness="mcp",
                branch_or_worktree=branch_or_worktree,
            )
        )
        return _run(
            lambda: _service().start_work(
                ticket_ref=ticket_key,
                repo_path=repo_path,
                project_ref=project,
                identity=ident,
                worker_label=worker_label,
                branch_or_worktree=branch_or_worktree,
                manual_lock=manual_lock,
                ttl_minutes=ttl_minutes,
                harness="mcp",
            )
        )

    @mcp.tool()
    def ticket_stop_work(
        ticket_key: str,
        reason: str = "stopped",
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Stop working on a ticket and release its active lock so another model can pick it up."""
        return _run(
            lambda: _service().stop_work(
                ticket_ref=ticket_key,
                repo_path=repo_path,
                project_ref=project,
                reason=reason,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
            )
        )

    @mcp.tool()
    def ticket_claim(
        ticket_key: str,
        stage: Literal["dev", "qa"] = "dev",
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
        branch_or_worktree: str | None = None,
        allow_self_qa: bool = False,
    ) -> str:
        """Claim a ticket for Dev or QA (strict tier match). Returns ticket spec, parent Plan/Subplan context, handoffs, comments, and stage playbook."""
        return _run(
            lambda: _service().claim_ticket(
                ticket_ref=ticket_key,
                stage=stage,
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model,
                    effort=effort,
                    tier_override=tier_override,
                    session_id=session_id,
                    harness="mcp",
                    branch_or_worktree=branch_or_worktree,
                ),
                allow_self_qa=allow_self_qa,
            )
        )

    @mcp.tool()
    def ticket_submit_dev(
        ticket_key: str,
        summary: str,
        tests_run: list[str],
        test_status: str = "passed",
        files_changed: list[str] | None = None,
        notes_for_qa: str = "",
        checked_criteria: list[str | int | dict[str, Any]] | None = None,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Submit completed Dev implementation with passing unit test proof, advancing the ticket to Ready for QA. All acceptance criteria must be check-marked (via ticket_check_criterion beforehand or checked_criteria here)."""
        parsed_checked: list[str | int | CriterionCheckInput] = [
            CriterionCheckInput(**item) if isinstance(item, dict) else item
            for item in (checked_criteria or [])
        ]
        return _run(
            lambda: _service().submit_dev(
                ticket_ref=ticket_key,
                submission=DevSubmissionInput(
                    summary=summary,
                    tests_run=tests_run,
                    test_status=test_status,
                    files_changed=files_changed or [],
                    notes_for_qa=notes_for_qa,
                    checked_criteria=parsed_checked,
                ),
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
            )
        )

    @mcp.tool()
    def ticket_submit_qa(
        ticket_key: str,
        outcome: Literal["pass", "fail"],
        verification_summary: str,
        checks_run: list[str] | None = None,
        failure_reason: str | None = None,
        repro_steps: str | None = None,
        evidence_paths: list[str] | None = None,
        uncheck_criteria: list[str | int] | None = None,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Submit QA verification result (pass requires all acceptance criteria checked; fail supports uncheck_criteria plus repro steps). Passing may automatically unlock Subplan/Plan Alignment."""
        return _run(
            lambda: _service().submit_qa(
                ticket_ref=ticket_key,
                submission=QaSubmissionInput(
                    outcome=outcome,
                    verification_summary=verification_summary,
                    checks_run=checks_run or [],
                    failure_reason=failure_reason,
                    repro_steps=repro_steps,
                    evidence_paths=evidence_paths or [],
                    uncheck_criteria=uncheck_criteria or [],
                ),
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
            )
        )

    @mcp.tool()
    def ticket_claim_alignment(
        entity_type: Literal["subplan", "plan"],
        entity_key: str,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Claim a Subplan or Plan Alignment audit (top tier only). Returns original Plan verbatim, child Dev/QA reports, and Alignment Playbook."""
        return _run(
            lambda: _service().claim_alignment(
                entity_type=entity_type,
                entity_ref=entity_key,
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
            )
        )

    @mcp.tool()
    def ticket_submit_alignment(
        entity_type: Literal["subplan", "plan"],
        entity_key: str,
        outcome: Literal["aligned", "drift"],
        summary: str,
        drift_findings: list[str] | None = None,
        reopen_ticket_keys: list[str] | None = None,
        remediation_tickets: list[dict[str, Any]] | None = None,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Submit Subplan/Plan Alignment verdict: either `aligned` (advances toward Done) or `drift` (reopens tickets or emits alignment_fix tickets)."""
        return _run(
            lambda: _service().submit_alignment(
                entity_type=entity_type,
                entity_ref=entity_key,
                submission=AlignmentSubmissionInput(
                    outcome=outcome,
                    summary=summary,
                    drift_findings=drift_findings or [],
                    reopen_ticket_keys=reopen_ticket_keys or [],
                    remediation_tickets=[TicketDraftInput(**t) for t in (remediation_tickets or [])],
                ),
                repo_path=repo_path,
                project_ref=project,
                identity=AgentIdentityInput(
                    model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
                ),
            )
        )

    @mcp.tool()
    def ticket_heartbeat(lease_id: str, extend_minutes: int | None = None) -> str:
        """Extend an active lease during longer tasks."""
        return _run(lambda: _service().heartbeat_lease(lease_id, extend_minutes=extend_minutes))

    @mcp.tool()
    def ticket_release_lease(lease_id: str, reason: str = "released") -> str:
        """Voluntarily release an active lease so another agent can pick up the item."""
        return _run(lambda: _service().release_lease(lease_id, reason=reason))

    @mcp.tool()
    def ticket_add_comment(
        entity_type: Literal["plan", "subplan", "ticket"],
        entity_key: str,
        body_md: str,
        author_label: str = "Agent",
        flag_blocked_human: bool = False,
        repo_path: str | None = None,
        project: str | None = None,
    ) -> str:
        """Add a comment to a plan, subplan, or ticket. flag_blocked_human also blocks the ticket as needing human input (prefer ticket_block)."""
        return _run(
            lambda: _service().add_comment(
                entity_type=entity_type,
                entity_ref=entity_key,
                body_md=body_md,
                repo_path=repo_path,
                project_ref=project,
                author_type="agent",
                author_label=author_label,
                flag_blocked_human=flag_blocked_human,
            )
        )

    def _blocker_actor(
        model: str | None, effort: str | None, tier_override: str | None, session_id: str | None, actor_label: str
    ) -> dict[str, Any]:
        if model or tier_override:
            identity = AgentIdentityInput(
                model=model, effort=effort, tier_override=tier_override, session_id=session_id, harness="mcp"
            )
            return {"identity": identity, "actor_type": "agent", "actor_label": actor_label}
        return {"identity": None, "actor_type": "agent", "actor_label": actor_label}

    @mcp.tool()
    def ticket_list_blocked(project: str | None = None, repo_path: str | None = None, due_only: bool = False) -> str:
        """List blocked tickets with category, reason and next check time. Recheck each one whose recheck_due is true."""
        return _run(lambda: _service().list_blocked(project_ref=project, repo_path=repo_path, due_only=due_only))

    @mcp.tool()
    def ticket_block(
        ticket_key: str,
        reason: str,
        category: Literal["human_input", "budget", "tooling", "access", "external", "other"] = "other",
        recheck_after_minutes: int | None = None,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
        actor_label: str = "Agent (MCP)",
    ) -> str:
        """Move a ticket you cannot progress to 'blocked' with a category and reason (e.g. image budget exhausted, human decision needed). Releases your lease. Calling it again updates the reason."""
        return _run(
            lambda: _service().block_ticket(
                ticket_ref=ticket_key,
                block=BlockTicketInput(category=category, reason=reason, recheck_after_minutes=recheck_after_minutes),
                repo_path=repo_path,
                project_ref=project,
                **_blocker_actor(model, effort, tier_override, session_id, actor_label),
            )
        )

    @mcp.tool()
    def ticket_check_blocker(
        ticket_key: str,
        still_blocked: bool,
        note: str,
        recheck_after_minutes: int | None = None,
        repo_path: str | None = None,
        project: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        tier_override: str | None = None,
        session_id: str | None = None,
        actor_label: str = "Agent (MCP)",
    ) -> str:
        """Record a periodic blocker check. still_blocked=false returns the ticket to the queue it was blocked from."""
        return _run(
            lambda: _service().check_blocker(
                ticket_ref=ticket_key,
                check=BlockerCheckInput(
                    still_blocked=still_blocked, note=note, recheck_after_minutes=recheck_after_minutes
                ),
                repo_path=repo_path,
                project_ref=project,
                **_blocker_actor(model, effort, tier_override, session_id, actor_label),
            )
        )

    @mcp.tool()
    def ticket_unblock(
        ticket_key: str,
        note: str,
        status: Literal["draft", "ready", "rework", "ready_for_qa"] | None = None,
        repo_path: str | None = None,
        project: str | None = None,
        actor_label: str = "Agent (MCP)",
    ) -> str:
        """Clear a ticket's blocker and return it to its previous queue (or status)."""
        return _run(
            lambda: _service().unblock_ticket(
                ticket_ref=ticket_key,
                note=note,
                status=status,
                repo_path=repo_path,
                project_ref=project,
                actor_type="agent",
                actor_label=actor_label,
            )
        )

    @mcp.resource("the-ticket://playbooks/{stage_key}")
    def get_playbook_resource(stage_key: str) -> str:
        """Expose global playbooks as readable MCP resources."""
        svc = _service()
        playbooks = {p["stage_key"]: p for p in svc.list_playbooks()}
        if stage_key not in playbooks:
            return f"Unknown playbook '{stage_key}'. Available: {', '.join(sorted(playbooks))}"
        return playbooks[stage_key]["content_md"]

    return mcp


def main() -> None:
    create_mcp_server().run(transport="stdio")


if __name__ == "__main__":
    main()
