"""Agent- and human-friendly Typer CLI for the-ticket."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal, TypeVar

import typer
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from the_ticket.core.db import Database
from the_ticket.core.models import (
    AgentIdentityInput,
    AlignmentSubmissionInput,
    BlockerCategory,
    BlockerCheckInput,
    BlockTicketInput,
    DevSubmissionInput,
    MilestoneCreate,
    MilestoneUpdate,
    PlanGateOverrides,
    PlanSubmissionInput,
    ProjectPlanInput,
    QaSubmissionInput,
    TicketDraftInput,
    TicketHubError,
    TicketKind,
    ValidationError,
)
from the_ticket.core.service import TicketHubService
from the_ticket.core.setup_gen import build_harness_snippets

app = typer.Typer(
    name="ticket",
    help="the-ticket: Agent-first local ticketing hub CLI.",
    no_args_is_help=True,
)
project_app = typer.Typer(help="Manage registered local projects/boards.")
milestone_app = typer.Typer(help="Manage project milestones (work packages).")
plan_app = typer.Typer(help="Create, claim, submit, and approve Plans.")
align_app = typer.Typer(help="Claim and submit Subplan/Plan Alignment checks.")
lease_app = typer.Typer(help="Renew or release active agent leases.")
matrix_app = typer.Typer(help="Inspect and update the (model, thinking_effort) capability matrix.")

app.add_typer(project_app, name="project")
app.add_typer(milestone_app, name="milestone")
app.add_typer(plan_app, name="plan")
app.add_typer(align_app, name="align")
app.add_typer(lease_app, name="lease")
app.add_typer(matrix_app, name="matrix")

console = Console()
err_console = Console(stderr=True)


def _svc(db_path: str | None = None) -> TicketHubService:
    return TicketHubService(Database(db_path) if db_path else None)


def _emit(data: Any, *, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        console.print_json(json.dumps(data, ensure_ascii=False))


def _handle_error(exc: TicketHubError, *, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(exc.to_dict(), indent=2, ensure_ascii=False), err=True)
    else:
        msg = f"[bold red]{exc.code}:[/bold red] {exc.message}"
        if exc.hint:
            msg += f"\n[yellow]Hint:[/yellow] {exc.hint}"
        err_console.print(Panel(msg, title="the-ticket error", border_style="red"))
    raise typer.Exit(code=1)


def _identity(
    model: str | None,
    effort: str | None,
    tier: str | None,
    session_id: str | None,
    harness: str | None,
    branch: str | None = None,
) -> AgentIdentityInput:
    return AgentIdentityInput(
        model=model,
        effort=effort,
        tier_override=tier,
        session_id=session_id,
        harness=harness or "cli",
        branch_or_worktree=branch,
    )


def _default_repo(repo: str | None, project: str | None) -> str | None:
    if project:
        return repo
    return repo or os.getcwd()


# ----------------------------------------------------------------------
# Projects
# ----------------------------------------------------------------------
@project_app.command("create")
def project_create(
    name: str = typer.Option(..., "--name", "-n", help="Human-readable project name"),
    repo: str = typer.Option(".", "--repo", "-r", help="Local repository path"),
    slug: str | None = typer.Option(None, "--slug", help="Optional short project slug"),
    description: str = typer.Option("", "--description", "-d"),
    require_plan_approval: bool = typer.Option(False, "--require-plan-approval"),
    require_final_approval: bool = typer.Option(False, "--require-final-approval"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        from the_ticket.core.models import ProjectConfig

        cfg = ProjectConfig(
            require_plan_approval=require_plan_approval,
            require_final_approval=require_final_approval,
        )
        proj = _svc(db).create_project(
            name=name, repo_path=str(Path(repo).resolve()), slug=slug, description=description, config=cfg
        )
        if as_json:
            _emit(proj, as_json=True)
        else:
            console.print(
                f"[green]Created project[/green] [bold]{proj['name']}[/bold] "
                f"(slug: [cyan]{proj['slug']}[/cyan]) -> {proj['repo_path']}"
            )
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@project_app.command("list")
def project_list(
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    projects = _svc(db).list_projects()
    if as_json:
        _emit(projects, as_json=True)
        return
    table = Table(title="Registered Projects")
    table.add_column("Slug", style="cyan")
    table.add_column("Name", style="bold")
    table.add_column("Repo Path")
    table.add_column("Plans", justify="right")
    table.add_column("Tickets (Done/Total)", justify="right")
    table.add_column("Active Leases", justify="right")
    for p in projects:
        st = p.get("stats", {})
        table.add_row(
            p["slug"],
            p["name"],
            p["repo_path"],
            str(st.get("plan_count", 0)),
            f"{st.get('done_count', 0)}/{st.get('ticket_count', 0)}",
            str(st.get("active_leases", 0)),
        )
    console.print(table)


Payload = TypeVar("Payload", bound=BaseModel)


def _read_payload(path: Path, model: type[Payload]) -> Payload:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError) as exc:
        raise ValidationError(f"Cannot read {path} as {model.__name__}: {exc}") from exc


@project_app.command("plan")
def project_plan(
    project: str = typer.Option(..., "--project", "-p"),
    payload_file: Path | None = typer.Option(None, "--file", "-f", help="Replace roadmap title, overview_md and goals from JSON."),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Read the roadmap and all milestones. With --file, update the project plan."""
    try:
        service = _svc(db)
        if payload_file:
            result = service.put_project_plan(project, _read_payload(payload_file, ProjectPlanInput), actor_label="CLI")
        else:
            result = service.get_project_plan(project)
        _emit(result, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@milestone_app.command("list")
def milestone_list(
    project: str = typer.Option(..., "--project", "-p"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List milestones in delivery order."""
    try:
        _emit(_svc(db).get_project_plan(project)["milestones"], as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@milestone_app.command("show")
def milestone_show(
    key: str = typer.Argument(..., help="Milestone key or ID"),
    project: str = typer.Option(..., "--project", "-p"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show the ticket keys and progress of a work package."""
    try:
        _emit(_svc(db).get_milestone(project, key), as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@milestone_app.command("create")
def milestone_create(
    project: str = typer.Option(..., "--project", "-p"),
    payload_file: Path = typer.Option(..., "--file", "-f", help="JSON with title and optional description_md, target_date, sort_order and ticket_refs."),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Create a milestone from the same JSON as POST /milestones."""
    try:
        draft = _read_payload(payload_file, MilestoneCreate)
        _emit(_svc(db).create_milestone(project, draft, actor_label="CLI"), as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@milestone_app.command("update")
def milestone_update(
    key: str = typer.Argument(..., help="Milestone key or ID"),
    project: str = typer.Option(..., "--project", "-p"),
    payload_file: Path = typer.Option(..., "--file", "-f", help="JSON with changed fields only. ticket_refs replaces membership."),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Change a milestone from the same JSON as PATCH /milestones/{key}."""
    try:
        changes = _read_payload(payload_file, MilestoneUpdate)
        _emit(_svc(db).update_milestone(project, key, changes, actor_label="CLI"), as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@milestone_app.command("delete")
def milestone_delete(
    key: str = typer.Argument(..., help="Milestone key or ID"),
    project: str = typer.Option(..., "--project", "-p"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Remove a milestone and keep its tickets on the board."""
    try:
        _emit(_svc(db).delete_milestone(project, key, actor_label="CLI"), as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


# ----------------------------------------------------------------------
# Prime & Work Discovery
# ----------------------------------------------------------------------
@app.command("prime")
def prime_cmd(
    repo: str | None = typer.Option(None, "--repo", "-r", help="Repository path (defaults to CWD)"),
    project: str | None = typer.Option(None, "--project", "-p", help="Project slug or ID"),
    model: str | None = typer.Option(None, "--model", "-m", help="Agent model name/ID"),
    effort: str | None = typer.Option(None, "--effort", "-e", help="Thinking effort (low/medium/high/xhigh/max)"),
    tier: str | None = typer.Option(None, "--tier", "-t", help="Explicit capability tier override (T1..T4)"),
    session_id: str | None = typer.Option(None, "--session", "-s", help="Stable session ID"),
    harness: str | None = typer.Option(None, "--harness"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json", help="Emit structured JSON for agent parsing"),
) -> None:
    try:
        res = _svc(db).prime(
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, harness),
        )
        if as_json:
            _emit(res, as_json=True)
            return
        ident = res["identity"]
        proj = res["project"]
        if not res["ok"]:
            console.print(
                Panel(
                    f"[bold yellow]Identity unresolved ({ident['reason']})[/bold yellow]\n\n{res['instructions']}",
                    title=f"the-ticket · {proj['name']}",
                    border_style="yellow",
                )
            )
            return
        q = res["queues"]
        header = (
            f"[bold]{proj['name']}[/bold] ({proj['slug']})\n"
            f"Tier: [bold cyan]{ident['tier_code']} {ident['tier_name']}[/bold cyan] "
            f"(model={ident['reported_model']}, effort={ident['normalized_effort']}, source={ident['identity_source']})\n"
            f"Session: {ident['session_id']}\n\n"
            f"Eligible queues -> Planning: [bold]{len(q['planning'])}[/bold] | "
            f"Alignment: [bold]{len(q['alignment'])}[/bold] | "
            f"QA: [bold]{len(q['qa'])}[/bold] | "
            f"Dev: [bold]{len(q['dev'])}[/bold]"
        )
        if res.get("blocked"):
            header += (
                f"\nBlocked: [bold]{len(res['blocked'])}[/bold] "
                f"([bold]{res.get('blocker_checks_due', 0)}[/bold] due for a blocker check)"
            )
        if res.get("next_action"):
            na = res["next_action"]
            header += f"\n\n[green]Recommended next:[/green] {na['action']} -> {na['key']} ({na['title']})"
        if res.get("other_tiers_waiting"):
            others = ", ".join(f"{k}: {v}" for k, v in res["other_tiers_waiting"].items())
            header += f"\n[dim]Waiting in other tiers: {others}[/dim]"
        console.print(Panel(header, title="the-ticket prime", border_style="cyan"))
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("work")
def work_cmd(
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    stage: str | None = typer.Option(None, "--stage", help="Filter: planning, dev, qa, alignment, blocked"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        res = _svc(db).list_work(
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, None),
            stage=stage,
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


# ----------------------------------------------------------------------
# Plans
# ----------------------------------------------------------------------
@plan_app.command("create")
def plan_create(
    title: str = typer.Option(..., "--title"),
    request: str = typer.Option("", "--request", "-q", help="Raw goal / problem statement"),
    milestone: str | None = typer.Option(None, "--milestone", help="Link to a milestone without a plan (key or ID)"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    require_plan_approval: bool | None = typer.Option(None, "--require-plan-approval/--no-plan-approval"),
    require_final_approval: bool | None = typer.Option(None, "--require-final-approval/--no-final-approval"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        overrides = PlanGateOverrides(
            require_plan_approval=require_plan_approval,
            require_final_approval=require_final_approval,
        )
        plan = _svc(db).create_plan(
            repo_path=_default_repo(repo, project),
            project_ref=project,
            title=title,
            raw_request=request,
            milestone_ref=milestone,
            gate_overrides=overrides,
        )
        _emit(plan, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@plan_app.command("claim")
def plan_claim(
    plan_key: str = typer.Argument(..., help="Plan key (e.g. PLN-1) or ID"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        res = _svc(db).claim_planning(
            plan_ref=plan_key,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, None),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@plan_app.command("submit")
def plan_submit(
    plan_key: str = typer.Argument(..., help="Plan key (e.g. PLN-1)"),
    payload_file: Path = typer.Option(..., "--file", "-f", help="Path to JSON matching PlanSubmissionInput"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        raw = json.loads(payload_file.read_text(encoding="utf-8"))
        sub = PlanSubmissionInput(**raw)
        res = _svc(db).submit_plan(
            plan_ref=plan_key,
            submission=sub,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, None),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@plan_app.command("approve")
def plan_approve(
    plan_key: str = typer.Argument(...),
    project: str = typer.Option(..., "--project", "-p"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        res = _svc(db).approve_plan(project_ref=project, plan_ref=plan_key)
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


# ----------------------------------------------------------------------
# Ticket Create / Check / Preconditions / Claim / Submit Dev / Submit QA
# ----------------------------------------------------------------------
@app.command("create")
def create_ticket_cmd(
    plan_key: str = typer.Option(..., "--plan", help="Parent plan key (e.g. PLN-1)"),
    title: str = typer.Option(..., "--title"),
    criterion: list[str] = typer.Option(..., "--criterion", "-c", help="Acceptance criterion (repeatable, required)"),
    description: str = typer.Option("", "--description", "-d"),
    subplan: str | None = typer.Option(None, "--subplan"),
    milestone: str | None = typer.Option(None, "--milestone", help="Milestone key or ID"),
    precondition: list[str] = typer.Option([], "--precondition", help="Precondition ticket key/ID (repeatable)"),
    tier: str = typer.Option("T2", "--tier", "-t"),
    kind: TicketKind = typer.Option(TicketKind.FEATURE, "--kind"),
    file_hint: list[str] = typer.Option([], "--file-hint"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    author: str = typer.Option("CLI", "--author"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Create a standalone ticket with required acceptance criteria and optional preconditions."""
    try:
        draft = TicketDraftInput(
            title=title,
            **({"milestone_ref": milestone} if milestone is not None else {}),
            description_md=description,
            acceptance_criteria=criterion,
            file_hints=file_hint,
            kind=kind,
            tier_code=tier,
            precondition_refs=precondition,
        )
        res = _svc(db).create_ticket(
            repo_path=_default_repo(repo, project),
            project_ref=project,
            plan_ref=plan_key,
            subplan_ref=subplan,
            draft=draft,
            actor_type="human",
            actor_label=author,
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("check")
def check_criterion_cmd(
    ticket_key: str = typer.Argument(..., help="Ticket key (e.g. TKT-1)"),
    criterion: list[str] = typer.Option(
        ..., "--criterion", "-c", help="Criterion ID (ac_...), 1-based index, or exact text (repeatable)"
    ),
    uncheck: bool = typer.Option(False, "--uncheck", help="Clear checkmark instead of setting it"),
    note: str | None = typer.Option(None, "--note", help="Optional verification/evidence note"),
    human: bool = typer.Option(False, "--human", help="Act as a human instead of requiring an agent lease"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Check (or uncheck) one or more acceptance criteria on a ticket."""
    try:
        svc = _svc(db)
        ident = None if human else _identity(model, effort, tier, session_id, None)
        last_res: dict[str, Any] = {}
        for ref in criterion:
            last_res = svc.check_acceptance_criterion(
                ticket_ref=ticket_key,
                criterion_ref=ref,
                checked=not uncheck,
                evidence_note=note,
                repo_path=_default_repo(repo, project),
                project_ref=project,
                identity=ident,
                actor_type="human" if human else "agent",
                actor_label="Human" if human else "Agent",
            )
        _emit(last_res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("preconditions")
def set_preconditions_cmd(
    ticket_key: str = typer.Argument(..., help="Ticket key (e.g. TKT-2)"),
    requires: list[str] = typer.Option([], "--requires", help="Precondition ticket key/ID (repeatable)"),
    clear: bool = typer.Option(False, "--clear", help="Remove all preconditions"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    author: str = typer.Option("CLI", "--author"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Set or clear precondition tickets that must finish before development can start."""
    try:
        refs = [] if clear else requires
        res = _svc(db).set_ticket_preconditions(
            ticket_ref=ticket_key,
            precondition_refs=refs,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            actor_type="human",
            actor_label=author,
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("start-work")
def start_work_cmd(
    ticket_key: str = typer.Argument(..., help="Ticket key (e.g. TKT-1)"),
    by: str | None = typer.Option(None, "--by", help="Worker/model label for manual lock (e.g. 'Human' or 'Gemini 4 Neon')"),
    human: bool = typer.Option(False, "--human", help="Mark manually without requiring agent tier resolution"),
    branch: str | None = typer.Option(None, "--branch", help="Optional git branch or worktree"),
    no_expire: bool = typer.Option(False, "--no-expire", help="Hold lock until explicitly released"),
    ttl_minutes: int | None = typer.Option(None, "--ttl", help="Optional custom lease duration in minutes"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Mark a ticket as being worked on so no other model picks it up in parallel."""
    try:
        use_manual = human or (by is not None and not model and not tier)
        ident = None if use_manual else _identity(model, effort, tier, session_id, None, branch)
        res = _svc(db).start_work(
            ticket_ref=ticket_key,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=ident,
            worker_label=by,
            reported_model=model if use_manual else None,
            reported_effort=effort if use_manual else None,
            branch_or_worktree=branch,
            manual_lock=True if use_manual else no_expire,
            ttl_minutes=ttl_minutes,
            harness="cli",
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("stop-work")
def stop_work_cmd(
    ticket_key: str = typer.Argument(..., help="Ticket key (e.g. TKT-1)"),
    reason: str = typer.Option("stopped", "--reason"),
    human: bool = typer.Option(False, "--human", help="Release as human without checking agent session"),
    force: bool = typer.Option(False, "--force", help="Force release even if owned by another session"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Release the active work lock on a ticket and return it to the queue."""
    try:
        ident = None if (human or (not model and not tier and not session_id)) else _identity(model, effort, tier, session_id, None)
        res = _svc(db).stop_work(
            ticket_ref=ticket_key,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            reason=reason,
            identity=ident,
            actor_type="human" if ident is None else "agent",
            actor_label="Human" if ident is None else "Agent",
            force=force or ident is None,
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("claim")
def claim_ticket_cmd(
    ticket_key: str = typer.Argument(..., help="Ticket key (e.g. TKT-1)"),
    stage: Literal["dev", "qa"] = typer.Option("dev", "--stage", help="dev or qa"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    branch: str | None = typer.Option(None, "--branch"),
    allow_self_qa: bool = typer.Option(False, "--allow-self-qa"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        res = _svc(db).claim_ticket(
            ticket_ref=ticket_key,
            stage=stage,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, None, branch),
            allow_self_qa=allow_self_qa,
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("submit-dev")
def submit_dev_cmd(
    ticket_key: str = typer.Argument(...),
    summary: str = typer.Option(..., "--summary"),
    tests_run: list[str] = typer.Option(..., "--test", help="Executed unit test command/result (repeatable)"),
    test_status: str = typer.Option("passed", "--test-status"),
    files_changed: list[str] = typer.Option([], "--file"),
    notes_for_qa: str = typer.Option("", "--notes"),
    check_criterion: list[str] = typer.Option(
        [], "--check-criterion", help="Acceptance criterion ID or 1-based index to check off on submit (repeatable)"
    ),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        sub = DevSubmissionInput(
            summary=summary,
            tests_run=tests_run,
            test_status=test_status,
            files_changed=files_changed,
            notes_for_qa=notes_for_qa,
            checked_criteria=check_criterion,
        )
        res = _svc(db).submit_dev(
            ticket_ref=ticket_key,
            submission=sub,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, None),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("submit-qa")
def submit_qa_cmd(
    ticket_key: str = typer.Argument(...),
    outcome: Literal["pass", "fail"] = typer.Option(..., "--outcome"),
    summary: str = typer.Option(..., "--summary"),
    checks_run: list[str] = typer.Option([], "--check"),
    failure_reason: str | None = typer.Option(None, "--failure-reason"),
    repro_steps: str | None = typer.Option(None, "--repro"),
    evidence: list[str] = typer.Option([], "--evidence"),
    uncheck_criterion: list[str] = typer.Option(
        [], "--uncheck-criterion", help="Criterion ID or 1-based index to uncheck on QA failure (repeatable)"
    ),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        sub = QaSubmissionInput(
            outcome=outcome,
            verification_summary=summary,
            checks_run=checks_run,
            failure_reason=failure_reason,
            repro_steps=repro_steps,
            evidence_paths=evidence,
            uncheck_criteria=uncheck_criterion,
        )
        res = _svc(db).submit_qa(
            ticket_ref=ticket_key,
            submission=sub,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, None),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


# ----------------------------------------------------------------------
# Alignment
# ----------------------------------------------------------------------
@align_app.command("claim")
def align_claim(
    entity_type: Literal["subplan", "plan"] = typer.Argument(...),
    entity_key: str = typer.Argument(...),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        res = _svc(db).claim_alignment(
            entity_type=entity_type,
            entity_ref=entity_key,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, None),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@align_app.command("submit")
def align_submit(
    entity_type: Literal["subplan", "plan"] = typer.Argument(...),
    entity_key: str = typer.Argument(...),
    outcome: Literal["aligned", "drift"] = typer.Option(..., "--outcome"),
    summary: str = typer.Option(..., "--summary"),
    drift_finding: list[str] = typer.Option([], "--finding"),
    reopen_ticket: list[str] = typer.Option([], "--reopen"),
    remediation_file: Path | None = typer.Option(None, "--remediation-file"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        rems: list[TicketDraftInput] = []
        if remediation_file:
            raw_list = json.loads(remediation_file.read_text(encoding="utf-8"))
            rems = [TicketDraftInput(**item) for item in raw_list]
        sub = AlignmentSubmissionInput(
            outcome=outcome,
            summary=summary,
            drift_findings=drift_finding,
            reopen_ticket_keys=reopen_ticket,
            remediation_tickets=rems,
        )
        res = _svc(db).submit_alignment(
            entity_type=entity_type,
            entity_ref=entity_key,
            submission=sub,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            identity=_identity(model, effort, tier, session_id, None),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


# ----------------------------------------------------------------------
# Leases, Comments, Matrix, Setup & Server
# ----------------------------------------------------------------------
@lease_app.command("heartbeat")
def lease_heartbeat(
    lease_id: str = typer.Argument(...),
    minutes: int | None = typer.Option(None, "--minutes"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        _emit(_svc(db).heartbeat_lease(lease_id, extend_minutes=minutes), as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@lease_app.command("release")
def lease_release(
    lease_id: str = typer.Argument(...),
    reason: str = typer.Option("released", "--reason"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        _emit(_svc(db).release_lease(lease_id, reason=reason), as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("comment")
def comment_cmd(
    entity_type: Literal["plan", "subplan", "ticket"] = typer.Argument(...),
    entity_key: str = typer.Argument(...),
    body: str = typer.Option(..., "--body", "-b"),
    author: str = typer.Option("Agent", "--author"),
    block_human: bool = typer.Option(
        False, "--block-human", help="Also block the ticket as needing human input, with the comment as reason"
    ),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        res = _svc(db).add_comment(
            entity_type=entity_type,
            entity_ref=entity_key,
            body_md=body,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            author_type="agent",
            author_label=author,
            flag_blocked_human=block_human,
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


def _validated(model: type[Payload], **fields: Any) -> Payload:
    """Build a pydantic input, reporting invalid CLI values as a hub validation error."""
    try:
        return model(**fields)
    except PydanticValidationError as exc:
        raise ValidationError(f"Invalid {model.__name__}: {exc.errors()[0]['msg']}") from exc


def _blocker_identity(
    model: str | None, effort: str | None, tier: str | None, session_id: str | None, by: str | None
) -> dict[str, Any]:
    """Agents pass --model/--tier (and --session). Otherwise act as a labelled human or dispatcher."""
    if model or tier:
        return {"identity": _identity(model, effort, tier, session_id, None), "actor_type": "agent", "actor_label": "Agent"}
    return {"identity": None, "actor_type": "human" if not by else "agent", "actor_label": by or "Human"}


@app.command("block")
def block_cmd(
    ticket_key: str = typer.Argument(..., help="Ticket key (e.g. TKT-1)"),
    reason: str = typer.Option(..., "--reason", help="What prevents progress and what must change"),
    category: BlockerCategory = typer.Option(BlockerCategory.OTHER, "--category", "-c"),
    recheck_minutes: int | None = typer.Option(None, "--recheck-minutes", min=1, help="Minutes until the next check"),
    by: str | None = typer.Option(None, "--by", help="Label for a dispatcher or human acting without an identity"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Move a ticket to 'blocked' with a reason, releasing its lease. Re-run to update the reason."""
    try:
        res = _svc(db).block_ticket(
            ticket_ref=ticket_key,
            block=_validated(BlockTicketInput, category=category, reason=reason, recheck_after_minutes=recheck_minutes),
            repo_path=_default_repo(repo, project),
            project_ref=project,
            **_blocker_identity(model, effort, tier, session_id, by),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("blocker-check")
def blocker_check_cmd(
    ticket_key: str = typer.Argument(..., help="Ticket key (e.g. TKT-1)"),
    note: str = typer.Option(..., "--note", help="What was checked and what was found"),
    resolved: bool = typer.Option(
        False, "--resolved/--still-blocked", help="Whether the blocking reason is gone (default: still blocked)"
    ),
    recheck_minutes: int | None = typer.Option(None, "--recheck-minutes", min=1),
    by: str | None = typer.Option(None, "--by"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Record whether a blocked ticket's reason still applies. --resolved returns it to its queue."""
    try:
        res = _svc(db).check_blocker(
            ticket_ref=ticket_key,
            check=_validated(BlockerCheckInput, still_blocked=not resolved, note=note, recheck_after_minutes=recheck_minutes),
            repo_path=_default_repo(repo, project),
            project_ref=project,
            **_blocker_identity(model, effort, tier, session_id, by),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("unblock")
def unblock_cmd(
    ticket_key: str = typer.Argument(..., help="Ticket key (e.g. TKT-1)"),
    note: str = typer.Option(..., "--note", help="What changed so work can continue"),
    status: str | None = typer.Option(None, "--status", help="draft, ready, rework or ready_for_qa (default: resume)"),
    by: str | None = typer.Option(None, "--by"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    model: str | None = typer.Option(None, "--model", "-m"),
    effort: str | None = typer.Option(None, "--effort", "-e"),
    tier: str | None = typer.Option(None, "--tier", "-t"),
    session_id: str | None = typer.Option(None, "--session", "-s"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Clear a ticket's blocker and return it to its queue."""
    try:
        res = _svc(db).unblock_ticket(
            ticket_ref=ticket_key,
            note=note,
            status=status,
            repo_path=_default_repo(repo, project),
            project_ref=project,
            **_blocker_identity(model, effort, tier, session_id, by),
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("blocked")
def blocked_cmd(
    due: bool = typer.Option(False, "--due", help="Only tickets whose blocker check is due"),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    project: str | None = typer.Option(None, "--project", "-p"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List blocked tickets with their reasons and when each should be checked again."""
    try:
        res = _svc(db).list_blocked(repo_path=_default_repo(repo, project), project_ref=project, due_only=due)
        if as_json:
            _emit(res, as_json=True)
            return
        table = Table(title=f"Blocked tickets · {res['project']['name']} ({res['due_for_check']} due)")
        for col in ("Key", "Category", "Reason", "Next check", "Checks"):
            table.add_column(col)
        for item in res["blocked"]:
            b = item["blocker"]
            table.add_row(
                item["key"], b["category"], b["reason"],
                "[bold red]due now[/bold red]" if b["recheck_due"] else (b["recheck_at"] or ""), str(b["check_count"]),
            )
        console.print(table)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@matrix_app.command("list")
def matrix_list(
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    mappings = _svc(db).list_model_mappings()
    if as_json:
        _emit(mappings, as_json=True)
        return
    table = Table(title="(Model, Thinking Effort) Capability Matrix")
    table.add_column("Display Name", style="bold")
    table.add_column("Category")
    table.add_column("Pattern", style="cyan")
    table.add_column("Effort")
    table.add_column("Tier", style="bold")
    table.add_column("Notes", style="dim")
    for m in mappings:
        cat_label = {
            "proprietary": "Proprietary",
            "open_source": "Open Weights",
            "custom": "Custom",
        }.get(m.get("category", "custom"), m.get("category", "custom"))
        table.add_row(
            m["display_name"],
            cat_label,
            m["model_pattern"],
            m["effort_level"],
            f"{m['tier_code']} {m['tier_name']}",
            m["notes"],
        )
    console.print(table)


@matrix_app.command("set")
def matrix_set(
    pattern: str = typer.Option(..., "--pattern"),
    effort: str = typer.Option(..., "--effort"),
    tier: str = typer.Option(..., "--tier"),
    display_name: str = typer.Option("", "--name"),
    category: str | None = typer.Option(None, "--category", help="proprietary | open_source | custom"),
    notes: str = typer.Option("", "--notes"),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        res = _svc(db).upsert_model_mapping(
            model_pattern=pattern,
            display_name=display_name or pattern,
            effort_level=effort,
            tier_code=tier,
            category=category,
            notes=notes,
        )
        _emit(res, as_json=as_json)
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@matrix_app.command("reset")
def matrix_reset(
    keep_custom: bool = typer.Option(
        False,
        "--keep-custom",
        help="Merge built-in defaults while preserving custom patterns.",
    ),
    db: str | None = typer.Option(None, "--db", hidden=True),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        mappings = _svc(db).reset_model_mappings(replace_all=not keep_custom)
        if as_json:
            _emit(mappings, as_json=True)
            return
        console.print(f"[green]Refreshed capability matrix ({len(mappings)} mappings).[/green]")
    except TicketHubError as exc:
        _handle_error(exc, as_json=as_json)


@app.command("setup")
def setup_cmd(
    harness: str = typer.Argument(
        "all", help="antigravity | claude-code | codex | cursor | opencode | all"
    ),
    repo: str | None = typer.Option(None, "--repo", "-r"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    snippets = build_harness_snippets(project_repo_path=repo)
    if harness != "all":
        snippets = [s for s in snippets if s["id"] == harness]
        if not snippets:
            err_console.print(f"[red]Unknown harness '{harness}'.[/red]")
            raise typer.Exit(code=1)
    if as_json:
        _emit(snippets, as_json=True)
        return
    for item in snippets:
        console.print(
            Panel(
                f"[bold]{item['summary']}[/bold]\n\n"
                f"[cyan]1. MCP Config ({item['mcp_target']}):[/cyan]\n{item['mcp_snippet']}\n\n"
                f"[cyan]2. Bootstrap Pointer ({item['instruction_target']}):[/cyan]\n{item['instruction_snippet']}",
                title=f"Connect {item['name']}",
                border_style="blue",
            )
        )


@app.command("serve")
def serve_cmd(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(4242, "--port"),
    reload: bool = typer.Option(False, "--reload"),
    db: str | None = typer.Option(None, "--db"),
) -> None:
    """Start the local FastAPI + Web UI hub server."""
    import uvicorn

    if db:
        os.environ["THE_TICKET_DB"] = db
    console.print(f"[bold green]the-ticket hub[/bold green] listening on [cyan]http://{host}:{port}[/cyan]")
    console.print(f"Documentation hub  [cyan]http://{host}:{port}/guides/index.md[/cyan]")
    uvicorn.run("the_ticket.api.app:create_app", factory=True, host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
