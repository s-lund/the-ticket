"""Domain models, enums, and structured exceptions for the-ticket."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator
from pydantic.json_schema import SkipJsonSchema


class TicketHubError(Exception):
    """Base error with a machine-readable code and optional actionable hint."""

    code: str = "ticket_hub_error"
    http_status: int = 400

    def __init__(self, message: str, *, hint: str | None = None, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.hint:
            payload["hint"] = self.hint
        if self.details:
            payload["details"] = self.details
        return payload


class NotFoundError(TicketHubError):
    code = "not_found"
    http_status = 404


class ValidationError(TicketHubError):
    code = "validation_error"
    http_status = 422


class ConflictError(TicketHubError):
    code = "conflict"
    http_status = 409


class PermissionTierError(TicketHubError):
    code = "tier_mismatch"
    http_status = 403


class PlanStatus(StrEnum):
    NEEDS_PLAN = "needs_plan"
    PLANNING = "planning"
    AWAITING_PLAN_APPROVAL = "awaiting_plan_approval"
    ACTIVE = "active"
    READY_FOR_ALIGNMENT = "ready_for_alignment"
    IN_ALIGNMENT = "in_alignment"
    AWAITING_FINAL_APPROVAL = "awaiting_final_approval"
    DONE = "done"
    ARCHIVED = "archived"


class SubplanStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    READY_FOR_ALIGNMENT = "ready_for_alignment"
    IN_ALIGNMENT = "in_alignment"
    DONE = "done"


class TicketStatus(StrEnum):
    DRAFT = "draft"
    READY = "ready"
    IN_DEV = "in_dev"
    READY_FOR_QA = "ready_for_qa"
    IN_QA = "in_qa"
    QA_PASSED = "qa_passed"
    REWORK = "rework"
    DONE = "done"
    BLOCKED = "blocked"


class BlockerCategory(StrEnum):
    """Why a ticket cannot be picked up right now."""

    HUMAN_INPUT = "human_input"
    BUDGET = "budget"
    TOOLING = "tooling"
    ACCESS = "access"
    EXTERNAL = "external"
    OTHER = "other"


BLOCKER_CATEGORY_LABELS: dict[str, str] = {
    BlockerCategory.HUMAN_INPUT: "Needs human input",
    BlockerCategory.BUDGET: "Budget or quota exhausted",
    BlockerCategory.TOOLING: "Tool or capability unavailable",
    BlockerCategory.ACCESS: "Missing access or credentials",
    BlockerCategory.EXTERNAL: "Waiting on an external party",
    BlockerCategory.OTHER: "Other",
}

# Statuses a ticket can be blocked from. Finished work cannot be blocked.
BLOCKABLE_STATUSES = frozenset({
    TicketStatus.DRAFT, TicketStatus.READY, TicketStatus.REWORK, TicketStatus.IN_DEV,
    TicketStatus.READY_FOR_QA, TicketStatus.IN_QA,
})


class TicketKind(StrEnum):
    FEATURE = "feature"
    BUG = "bug"
    CHORE = "chore"
    ALIGNMENT_FIX = "alignment_fix"


class ProjectConfig(BaseModel):
    require_plan_approval: bool = False
    require_final_approval: bool = False
    align_subplans: bool = True
    min_planning_tier_code: str = "T4"
    max_rework_before_escalate: int = 2
    lease_ttl_minutes: int = 30
    prevent_self_qa: bool = True
    blocked_recheck_minutes: int = Field(
        default=60, ge=1, le=60 * 24 * 30,
        description="Default minutes until a blocked ticket is due for its next blocker check.",
    )


class PlanGateOverrides(BaseModel):
    require_plan_approval: bool | None = None
    require_final_approval: bool | None = None
    align_subplans: bool | None = None


class AgentIdentityInput(BaseModel):
    model: str | None = None
    effort: str | None = None
    tier_override: str | None = None
    session_id: str | None = None
    harness: str | None = None
    branch_or_worktree: str | None = None
    allow_env_fallback: bool = True


class ResolvedIdentity(BaseModel):
    resolved: bool
    tier_id: str | None = None
    tier_code: str | None = None
    tier_name: str | None = None
    tier_rank: int | None = None
    tier_color: str | None = None
    reported_model: str | None = None
    reported_effort: str | None = None
    normalized_effort: str | None = None
    matched_pattern: str | None = None
    identity_source: str = "unknown"
    reason: str | None = None
    hint: str | None = None
    session_id: str
    harness: str | None = None
    branch_or_worktree: str | None = None


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ProjectPlanInput(BaseModel, extra="forbid"):
    """The editable part of a project's roadmap. Milestones are managed separately."""

    title: NonBlank
    overview_md: str = ""
    goals: list[NonBlank] = Field(default_factory=list)


class MilestoneUpdate(BaseModel, extra="forbid"):
    plan_ref: NonBlank | None = Field(
        default=None,
        description="Link an execution plan by key or ID. Newly linked plans bring their unassigned tickets "
                    "unless ticket_refs is supplied. Null unlinks the plan and keeps the tickets.",
    )
    # These fields can be omitted from PATCH but cannot be cleared with JSON null.
    title: NonBlank | SkipJsonSchema[None] = None
    description_md: str | SkipJsonSchema[None] = None
    target_date: date | None = Field(default=None, description="Target day (YYYY-MM-DD). Send null to clear.")
    sort_order: Annotated[int, Field(ge=0, le=2147483647)] | SkipJsonSchema[None] = Field(
        default=None, description="Lower numbers appear first."
    )
    ticket_refs: list[NonBlank] | SkipJsonSchema[None] = Field(
        default=None,
        description="Replace membership with these project ticket keys or IDs, moving them from other milestones. "
                    "Omit to keep membership unchanged. An empty list unassigns all members.",
    )

    @model_validator(mode="after")
    def validate_changes(self) -> MilestoneUpdate:
        if not self.model_fields_set:
            raise ValueError("Provide at least one milestone field.")
        for field in self.model_fields_set - {"target_date", "plan_ref"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")
        return self


class MilestoneCreate(MilestoneUpdate):
    title: NonBlank


class Milestone(BaseModel):
    id: str
    project_id: str
    plan_id: str | None
    plan_key: str | None
    plan_title: str | None
    plan_status: PlanStatus | None
    key: str
    title: str
    description_md: str
    target_date: date | None
    sort_order: int
    status: Literal["planned", "in_progress", "done"]
    ticket_keys: list[str]
    ticket_total: int
    ticket_done: int
    created_at: str
    updated_at: str


class ProjectPlan(ProjectPlanInput):
    project_id: str
    created_at: str | None
    updated_at: str | None
    milestones: list[Milestone]
    milestone_done: int
    ticket_total: int
    ticket_done: int
    unassigned_ticket_keys: list[str]


class SubplanDraftInput(BaseModel):
    ref: str | None = None
    title: str
    scope_md: str = ""
    interfaces_md: str = ""
    depends_on_refs: list[str] = Field(default_factory=list)


class TicketDraftInput(BaseModel):
    ref: str | None = None
    subplan_ref: str | None = None
    milestone_ref: NonBlank | None = Field(
        default=None, description="Milestone key or ID. Omit to inherit the plan's milestone, or send null to leave unassigned."
    )
    title: str
    description_md: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    file_hints: list[str] = Field(default_factory=list)
    kind: TicketKind = TicketKind.FEATURE
    tier_code: str = "T2"
    precondition_refs: list[str] = Field(default_factory=list)
    blocked_by_refs: list[str] = Field(default_factory=list)

    def all_precondition_refs(self) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for raw in [*self.precondition_refs, *self.blocked_by_refs]:
            ref = raw.strip()
            if ref and ref not in seen:
                seen.add(ref)
                ordered.append(ref)
        return ordered


class CriterionCheckInput(BaseModel):
    criterion: str | int
    checked: bool = True
    evidence_note: str | None = None


class PlanSubmissionInput(BaseModel):
    title: str | None = None
    spec_md: str
    goals: list[str] = Field(default_factory=list)
    non_goals: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    subplans: list[SubplanDraftInput] = Field(default_factory=list)
    tickets: list[TicketDraftInput] = Field(default_factory=list)


class DevSubmissionInput(BaseModel):
    summary: str
    tests_run: list[str] = Field(default_factory=list)
    test_status: str = "passed"
    files_changed: list[str] = Field(default_factory=list)
    notes_for_qa: str = ""
    checked_criteria: list[str | int | CriterionCheckInput] = Field(default_factory=list)


class QaSubmissionInput(BaseModel):
    outcome: str  # "pass" | "fail"
    verification_summary: str
    checks_run: list[str] = Field(default_factory=list)
    failure_reason: str | None = None
    repro_steps: str | None = None
    evidence_paths: list[str] = Field(default_factory=list)
    uncheck_criteria: list[str | int] = Field(default_factory=list)


RecheckMinutes = Annotated[int, Field(ge=1, le=60 * 24 * 30)]


class BlockTicketInput(BaseModel):
    category: BlockerCategory = Field(
        default=BlockerCategory.OTHER,
        description="human_input, budget, tooling, access, external or other.",
    )
    reason: NonBlank = Field(description="What prevents progress and what must change before work can resume.")
    recheck_after_minutes: RecheckMinutes | None = Field(
        default=None, description="Minutes until the next blocker check. Defaults to the project's blocked_recheck_minutes."
    )


class BlockerCheckInput(BaseModel):
    still_blocked: bool = Field(description="True if the blocking reason still applies. False returns the ticket to its queue.")
    note: NonBlank = Field(description="What was checked and what was found.")
    recheck_after_minutes: RecheckMinutes | None = Field(
        default=None, description="Minutes until the next check when still blocked."
    )


class AlignmentSubmissionInput(BaseModel):
    outcome: str  # "aligned" | "drift"
    summary: str
    drift_findings: list[str] = Field(default_factory=list)
    reopen_ticket_keys: list[str] = Field(default_factory=list)
    remediation_tickets: list[TicketDraftInput] = Field(default_factory=list)
