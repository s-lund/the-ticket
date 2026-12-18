"""FastAPI hub serving REST API, live SSE event stream, and built React SPA."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from the_ticket.core.db import Database
from the_ticket.core.models import (
    PlanGateOverrides,
    ProjectConfig,
    TicketDraftInput,
    TicketHubError,
)
from the_ticket.core.service import TicketHubService
from the_ticket.core.setup_gen import build_harness_snippets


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
    config: dict[str, Any] | None = None


class PlanCreateBody(BaseModel):
    title: str
    raw_request: str = ""
    gate_overrides: PlanGateOverrides | None = None


class TicketCreateBody(BaseModel):
    plan_ref: str
    subplan_ref: str | None = None
    draft: TicketDraftInput


class TicketHumanUpdateBody(BaseModel):
    status: str | None = None
    tier_code: str | None = None
    title: str | None = None
    description_md: str | None = None
    acceptance_criteria: list[str] | None = None
    precondition_refs: list[str] | None = None
    actor_label: str = "Human"


class CriterionCreateBody(BaseModel):
    text: str
    actor_label: str = "Human"


class CriterionUpdateBody(BaseModel):
    checked: bool | None = None
    evidence_note: str | None = None
    text: str | None = None
    actor_label: str = "Human"


class PreconditionsUpdateBody(BaseModel):
    precondition_refs: list[str] = Field(default_factory=list)
    actor_label: str = "Human"


class StartWorkBody(BaseModel):
    worker_label: str | None = None
    reported_model: str | None = None
    reported_effort: str | None = None
    branch_or_worktree: str | None = None
    manual_lock: bool = True
    ttl_minutes: int | None = None


class StopWorkBody(BaseModel):
    reason: str = "stopped_from_ui"
    actor_label: str = "Human"


class CommentCreateBody(BaseModel):
    entity_type: Literal["plan", "subplan", "ticket"]
    entity_ref: str
    body_md: str
    author_label: str = "Human"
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


class SightingResolveBody(BaseModel):
    tier_code: str
    display_name: str | None = None
    model_pattern: str | None = None


class PlaybookUpsertBody(BaseModel):
    content_md: str
    title: str | None = None
    project_ref: str | None = None


class LeaseReleaseBody(BaseModel):
    reason: str = "human_released"
    actor_label: str = "Human"


def _frontend_dist_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "frontend" / "dist"


def create_app(db_path: str | Path | None = None) -> FastAPI:
    resolved_db = db_path or os.environ.get("THE_TICKET_DB")
    service = TicketHubService(Database(resolved_db) if resolved_db else None)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        service.db.checkpoint()

    app = FastAPI(title="the-ticket Hub API", version="0.1.0", lifespan=lifespan)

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

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "db_path": str(service.db.path)}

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
            config_patch=body.config,
        )

    @app.delete("/api/projects/{project_ref}")
    def delete_project(project_ref: str) -> dict[str, Any]:
        return service.delete_project(project_ref)

    # Board & Live SSE
    @app.get("/api/projects/{project_ref}/board")
    def get_board(project_ref: str) -> dict[str, Any]:
        return service.get_board(project_ref)

    @app.get("/api/projects/{project_ref}/events/stream")
    async def stream_project_events(
        request: Request,
        project_ref: str,
        since_seq: int = Query(default=0),
    ) -> StreamingResponse:
        # Validate project exists before opening stream
        initial_seq = since_seq or service.get_latest_event_seq(project_ref)

        async def event_generator():
            last_seq = initial_seq
            heartbeat_ticks = 0
            yield f"event: ready\ndata: {json.dumps({'seq': last_seq})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                new_events = service.list_events_since(last_seq, project_ref=project_ref)
                if new_events:
                    last_seq = new_events[-1]["seq"]
                    payload = json.dumps({"seq": last_seq, "events": new_events}, ensure_ascii=False)
                    yield f"event: board_update\ndata: {payload}\n\n"
                    heartbeat_ticks = 0
                else:
                    heartbeat_ticks += 1
                    if heartbeat_ticks >= 30:  # ~15s keepalive
                        yield ": keepalive\n\n"
                        heartbeat_ticks = 0
                await asyncio.sleep(0.5)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # Plans
    @app.post("/api/projects/{project_ref}/plans", status_code=201)
    def create_plan(project_ref: str, body: PlanCreateBody) -> dict[str, Any]:
        return service.create_plan(
            project_ref=project_ref,
            title=body.title,
            raw_request=body.raw_request,
            gate_overrides=body.gate_overrides,
            actor_type="human",
            actor_label="Human",
        )

    @app.get("/api/projects/{project_ref}/plans/{plan_ref}")
    def get_plan_detail(project_ref: str, plan_ref: str) -> dict[str, Any]:
        return service.get_plan_detail(project_ref, plan_ref)

    @app.post("/api/projects/{project_ref}/plans/{plan_ref}/approve")
    def approve_plan(project_ref: str, plan_ref: str) -> dict[str, Any]:
        return service.approve_plan(project_ref=project_ref, plan_ref=plan_ref)

    @app.patch("/api/projects/{project_ref}/plans/{plan_ref}/gates")
    def update_plan_gates(project_ref: str, plan_ref: str, body: PlanGateOverrides) -> dict[str, Any]:
        return service.update_plan_gates(project_ref=project_ref, plan_ref=plan_ref, overrides=body)

    # Tickets
    @app.post("/api/projects/{project_ref}/tickets", status_code=201)
    def create_ticket(project_ref: str, body: TicketCreateBody) -> dict[str, Any]:
        return service.create_ticket(
            project_ref=project_ref,
            plan_ref=body.plan_ref,
            subplan_ref=body.subplan_ref,
            draft=body.draft,
            actor_type="human",
            actor_label="Human",
        )

    @app.get("/api/projects/{project_ref}/tickets/{ticket_ref}")
    def get_ticket_detail(project_ref: str, ticket_ref: str) -> dict[str, Any]:
        return service.get_ticket_detail(project_ref, ticket_ref)

    @app.patch("/api/projects/{project_ref}/tickets/{ticket_ref}")
    def human_update_ticket(project_ref: str, ticket_ref: str, body: TicketHumanUpdateBody) -> dict[str, Any]:
        return service.human_update_ticket(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            status=body.status,
            tier_code=body.tier_code,
            title=body.title,
            description_md=body.description_md,
            acceptance_criteria=body.acceptance_criteria,
            precondition_refs=body.precondition_refs,
            actor_label=body.actor_label,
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
        return service.check_acceptance_criterion(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            criterion_ref=criterion_ref,
            checked=body.checked,
            evidence_note=body.evidence_note,
            text=body.text,
            actor_type="human",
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

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/start-work")
    def start_ticket_work(project_ref: str, ticket_ref: str, body: StartWorkBody) -> dict[str, Any]:
        return service.start_work(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            worker_label=body.worker_label,
            reported_model=body.reported_model,
            reported_effort=body.reported_effort,
            branch_or_worktree=body.branch_or_worktree,
            manual_lock=body.manual_lock,
            ttl_minutes=body.ttl_minutes,
            harness="web-ui",
        )

    @app.post("/api/projects/{project_ref}/tickets/{ticket_ref}/stop-work")
    def stop_ticket_work(project_ref: str, ticket_ref: str, body: StopWorkBody) -> dict[str, Any]:
        return service.stop_work(
            project_ref=project_ref,
            ticket_ref=ticket_ref,
            reason=body.reason,
            actor_type="human",
            actor_label=body.actor_label,
            force=True,
        )

    # Comments & Leases
    @app.post("/api/projects/{project_ref}/comments", status_code=201)
    def add_comment(project_ref: str, body: CommentCreateBody) -> dict[str, Any]:
        return service.add_comment(
            project_ref=project_ref,
            entity_type=body.entity_type,
            entity_ref=body.entity_ref,
            body_md=body.body_md,
            author_type="human",
            author_label=body.author_label,
            flag_blocked_human=body.flag_blocked_human,
        )

    @app.post("/api/leases/{lease_id}/release")
    def release_lease(lease_id: str, body: LeaseReleaseBody) -> dict[str, Any]:
        return service.release_lease(
            lease_id,
            reason=body.reason,
            actor_type="human",
            actor_label=body.actor_label,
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
        )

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

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"error": "not_found", "message": "API route not found"})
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
                "message": "API is running. Build frontend (`cd frontend && npm run build`) to serve the Web UI here.",
            },
        )

    return app
