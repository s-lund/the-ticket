"""FastAPI hub serving REST API, live SSE event stream, and built React SPA."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Body, FastAPI, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from the_ticket.core.db import Database
from the_ticket.core.guides import (
    guide_url,
    render_index_guide,
    render_roadmap_guide,
    render_seeding_guide,
    render_worker_guide,
)
from the_ticket.core.models import (
    AgentIdentityInput,
    AlignmentSubmissionInput,
    BlockerCategory,
    BlockerCheckInput,
    BlockTicketInput,
    CriterionCheckInput,
    DevSubmissionInput,
    Milestone,
    MilestoneCreate,
    MilestoneUpdate,
    NonBlank,
    NotFoundError,
    PlanGateOverrides,
    PlanSubmissionInput,
    ProjectConfig,
    ProjectPlan,
    ProjectPlanInput,
    QaSubmissionInput,
    SubplanDraftInput,
    TicketDraftInput,
    TicketHubError,
)
from the_ticket.core.service import TicketHubService
from the_ticket.core.setup_gen import build_harness_snippets


class GuideOptions(BaseModel):
    project: str | None = Field(default=None, description="Project slug or ID to use in examples and links.")
    format: Literal["markdown", "text"] = "markdown"

    def response(self, content: str) -> PlainTextResponse:
        return PlainTextResponse(
            content,
            media_type="text/plain" if self.format == "text" else "text/markdown",
            headers={"Content-Disposition": "inline", "Cache-Control": "no-cache"},
        )


GuideQuery = Annotated[GuideOptions, Query()]


class APIError(BaseModel):
    error: str
    message: str
    hint: str | None = None
    details: dict[str, Any] | None = None
    detail: list[dict[str, Any]] | str | None = None


class AgentIdentityBody(BaseModel):
    model: str | None = None
    effort: str | None = None
    tier_override: str | None = None
    tier: str | None = None
    session_id: str | None = None
    harness: str | None = None
    branch_or_worktree: str | None = None

    def has_agent_identity(self) -> bool:
        return any(
            v is not None and str(v).strip() != ""
            for v in (self.model, self.effort, self.tier_override, self.tier, self.session_id)
        )

    def to_identity(self, default_harness: str = "http") -> AgentIdentityInput:
        return AgentIdentityInput(
            model=self.model,
            effort=self.effort,
            tier_override=self.tier_override or self.tier,
            session_id=self.session_id,
            harness=self.harness or default_harness,
            branch_or_worktree=self.branch_or_worktree,
            allow_env_fallback=False,
        )


class WorkListBody(AgentIdentityBody):
    stage: Literal["planning", "dev", "qa", "alignment", "blocked"] | None = None


class ProjectCreateBody(BaseModel):
    name: str
    repo_path: str
    slug: str | None = None
    description: str = ""
    config: ProjectConfig | None = None


class ProjectUpdateBody(BaseModel):
    name: str | None = None
    description: str | None = None
    repo_path: str | None = None
    config: ProjectConfig | None = None


class PlanCreateBody(BaseModel):
    title: str
    raw_request: str = ""
    milestone_ref: NonBlank | None = Field(default=None, description="Link to a milestone without a plan, by key or ID.")
    gate_overrides: PlanGateOverrides | None = None
    require_plan_approval: bool | None = None
    require_final_approval: bool | None = None
    align_subplans: bool | None = None
    actor_type: Literal["human", "agent"] = "human"
    actor_label: str | None = None


class PlanSubmitBody(AgentIdentityBody):
    title: str | None = None
    spec_md: str
    goals: list[str] = Field(default_factory=list)
    non_goals: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    subplans: list[SubplanDraftInput] = Field(default_factory=list)
    tickets: list[TicketDraftInput] = Field(default_factory=list)


class TicketCreateBody(BaseModel):
    plan_ref: str
    subplan_ref: str | None = None
    draft: TicketDraftInput
    actor_type: Literal["human", "agent"] = "human"
    actor_label: str | None = None


class TicketHumanUpdateBody(BaseModel):
    milestone_ref: NonBlank | None = Field(
        default=None, description="Set a milestone key or ID, send null to unassign, or omit to keep unchanged."
    )
    status: str | None = None
    tier_code: str | None = None
    title: str | None = None
    description_md: str | None = None
    acceptance_criteria: list[str] | None = None
    precondition_refs: list[str] | None = None
    blocked_reason: str | None = Field(
        default=None, description="Required with status 'blocked'. Also edits the reason of a blocked ticket."
    )
    blocked_category: BlockerCategory | None = None
    recheck_after_minutes: Annotated[int, Field(ge=1, le=60 * 24 * 30)] | None = None
    actor_label: str = "Human"


class BlockTicketBody(AgentIdentityBody, BlockTicketInput):
    """Send model, effort and session_id as an agent, or actor_type and actor_label without an identity."""

    actor_type: Literal["human", "agent"] = "human"
    actor_label: str | None = None


class BlockerCheckBody(AgentIdentityBody, BlockerCheckInput):
    actor_type: Literal["human", "agent"] = "human"
    actor_label: str | None = None


class UnblockBody(AgentIdentityBody):
    note: NonBlank = Field(description="What changed so the ticket can continue.")
    status: Literal["draft", "ready", "rework", "ready_for_qa"] | None = Field(
        default=None, description="Queue to return to. Omit to resume the status the ticket had when it was blocked."
    )
    actor_type: Literal["human", "agent"] = "human"
    actor_label: str | None = None


class TicketClaimBody(AgentIdentityBody):
    stage: Literal["dev", "qa"] = "dev"
    allow_self_qa: bool = False
    ttl_minutes: int | None = None
    manual_lock: bool = False


class DevSubmitBody(AgentIdentityBody):
    summary: str
    tests_run: list[str] = Field(default_factory=list)
    test_status: str = "passed"
    files_changed: list[str] = Field(default_factory=list)
    notes_for_qa: str = ""
    checked_criteria: list[str | int | CriterionCheckInput] = Field(default_factory=list)


class QaSubmitBody(AgentIdentityBody):
    outcome: str
    verification_summary: str
    checks_run: list[str] = Field(default_factory=list)
    failure_reason: str | None = None
    repro_steps: str | None = None
    evidence_paths: list[str] = Field(default_factory=list)
    uncheck_criteria: list[str | int] = Field(default_factory=list)


class AlignmentSubmitBody(AgentIdentityBody):
    outcome: str
    summary: str
    drift_findings: list[str] = Field(default_factory=list)
    reopen_ticket_keys: list[str] = Field(default_factory=list)
    remediation_tickets: list[TicketDraftInput] = Field(default_factory=list)


class CriterionCreateBody(BaseModel):
    text: str
    actor_label: str = "Human"


class CriterionUpdateBody(AgentIdentityBody):
    checked: bool | None = None
    evidence_note: str | None = None
    text: str | None = None
    actor_label: str = "Human"


class PreconditionsUpdateBody(BaseModel):
    precondition_refs: list[str] = Field(default_factory=list)
    actor_label: str = "Human"


class StartWorkBody(AgentIdentityBody):
    worker_label: str | None = None
    reported_model: str | None = None
    reported_effort: str | None = None
    manual_lock: bool | None = None
    ttl_minutes: int | None = None


class StopWorkBody(AgentIdentityBody):
    reason: str = "stopped_from_ui"
    actor_label: str = "Human"
    force: bool | None = None


class CommentCreateBody(BaseModel):
    entity_type: Literal["plan", "subplan", "ticket"]
    entity_ref: str
    body_md: str
    author_type: Literal["human", "agent"] = "human"
    author_label: str | None = None
    flag_blocked_human: bool = False


class TierUpdateBody(BaseModel):
    name: str | None = None
    color: str | None = None
    description: str | None = None
    sizing_guidance: str | None = None


class MappingUpsertBody(BaseModel):
    model_pattern: str
    display_name: str
    effort_level: str
    tier_code: str
    priority: int = 100
    notes: str = ""
    category: Literal["proprietary", "open_source", "custom"] | None = None


class MatrixResetBody(BaseModel):
    replace_all: bool = True


class SightingResolveBody(BaseModel):
    tier_code: str
    display_name: str | None = None
    model_pattern: str | None = None


class PlaybookUpsertBody(BaseModel):
    content_md: str
    title: str | None = None
    project_ref: str | None = None


class LeaseHeartbeatBody(BaseModel):
    extend_minutes: int | None = None


class LeaseReleaseBody(BaseModel):
    reason: str = "human_released"
    actor_type: Literal["human", "agent"] = "human"
    actor_label: str | None = None


def _resolve_hub_base_url(request: Request) -> str:
    """Derive the externally reachable hub base URL from the incoming HTTP request."""
    forwarded_host = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    forwarded_prefix = request.headers.get("x-forwarded-prefix", "").split(",")[0].strip().rstrip("/")
    if forwarded_host:
        scheme = forwarded_proto or request.url.scheme or "http"
        return f"{scheme}://{forwarded_host}{forwarded_prefix}".rstrip("/")
    base = str(request.base_url).rstrip("/")
    if forwarded_proto and "://" in base:
        _, rest = base.split("://", 1)
        base = f"{forwarded_proto}://{rest}"
    if forwarded_prefix and not base.endswith(forwarded_prefix):
        base = f"{base}{forwarded_prefix}"
    return base.rstrip("/")


def _frontend_dist_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "frontend" / "dist"


def create_app(db_path: str | Path | None = None) -> FastAPI:
    resolved_db = db_path or os.environ.get("THE_TICKET_DB")
    service = TicketHubService(Database(resolved_db) if resolved_db else None)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        service.db.checkpoint()

    roadmap_tag = "Project plan and milestones"
    app = FastAPI(
        title="the-ticket Hub API", version="0.1.0", lifespan=lifespan,
        description="Start at the [documentation hub](./guides/index.md?format=text) for agent workflows, "
                    "examples and the [roadmap walkthrough](./guides/roadmap.md?format=text). "
                    "Use a project slug or ID for `project_ref`.",
        responses={422: {"model": APIError, "description": "Invalid request or workflow data"}},
        openapi_tags=[{
            "name": roadmap_tag,
            "description": "Each project or product has one **project plan** (roadmap). PUT its goals, then POST "
                           "ordered **milestones** (work packages). Set `plan_ref` to link an execution plan and "
                           "include its unassigned tickets. New tickets inherit the link by default. Individual "
                           "ticket assignments can span plans. Grouping preserves dependencies, leases and approvals.",
        }],
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:4242",
            "http://localhost:4242",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.service = service

    @app.exception_handler(TicketHubError)
    async def ticket_hub_error_handler(_request: Request, exc: TicketHubError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Preserve FastAPI's field-level detail for existing clients.
        errors = exc.errors()
        message = ". ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in errors)
        return JSONResponse(status_code=422, content={
            "error": "validation_error", "message": message, "detail": jsonable_encoder(errors),
        })

    @app.exception_handler(405)
    async def method_not_allowed(_request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, headers=exc.headers, content={
            "error": "method_not_allowed", "message": exc.detail, "detail": exc.detail,
        })

    @app.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        return {
            "status": "ok", "db_path": str(service.db.path),
            "documentation_url": guide_url(_resolve_hub_base_url(request)),
        }

    # Keep one canonical document in OpenAPI. Common discovery URLs serve the same content.
    guide_responses = {200: {"content": {
        "text/markdown": {"schema": {"type": "string"}},
        "text/plain": {"schema": {"type": "string"}},
    }}}

    @app.get("/llms.txt", include_in_schema=False)
    @app.get("/guides", include_in_schema=False)
    @app.get("/guides/", include_in_schema=False)
    @app.get("/guides/index.md", tags=["Guides"], response_class=Response, responses=guide_responses)
    def documentation_hub(request: Request, options: GuideQuery) -> PlainTextResponse:
        """Start here for all ticketing tasks. Use format=text to read the Markdown in a browser."""
        return options.response(render_index_guide(_resolve_hub_base_url(request), options.project))

    @app.get("/guides/roadmap.md", tags=["Guides", roadmap_tag], response_class=Response, responses=guide_responses)
    def get_roadmap_guide(request: Request, options: GuideQuery) -> PlainTextResponse:
        """Read a worked example of project plans, milestones and ticket assignment."""
        return options.response(render_roadmap_guide(_resolve_hub_base_url(request), options.project))

    @app.get("/guides/seeding.md", tags=["Guides"], response_class=Response, responses=guide_responses)
    def get_seeding_guide(request: Request, options: GuideQuery) -> PlainTextResponse:
        """Plan work and submit a dependency graph."""
        return options.response(render_seeding_guide(
            _resolve_hub_base_url(request), tiers=service.list_tiers(), project_slug=options.project,
        ))

    @app.get("/guides/worker.md", tags=["Guides"], response_class=Response, responses=guide_responses)
    def get_worker_guide(request: Request, options: GuideQuery) -> PlainTextResponse:
        """Claim work and submit Dev, QA or alignment evidence."""
        return options.response(render_worker_guide(
            _resolve_hub_base_url(request), tiers=service.list_tiers(), project_slug=options.project,
        ))

    # Projects
    @app.get("/api/projects")
    def list_projects() -> list[dict[str, Any]]:
        return service.list_projects()

    @app.post("/api/projects", status_code=201)
    def create_project(body: ProjectCreateBody) -> dict[str, Any]:
        return service.create_project(
            name=body.name,
            repo_path=body.repo_path,
            slug=body.slug,
            description=body.description,
            config=body.config,
        )

    @app.patch("/api/projects/{project_ref}")
    def update_project(project_ref: str, body: ProjectUpdateBody) -> dict[str, Any]:
        return service.update_project(
            project_ref,
            name=body.name,
            description=body.description,
            repo_path=body.repo_path,
            config_patch=body.config.model_dump(exclude_unset=True) if body.config else None,
        )

    @app.delete("/api/projects/{project_ref}")
    def delete_project(project_ref: str) -> dict[str, Any]:
        return service.delete_project(project_ref)

    @app.get("/api/projects/{project_ref}/project-plan", tags=[roadmap_tag], response_model=ProjectPlan)
    def get_project_plan(project_ref: str) -> dict[str, Any]:
        """Read goals, ordered milestones and unassigned ticket keys. Totals include unassigned tickets.

        A new project has an empty roadmap with a default title and null timestamps until the first PUT.
        """
        return service.get_project_plan(project_ref)

    @app.put("/api/projects/{project_ref}/project-plan", tags=[roadmap_tag], response_model=ProjectPlan)
    def put_project_plan(project_ref: str, body: ProjectPlanInput) -> dict[str, Any]:
        """Set or replace the title, overview and goals. Omitted overview and goals reset to empty.

        Milestones, tickets and execution plans are preserved.
        """
        return service.put_project_plan(project_ref, body)

    @app.get("/api/projects/{project_ref}/milestones", tags=[roadmap_tag], response_model=list[Milestone])
    def list_milestones(project_ref: str) -> list[dict[str, Any]]:
        """List work packages by ascending sort_order, then creation order."""
        return service.get_project_plan(project_ref)["milestones"]

    @app.post("/api/projects/{project_ref}/milestones", tags=[roadmap_tag], response_model=Milestone, status_code=201)
    def create_milestone(project_ref: str, body: MilestoneCreate) -> dict[str, Any]:
        """Create a work package, appending by default. Save the returned key (e.g. MS-1) for ticket drafts.

        Set plan_ref to link a plan and include its unassigned tickets. Explicit ticket_refs instead
        define the exact membership and can include tickets from any plan in this project.
        """
        return service.create_milestone(project_ref, body)

    @app.get("/api/projects/{project_ref}/milestones/{milestone_ref}", tags=[roadmap_tag], response_model=Milestone)
    def get_milestone(project_ref: str, milestone_ref: str) -> dict[str, Any]:
        """Read by key or ID. Empty and draft/ready-only milestones are planned.

        A nonempty milestone is done when every ticket is done. All other cases are in_progress.
        """
        return service.get_milestone(project_ref, milestone_ref)

    @app.patch("/api/projects/{project_ref}/milestones/{milestone_ref}", tags=[roadmap_tag], response_model=Milestone)
    def update_milestone(project_ref: str, milestone_ref: str, body: MilestoneUpdate) -> dict[str, Any]:
        """Change only supplied fields. Send target_date as null to clear it.

        Set plan_ref to link a plan and include its unassigned tickets, or null to unlink and keep tickets.
        A plan already linked elsewhere returns 409. Supplying ticket_refs replaces the full membership
        atomically, overriding automatic inclusion. Use PATCH /tickets/{ticket_ref} with
        {"milestone_ref":"MS-1"} to add just one ticket, or {"milestone_ref":null} to remove one.
        """
        return service.update_milestone(project_ref, milestone_ref, body)

    @app.delete("/api/projects/{project_ref}/milestones/{milestone_ref}", tags=[roadmap_tag])
    def delete_milestone(project_ref: str, milestone_ref: str) -> dict[str, Any]:
        """Remove the milestone. Its plan and tickets stay on the board with their workflow states intact."""
        return service.delete_milestone(project_ref, milestone_ref)

    # Board, Agent Onboarding (Prime / Work) & Live SSE
    @app.get("/api/projects/{project_ref}/board")
    def get_board(project_ref: str) -> dict[str, Any]:
        return service.get_board(project_ref)

    @app.post("/api/projects/{project_ref}/prime")
    def prime_project_post(
        project_ref: str,
        body: AgentIdentityBody = Body(default_factory=AgentIdentityBody),
    ) -> dict[str, Any]:
        """Resolve identity and find work. Check ok before using queues and next_action."""
        return service.prime(project_ref=project_ref, identity=body.to_identity())

    @app.get("/api/projects/{project_ref}/prime")
    def prime_project_get(
        project_ref: str, identity: Annotated[AgentIdentityBody, Query()],
    ) -> dict[str, Any]:
        """Same as POST prime, with identity fields in the query string."""
        return service.prime(project_ref=project_ref, identity=identity.to_identity())

    @app.post("/api/projects/{project_ref}/work")
    def list_work_post(
        project_ref: str,
        body: WorkListBody = Body(default_factory=WorkListBody),
    ) -> dict[str, Any]:
        """List eligible work, optionally by stage. Unresolved identities return 403."""
        return service.list_work(project_ref=project_ref, identity=body.to_identity(), stage=body.stage)

    @app.get("/api/projects/{project_ref}/work")
    def list_work_get(
        project_ref: str, query: Annotated[WorkListBody, Query()],
    ) -> dict[str, Any]:
        """Same as POST work, with identity and optional stage in the query string."""
        return service.list_work(project_ref=project_ref, identity=query.to_identity(), stage=query.stage)

    def _resolve_initial_sse_seq(
        request: Request,
        project_ref: str | None,
        since_seq: int | None,
    ) -> int:
        latest = service.get_latest_event_seq(project_ref)
        last_event_id = request.headers.get("last-event-id")
        if last_event_id is not None:
            try:
                parsed = int(last_event_id.strip())
                if parsed >= 0:
                    return parsed
            except ValueError:
                pass
        if since_seq is not None and since_seq >= 0:
            return since_seq
        return latest

    def _build_sse_response(
        request: Request,
        project_ref: str | None,
        since_seq: int | None,
    ) -> StreamingResponse:
        initial_seq = _resolve_initial_sse_seq(request, project_ref, since_seq)

        async def event_generator():
            last_seq = initial_seq
            heartbeat_ticks = 0
            lease_check_ticks = 0
            yield f"retry: 2000\nid: {last_seq}\nevent: ready\ndata: {json.dumps({'seq': last_seq})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    if lease_check_ticks == 0:
                        await asyncio.to_thread(service.expire_stale_leases_if_due, project_ref)
                    lease_check_ticks = (lease_check_ticks + 1) % 12  # ~4.8s

                    new_events = await asyncio.to_thread(service.list_events_since, last_seq, project_ref)
                except NotFoundError:
                    yield f"event: project_deleted\ndata: {json.dumps({'project_ref': project_ref})}\n\n"
                    break
                if new_events:
                    last_seq = new_events[-1]["seq"]
                    payload = json.dumps({"seq": last_seq, "events": new_events}, ensure_ascii=False)
                    yield f"id: {last_seq}\nevent: board_update\ndata: {payload}\n\n"
                    heartbeat_ticks = 0
                else:
                    heartbeat_ticks += 1
                    if heartbeat_ticks >= 38:  # ~15s keepalive
                        yield ": keepalive\n\n"
                        heartbeat_ticks = 0
                await asyncio.sleep(0.4)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/events/stream")
    async def stream_global_events(
        request: Request,
        since_seq: int | None = Query(default=None),
    ) -> StreamingResponse:
        return _build_sse_response(request, None, since_seq)

    @app.get("/api/projects/{project_ref}/events/stream")
    async def stream_project_events(
        request: Request,
        project_ref: str,
        since_seq: int | None = Query(default=None),
    ) -> StreamingResponse:
        return _build_sse_response(request, project_ref, since_seq)

    # Plans
    @app.post("/api/projects/{project_ref}/plans", status_code=201)
    def create_plan(project_ref: str, body: PlanCreateBody) -> dict[str, Any]:
        merged_overrides: dict[str, Any] = (
            body.gate_overrides.model_dump(exclude_none=True) if body.gate_overrides else {}
        )
        if body.require_plan_approval is not None:
            merged_overrides["require_plan_approval"] = body.require_plan_approval
        if body.require_final_approval is not None:
            merged_overrides["require_final_approval"] = body.require_final_approval
        if body.align_subplans is not None:
            merged_overrides["align_subplans"] = body.align_subplans
        effective_overrides = PlanGateOverrides(**merged_overrides) if merged_overrides else None
        actor_label = body.actor_label or ("Agent (HTTP)" if body.actor_type == "agent" else "Human")
        return service.create_plan(
            project_ref=project_ref,
            title=body.title,
            raw_request=body.raw_request,
            milestone_ref=body.milestone_ref,
            gate_overrides=effective_overrides,
            actor_type=body.actor_type,
            actor_label=actor_label,
        )

    @app.get("/api/projects/{project_ref}/plans/{plan_ref}")
    def get_plan_detail(project_ref: str, plan_ref: str) -> dict[str, Any]:
        return service.get_plan_detail(project_ref, plan_ref)

    @app.post("/api/projects/{project_ref}/plans/{plan_ref}/claim-planning")
    def claim_plan_planning(
        project_ref: str,
        plan_ref: str,
        body: AgentIdentityBody = Body(default_factory=AgentIdentityBody),
    ) -> dict[str, Any]:
        return service.claim_planning(
            plan_ref=plan_ref,
            project_ref=project_ref,
            identity=body.to_identity("http"),
        )

    @app.post("/api/projects/{project_ref}/plans/{plan_ref}/submit")
    def submit_plan(project_ref: str, plan_ref: str, body: PlanSubmitBody) -> dict[str, Any]:
        return service.submit_plan(
            plan_ref=plan_ref,
            project_ref=project_ref,
            submission=PlanSubmissionInput(
                title=body.title,
                spec_md=body.spec_md,
                goals=body.goals,
                non_goals=body.non_goals,
                acceptance_criteria=body.acceptance_criteria,
                subplans=body.subplans,
                tickets=body.tickets,
            ),
            identity=body.to_identity("http"),
        )

    @app.post("/api/projects/{project_ref}/plans/{plan_ref}/approve")
    def approve_plan(project_ref: str, plan_ref: str) -> dict[str, Any]:
        return service.approve_plan(project_ref=project_ref, plan_ref=plan_ref)

    @app.patch("/api/projects/{project_ref}/plans/{plan_ref}/gates")
    def update_plan_gates(project_ref: str, plan_ref: str, body: PlanGateOverrides) -> dict[str, Any]:
        return service.update_plan_gates(project_ref=project_ref, plan_ref=plan_ref, overrides=body)

    # Tickets
    @app.post("/api/projects/{project_ref}/tickets", status_code=201)
    def create_ticket(project_ref: str, body: TicketCreateBody) -> dict[str, Any]:
        """Add a ticket with a title and at least one acceptance criterion to an execution plan.

        Use draft.milestone_ref and draft.subplan_ref for existing keys or IDs. Top-level subplan_ref
        is also accepted and must refer to the same subplan if both are supplied.
        """
        actor_label = body.actor_label or ("Agent (HTTP)" if body.actor_type == "agent" else "Human")
        return service.create_ticket(
            project_ref=project_ref,
            plan_ref=body.plan_ref,
            subplan_ref=body.subplan_ref,
            draft=body.draft,
            actor_type=body.actor_type,
            actor_label=actor_label,
        )

    @app.get("/api/projects/{project_ref}/tickets/{ticket_ref}")
    def get_ticket_detail(project_ref: str, ticket_ref: str) -> dict[str, Any]:
        return service.get_ticket_detail(project_ref, ticket_ref)

    @app.patch("/api/projects/{project_ref}/tickets/{ticket_ref}")
    def human_update_ticket(project_ref: str, ticket_ref: str, body: TicketHumanUpdateBody) -> dict[str, Any]:
        """Edit a ticket. Set milestone_ref to a project milestone key or ID to move it, or null to unassign."""
        return service.human_update_ticket(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            **body.model_dump(exclude_unset=True),
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/criteria", status_code=201)
    def add_ticket_criterion(project_ref: str, ticket_ref: str, body: CriterionCreateBody) -> dict[str, Any]:
        return service.add_acceptance_criterion(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            text=body.text,
            actor_type="human",
            actor_label=body.actor_label,
        )

    @app.patch("/api/projects/{project_ref}/tickets/{ticket_ref}/criteria/{criterion_ref}")
    def update_ticket_criterion(
        project_ref: str, ticket_ref: str, criterion_ref: str, body: CriterionUpdateBody
    ) -> dict[str, Any]:
        ident = body.to_identity("http") if body.has_agent_identity() else None
        return service.check_acceptance_criterion(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            criterion_ref=criterion_ref,
            checked=body.checked,
            evidence_note=body.evidence_note,
            text=body.text,
            identity=ident,
            actor_type="agent" if ident is not None else "human",
            actor_label=body.actor_label,
        )

    @app.delete("/api/projects/{project_ref}/tickets/{ticket_ref}/criteria/{criterion_ref}")
    def delete_ticket_criterion(
        project_ref: str, ticket_ref: str, criterion_ref: str, actor_label: str = Query(default="Human")
    ) -> dict[str, Any]:
        return service.delete_acceptance_criterion(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            criterion_ref=criterion_ref,
            actor_type="human",
            actor_label=actor_label,
        )

    @app.put("/api/projects/{project_ref}/tickets/{ticket_ref}/preconditions")
    def update_ticket_preconditions(
        project_ref: str, ticket_ref: str, body: PreconditionsUpdateBody
    ) -> dict[str, Any]:
        return service.set_ticket_preconditions(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            precondition_refs=body.precondition_refs,
            actor_type="human",
            actor_label=body.actor_label,
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/claim")
    def claim_ticket(project_ref: str, ticket_ref: str, body: TicketClaimBody) -> dict[str, Any]:
        return service.claim_ticket(
            ticket_ref=ticket_ref,
            stage=body.stage,
            project_ref=project_ref,
            identity=body.to_identity("http"),
            allow_self_qa=body.allow_self_qa,
            ttl_minutes=body.ttl_minutes,
            manual_lock=body.manual_lock,
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/start-work")
    def start_ticket_work(project_ref: str, ticket_ref: str, body: StartWorkBody) -> dict[str, Any]:
        use_agent = body.has_agent_identity()
        ident = body.to_identity("http") if use_agent else None
        effective_manual = body.manual_lock if body.manual_lock is not None else (not use_agent)
        return service.start_work(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            identity=ident,
            worker_label=body.worker_label,
            reported_model=body.reported_model,
            reported_effort=body.reported_effort,
            branch_or_worktree=body.branch_or_worktree,
            manual_lock=effective_manual,
            ttl_minutes=body.ttl_minutes,
            harness=(body.harness or "http") if use_agent else "web-ui",
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/stop-work")
    def stop_ticket_work(
        project_ref: str,
        ticket_ref: str,
        body: StopWorkBody = Body(default_factory=StopWorkBody),
    ) -> dict[str, Any]:
        use_agent = body.has_agent_identity()
        ident = body.to_identity("http") if use_agent else None
        return service.stop_work(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            reason=body.reason,
            identity=ident,
            actor_type="agent" if use_agent else "human",
            actor_label=body.actor_label,
            force=body.force if body.force is not None else (not use_agent),
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/submit-dev")
    def submit_ticket_dev(project_ref: str, ticket_ref: str, body: DevSubmitBody) -> dict[str, Any]:
        return service.submit_dev(
            ticket_ref=ticket_ref,
            project_ref=project_ref,
            submission=DevSubmissionInput(
                summary=body.summary,
                tests_run=body.tests_run,
                test_status=body.test_status,
                files_changed=body.files_changed,
                notes_for_qa=body.notes_for_qa,
                checked_criteria=body.checked_criteria,
            ),
            identity=body.to_identity("http"),
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/submit-qa")
    def submit_ticket_qa(project_ref: str, ticket_ref: str, body: QaSubmitBody) -> dict[str, Any]:
        return service.submit_qa(
            ticket_ref=ticket_ref,
            project_ref=project_ref,
            submission=QaSubmissionInput(
                outcome=body.outcome,
                verification_summary=body.verification_summary,
                checks_run=body.checks_run,
                failure_reason=body.failure_reason,
                repro_steps=body.repro_steps,
                evidence_paths=body.evidence_paths,
                uncheck_criteria=body.uncheck_criteria,
            ),
            identity=body.to_identity("http"),
        )

    # Blocked tickets
    def _blocker_actor(body: BlockTicketBody | BlockerCheckBody | UnblockBody) -> dict[str, Any]:
        if body.has_agent_identity():
            return {"identity": body.to_identity("http"), "actor_type": "agent", "actor_label": "Agent (HTTP)"}
        label = body.actor_label or ("Agent (HTTP)" if body.actor_type == "agent" else "Human")
        return {"identity": None, "actor_type": body.actor_type, "actor_label": label}

    @app.get("/api/projects/{project_ref}/blocked")
    def list_blocked_tickets(project_ref: str, due: bool = False) -> dict[str, Any]:
        """List blocked tickets with their reason and check schedule. due=true lists only checks that are due."""
        return service.list_blocked(project_ref=project_ref, due_only=due)

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/block")
    def block_ticket(project_ref: str, ticket_ref: str, body: BlockTicketBody) -> dict[str, Any]:
        """Move a ticket to 'blocked' with a category and reason. Releases the active lease.

        An agent holding the lease sends its identity. Blocking a blocked ticket updates its reason.
        """
        return service.block_ticket(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            block=BlockTicketInput(
                category=body.category, reason=body.reason, recheck_after_minutes=body.recheck_after_minutes
            ),
            **_blocker_actor(body),
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/blocker-check")
    def check_ticket_blocker(project_ref: str, ticket_ref: str, body: BlockerCheckBody) -> dict[str, Any]:
        """Record whether the blocking reason still applies. still_blocked=false returns the ticket to its queue."""
        return service.check_blocker(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            check=BlockerCheckInput(
                still_blocked=body.still_blocked, note=body.note, recheck_after_minutes=body.recheck_after_minutes
            ),
            **_blocker_actor(body),
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/unblock")
    def unblock_ticket(project_ref: str, ticket_ref: str, body: UnblockBody) -> dict[str, Any]:
        """Clear the blocker and return the ticket to the queue it was blocked from, or to status."""
        return service.unblock_ticket(
            project_ref=project_ref, ticket_ref=ticket_ref, note=body.note, status=body.status, **_blocker_actor(body)
        )

    # Subplan / Plan Alignment
    @app.post("/api/projects/{project_ref}/alignment/{entity_type}/{entity_ref}/claim")
    def claim_alignment(
        project_ref: str,
        entity_type: Literal["subplan", "plan"],
        entity_ref: str,
        body: AgentIdentityBody = Body(default_factory=AgentIdentityBody),
    ) -> dict[str, Any]:
        return service.claim_alignment(
            entity_type=entity_type,
            entity_ref=entity_ref,
            project_ref=project_ref,
            identity=body.to_identity("http"),
        )

    @app.post("/api/projects/{project_ref}/alignment/{entity_type}/{entity_ref}/submit")
    def submit_alignment(
        project_ref: str,
        entity_type: Literal["subplan", "plan"],
        entity_ref: str,
        body: AlignmentSubmitBody,
    ) -> dict[str, Any]:
        return service.submit_alignment(
            entity_type=entity_type,
            entity_ref=entity_ref,
            project_ref=project_ref,
            submission=AlignmentSubmissionInput(
                outcome=body.outcome,
                summary=body.summary,
                drift_findings=body.drift_findings,
                reopen_ticket_keys=body.reopen_ticket_keys,
                remediation_tickets=body.remediation_tickets,
            ),
            identity=body.to_identity("http"),
        )

    # Comments & Leases
    @app.post("/api/projects/{project_ref}/comments", status_code=201)
    def add_comment(project_ref: str, body: CommentCreateBody) -> dict[str, Any]:
        author_label = body.author_label or ("Agent (HTTP)" if body.author_type == "agent" else "Human")
        return service.add_comment(
            project_ref=project_ref,
            entity_type=body.entity_type,
            entity_ref=body.entity_ref,
            body_md=body.body_md,
            author_type=body.author_type,
            author_label=author_label,
            flag_blocked_human=body.flag_blocked_human,
        )

    @app.post("/api/leases/{lease_id}/heartbeat")
    def heartbeat_lease(
        lease_id: str,
        body: LeaseHeartbeatBody = Body(default_factory=LeaseHeartbeatBody),
    ) -> dict[str, Any]:
        return service.heartbeat_lease(lease_id, extend_minutes=body.extend_minutes)

    @app.post("/api/leases/{lease_id}/release")
    def release_lease(
        lease_id: str,
        body: LeaseReleaseBody = Body(default_factory=LeaseReleaseBody),
    ) -> dict[str, Any]:
        actor_label = body.actor_label or ("Agent (HTTP)" if body.actor_type == "agent" else "Human")
        return service.release_lease(
            lease_id,
            reason=body.reason,
            actor_type=body.actor_type,
            actor_label=actor_label,
        )

    # Capability Tiers & (Model, Effort) Matrix
    @app.get("/api/tiers")
    def list_tiers() -> list[dict[str, Any]]:
        return service.list_tiers()

    @app.patch("/api/tiers/{tier_code}")
    def update_tier(tier_code: str, body: TierUpdateBody) -> dict[str, Any]:
        return service.update_tier(
            tier_code,
            name=body.name,
            color=body.color,
            description=body.description,
            sizing_guidance=body.sizing_guidance,
        )

    @app.get("/api/matrix")
    def list_matrix() -> list[dict[str, Any]]:
        return service.list_model_mappings()

    @app.put("/api/matrix")
    def upsert_matrix(body: MappingUpsertBody) -> dict[str, Any]:
        return service.upsert_model_mapping(
            model_pattern=body.model_pattern,
            display_name=body.display_name,
            effort_level=body.effort_level,
            tier_code=body.tier_code,
            priority=body.priority,
            notes=body.notes,
            category=body.category,
        )

    @app.post("/api/matrix/reset")
    def reset_matrix(body: MatrixResetBody | None = None) -> list[dict[str, Any]]:
        replace_all = body.replace_all if body is not None else True
        return service.reset_model_mappings(replace_all=replace_all)

    @app.delete("/api/matrix/{mapping_id}")
    def delete_matrix(mapping_id: str) -> dict[str, Any]:
        return service.delete_model_mapping(mapping_id)

    @app.get("/api/sightings")
    def list_sightings(include_resolved: bool = False) -> list[dict[str, Any]]:
        return service.list_unmapped_sightings(include_resolved=include_resolved)

    @app.post("/api/sightings/{sighting_id}/resolve")
    def resolve_sighting(sighting_id: str, body: SightingResolveBody) -> dict[str, Any]:
        return service.resolve_unmapped_sighting(
            sighting_id,
            tier_code=body.tier_code,
            display_name=body.display_name,
            model_pattern=body.model_pattern,
        )

    # Playbooks & Harness Setup
    @app.get("/api/playbooks")
    def list_playbooks(project_ref: str | None = None) -> list[dict[str, Any]]:
        return service.list_playbooks(project_ref=project_ref)

    @app.get("/api/playbooks/{stage_key}")
    def get_playbook(stage_key: str, project_ref: str | None = None) -> dict[str, Any]:
        return service.get_playbook(stage_key, project_ref=project_ref)

    @app.put("/api/playbooks/{stage_key}")
    def upsert_playbook(stage_key: str, body: PlaybookUpsertBody) -> dict[str, Any]:
        return service.upsert_playbook(
            stage_key=stage_key,
            content_md=body.content_md,
            title=body.title,
            project_ref=body.project_ref,
        )

    @app.delete("/api/playbooks/{stage_key}")
    def reset_playbook(stage_key: str, project_ref: str = Query(...)) -> dict[str, Any]:
        return service.reset_project_playbook(project_ref, stage_key)

    @app.get("/api/setup/harnesses")
    def get_harness_setup(repo_path: str | None = None) -> list[dict[str, Any]]:
        return build_harness_snippets(project_repo_path=repo_path)

    # Serve built React SPA when present
    dist_dir = _frontend_dist_dir()
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    # A catch-all GET route would turn unknown POST/PUT paths into 405s and mask
    # method errors on real API paths. Fall back to the SPA only after routing.
    @app.exception_handler(404)
    def route_not_found(request: Request, _exc: HTTPException):
        path = request.scope["path"].removeprefix(request.scope.get("root_path", "")).lstrip("/")
        if request.method == "GET" and path.split("/", 1)[0] not in {"api", "guides", "assets"}:
            return serve_spa(request, path)
        error = NotFoundError("Route not found.", hint=f"Start at {guide_url(_resolve_hub_base_url(request))}")
        return JSONResponse(status_code=error.http_status, content=error.to_dict())

    @app.get("/", include_in_schema=False)
    def home(request: Request):
        return serve_spa(request, "")

    def serve_spa(request: Request, full_path: str):
        index_file = dist_dir / "index.html"
        if index_file.is_file():
            requested = dist_dir / full_path
            if full_path and requested.is_file() and dist_dir in requested.resolve().parents:
                return FileResponse(str(requested))
            return FileResponse(str(index_file))
        return JSONResponse(
            status_code=200,
            content={
                "name": "the-ticket",
                "documentation_url": guide_url(_resolve_hub_base_url(request)),
                "message": "API is running. Build frontend (`cd frontend && npm run build`) to serve the Web UI here.",
            },
        )

    return app
