"""Blocked status: blocking with a reason, periodic blocker checks, unblocking, and every surface."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from the_ticket.api.app import create_app
from the_ticket.cli.main import app as cli_app
from the_ticket.core.db import Database
from the_ticket.core.models import (
    AgentIdentityInput,
    BlockerCheckInput,
    BlockTicketInput,
    ConflictError,
    DevSubmissionInput,
    TicketDraftInput,
    ValidationError,
)
from the_ticket.core.service import TicketHubService
from the_ticket.mcp_server.server import create_mcp_server

DEV = {"model": "claude-sonnet-5-5", "effort": "medium"}
runner = CliRunner()


def _ticket(service: TicketHubService, slug: str, title: str = "Hero images", tier: str = "T2") -> dict:
    plan = service.create_plan(project_ref=slug, title=f"Plan for {title}")
    return service.create_ticket(
        project_ref=slug,
        plan_ref=plan["key"],
        draft=TicketDraftInput(title=title, acceptance_criteria=["Images exist"], tier_code=tier),
    )


def _make_due(db_path: Path, key: str) -> None:
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE tickets SET blocked_recheck_at = ? WHERE key = ?", (past, key))


def _events(service: TicketHubService, slug: str, key: str) -> list[str]:
    return [e["event_type"] for e in service.get_ticket_detail(slug, key)["events"]]


def test_agent_blocks_claimed_ticket_with_reason_and_rechecks_until_resolved(
    service: TicketHubService, project: dict, db_path: Path
) -> None:
    slug = project["slug"]
    key = _ticket(service, slug)["key"]
    dev = AgentIdentityInput(**DEV, session_id="dev-1")
    claim = service.claim_ticket(ticket_ref=key, stage="dev", project_ref=slug, identity=dev)

    # A different session cannot block work it does not hold.
    other = AgentIdentityInput(**DEV, session_id="intruder")
    with pytest.raises(ConflictError):
        service.block_ticket(
            ticket_ref=key, project_ref=slug, identity=other,
            block=BlockTicketInput(category="budget", reason="Not mine"),
        )

    res = service.block_ticket(
        ticket_ref=key, project_ref=slug, identity=dev,
        block=BlockTicketInput(category="budget", reason="Image generation budget exhausted until the 1st."),
    )
    ticket = res["ticket"]
    assert ticket["status"] == "blocked" and ticket["active_lease"] is None
    blocker = ticket["blocker"]
    assert blocker["category"] == "budget" and blocker["category_label"] == "Budget or quota exhausted"
    assert blocker["reason"] == "Image generation budget exhausted until the 1st."
    assert blocker["resume_status"] == "ready" and blocker["recheck_due"] is False
    assert blocker["blocked_by"].startswith("claude-sonnet-5-5") and blocker["check_count"] == 0
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT release_reason FROM leases WHERE id = ?", (claim["lease"]["id"],)).fetchone()[0] == "blocked"

    # Blocked tickets cannot be claimed or started and leave the dev queue.
    with pytest.raises(ConflictError):
        service.claim_ticket(ticket_ref=key, stage="dev", project_ref=slug, identity=dev)
    with pytest.raises(ConflictError, match="is blocked"):
        service.start_work(ticket_ref=key, project_ref=slug)
    work = service.prime(project_ref=slug, identity=AgentIdentityInput(**DEV, session_id="w2"))
    assert work["queues"]["dev"] == [] and work["blocker_checks_due"] == 0
    assert [b["key"] for b in work["blocked"]] == [key] and work["next_action"] is None

    # Once the check is due, any tier is asked to recheck before anything else.
    _make_due(db_path, key)
    t4 = AgentIdentityInput(model="claude-opus-5-5", effort="max", session_id="orchestrator")
    primed = service.prime(project_ref=slug, identity=t4)
    assert primed["blocker_checks_due"] == 1
    assert primed["next_action"]["action"] == "check_blocker"
    assert primed["next_action"]["stage"] == "blocked" and primed["next_action"]["key"] == key
    assert "Image generation budget" in primed["next_action"]["reason"]
    # Stage filters skip the recommendation unless they ask for blocked work.
    assert service.list_work(project_ref=slug, identity=t4, stage="dev")["next_action"] is None
    assert service.list_work(project_ref=slug, identity=t4, stage="blocked")["next_action"]["key"] == key

    checked = service.check_blocker(
        ticket_ref=key, project_ref=slug, identity=t4,
        check=BlockerCheckInput(still_blocked=True, note="Quota still 0/50.", recheck_after_minutes=240),
    )
    assert checked["unblocked"] is False
    blocker = checked["ticket"]["blocker"]
    assert blocker["check_count"] == 1 and blocker["last_check_note"] == "Quota still 0/50."
    assert blocker["recheck_due"] is False and blocker["last_checked_by"].startswith("claude-opus-5-5")
    next_check = datetime.fromisoformat(blocker["recheck_at"])
    assert timedelta(minutes=235) < next_check - datetime.now(UTC) <= timedelta(minutes=240)
    assert service.prime(project_ref=slug, identity=t4)["next_action"]["action"] == "claim_planning"

    resolved = service.check_blocker(
        ticket_ref=key, project_ref=slug, identity=t4,
        check=BlockerCheckInput(still_blocked=False, note="Budget reset on the 1st."),
    )
    assert resolved["unblocked"] is True
    assert resolved["ticket"]["status"] == "ready" and resolved["ticket"]["blocker"] is None
    assert [t["key"] for t in service.prime(project_ref=slug, identity=dev)["queues"]["dev"]] == [key]
    events = _events(service, slug, key)
    assert {"ticket_blocked", "blocker_checked", "ticket_unblocked"} <= set(events)
    unblocked = next(e for e in service.get_ticket_detail(slug, key)["events"] if e["event_type"] == "ticket_unblocked")
    assert unblocked["payload"]["note"] == "Budget reset on the 1st." and unblocked["payload"]["category"] == "budget"

    with pytest.raises(ConflictError, match="not blocked"):
        service.check_blocker(
            ticket_ref=key, project_ref=slug, check=BlockerCheckInput(still_blocked=True, note="again")
        )


def test_blocking_from_qa_resumes_qa_and_updates_existing_blocker(service: TicketHubService, project: dict) -> None:
    slug = project["slug"]
    key = _ticket(service, slug)["key"]
    dev = AgentIdentityInput(**DEV, session_id="dev-q")
    qa = AgentIdentityInput(**DEV, session_id="qa-q")
    service.claim_ticket(ticket_ref=key, stage="dev", project_ref=slug, identity=dev)
    service.submit_dev(
        ticket_ref=key, project_ref=slug, identity=dev,
        submission=DevSubmissionInput(summary="Done", tests_run=["pytest"], checked_criteria=[1]),
    )
    service.claim_ticket(ticket_ref=key, stage="qa", project_ref=slug, identity=qa)
    blocked = service.block_ticket(
        ticket_ref=key, project_ref=slug, identity=qa,
        block=BlockTicketInput(category="access", reason="Staging credentials expired."),
    )["ticket"]
    assert blocked["blocker"]["resume_status"] == "ready_for_qa"

    updated = service.block_ticket(
        ticket_ref=key, project_ref=slug, actor_type="human", actor_label="Ops",
        block=BlockTicketInput(category="external", reason="Waiting on vendor to reissue credentials."),
    )
    assert updated["updated_existing_blocker"] is True
    blocker = updated["ticket"]["blocker"]
    assert blocker["category"] == "external" and blocker["reason"].startswith("Waiting on vendor")
    assert blocker["resume_status"] == "ready_for_qa" and blocker["blocked_by"].startswith("claude")
    assert "ticket_blocker_updated" in _events(service, slug, key)

    with pytest.raises(ValidationError, match="Cannot unblock into"):
        service.unblock_ticket(ticket_ref=key, project_ref=slug, note="x", status="done")
    back = service.unblock_ticket(ticket_ref=key, project_ref=slug, note="Credentials reissued.")
    assert back["ticket"]["status"] == "ready_for_qa"


def test_block_validation_and_finished_tickets(service: TicketHubService, project: dict) -> None:
    slug = project["slug"]
    key = _ticket(service, slug)["key"]
    with pytest.raises(Exception):
        BlockTicketInput(category="budget", reason="   ")
    with pytest.raises(Exception):
        BlockTicketInput(category="weather", reason="Rain")
    service.human_update_ticket(project_ref=slug, ticket_ref=key, acceptance_criteria=["Images exist"])
    service.check_acceptance_criterion(ticket_ref=key, project_ref=slug, criterion_ref=1, checked=True)
    service.human_update_ticket(project_ref=slug, ticket_ref=key, status="done")
    with pytest.raises(ConflictError, match="cannot be blocked from status 'done'"):
        service.block_ticket(
            ticket_ref=key, project_ref=slug, block=BlockTicketInput(category="other", reason="Too late")
        )


def test_http_block_check_unblock_patch_and_blocked_list(tmp_path: Path) -> None:
    db = tmp_path / "blocked-http.db"
    repo = tmp_path / "blocked-repo"
    repo.mkdir()
    client = TestClient(create_app(db_path=db))
    slug = client.post("/api/projects", json={"name": "Blocked Repo", "repo_path": str(repo)}).json()["slug"]
    base = f"/api/projects/{slug}"
    plan_key = client.post(f"{base}/plans", json={"title": "Art"}).json()["key"]
    keys = [
        client.post(
            f"{base}/tickets",
            json={"plan_ref": plan_key, "draft": {"title": t, "acceptance_criteria": ["ok"], "tier_code": "T2"}},
        ).json()["key"]
        for t in ("Logo", "Banner", "Icons")
    ]

    # Agent holding the lease blocks via the dedicated endpoint.
    ident = {**DEV, "session_id": "http-dev"}
    assert client.post(f"{base}/tickets/{keys[0]}/claim", json={**ident, "stage": "dev"}).status_code == 200
    res = client.post(
        f"{base}/tickets/{keys[0]}/block",
        json={**ident, "category": "budget", "reason": "Image credits exhausted", "recheck_after_minutes": 30},
    )
    assert res.status_code == 200, res.text
    assert res.json()["ticket"]["blocker"]["category"] == "budget"
    assert client.post(f"{base}/tickets/{keys[0]}/block", json={"category": "budget", "reason": " "}).status_code == 422
    assert client.post(f"{base}/tickets/{keys[0]}/block", json={"category": "rain", "reason": "x"}).status_code == 422

    # Humans PATCH to blocked only with a reason; PATCHing away clears the blocker.
    missing = client.patch(f"{base}/tickets/{keys[1]}", json={"status": "blocked"})
    assert missing.status_code == 422 and "blocked_reason" in missing.json()["message"]
    stray = client.patch(f"{base}/tickets/{keys[1]}", json={"blocked_reason": "No status"})
    assert stray.status_code == 422
    patched = client.patch(
        f"{base}/tickets/{keys[1]}",
        json={"status": "blocked", "blocked_reason": "Need brand colours from marketing", "blocked_category": "human_input"},
    ).json()
    assert patched["status"] == "blocked" and patched["blocker"]["blocked_by"] == "Human"
    assert patched["blocker"]["category"] == "human_input"
    edited = client.patch(f"{base}/tickets/{keys[1]}", json={"blocked_reason": "Need final brand colours"}).json()
    assert edited["blocker"]["reason"] == "Need final brand colours" and edited["blocker"]["category"] == "human_input"

    # A dispatcher without a mapped identity lists due checks and records them.
    _make_due(db, keys[1])
    listing = client.get(f"{base}/blocked").json()
    assert listing["total"] == 2 and listing["due_for_check"] == 1
    assert listing["blocked"][0]["key"] == keys[1] and listing["blocked"][0]["blocker"]["recheck_due"] is True
    assert listing["blocked_recheck_minutes"] == 60
    due = client.get(f"{base}/blocked", params={"due": True}).json()
    assert [b["key"] for b in due["blocked"]] == [keys[1]]
    check = client.post(
        f"{base}/tickets/{keys[1]}/blocker-check",
        json={"still_blocked": True, "note": "No reply yet", "actor_type": "agent", "actor_label": "Dispatcher"},
    ).json()
    assert check["ticket"]["blocker"]["last_checked_by"] == "Dispatcher"
    assert client.get(f"{base}/blocked", params={"due": True}).json()["blocked"] == []

    cleared = client.patch(f"{base}/tickets/{keys[1]}", json={"status": "ready"}).json()
    assert cleared["status"] == "ready" and cleared["blocker"] is None
    unblock = client.post(f"{base}/tickets/{keys[0]}/unblock", json={"note": "Credits topped up", "status": "rework"})
    assert unblock.status_code == 200 and unblock.json()["ticket"]["status"] == "rework"
    assert client.post(f"{base}/tickets/{keys[0]}/unblock", json={"note": "again"}).status_code == 409

    # The legacy comment flag still works and now records a human_input blocker.
    client.post(
        f"{base}/comments",
        json={"entity_type": "ticket", "entity_ref": keys[2], "body_md": "Which icon style?", "flag_blocked_human": True},
    )
    board = client.get(f"{base}/board").json()
    by_key = {t["key"]: t for t in board["tickets"]}
    assert by_key[keys[2]]["status"] == "blocked"
    assert by_key[keys[2]]["blocker"]["reason"] == "Which icon style?"
    assert by_key[keys[0]]["blocker"] is None

    # Project config validates the check interval.
    assert client.patch(base, json={"config": {"blocked_recheck_minutes": 0}}).status_code == 422
    assert client.patch(base, json={"config": {"blocked_recheck_minutes": 15}}).json()["config"]["blocked_recheck_minutes"] == 15


def test_legacy_blocked_human_rows_migrate_to_blocked(tmp_path: Path) -> None:
    db = tmp_path / "legacy-blocked.db"
    repo = tmp_path / "legacy-repo"
    repo.mkdir()
    service = TicketHubService(Database(db))
    slug = service.create_project(name="Legacy", repo_path=str(repo))["slug"]
    key = _ticket(service, slug)["key"]
    with sqlite3.connect(db) as conn:
        ticket_id = conn.execute("SELECT id FROM tickets WHERE key = ?", (key,)).fetchone()[0]
        conn.execute("UPDATE tickets SET status = 'blocked_human', rework_count = 1 WHERE id = ?", (ticket_id,))
        conn.execute(
            """
            INSERT INTO events (id, project_id, entity_type, entity_id, event_type, actor_type, actor_label,
                                payload_json, created_at)
            VALUES ('evt_legacy', (SELECT project_id FROM tickets WHERE id = ?), 'ticket', ?, 'ticket_blocked_human',
                    'agent', 'Old Worker', ?, '2026-01-01T00:00:00+00:00')
            """,
            (ticket_id, ticket_id, json.dumps({"reason": "Which payment provider?"})),
        )

    migrated = TicketHubService(Database(db)).get_ticket_detail(slug, key)["ticket"]
    assert migrated["status"] == "blocked"
    blocker = migrated["blocker"]
    assert blocker["category"] == "human_input" and blocker["reason"] == "Which payment provider?"
    assert blocker["blocked_by"] == "Old Worker" and blocker["resume_status"] == "rework"
    assert blocker["recheck_due"] is True


def test_cli_and_mcp_block_check_and_unblock(tmp_path: Path) -> None:
    db = tmp_path / "blocked-cli.db"
    repo = tmp_path / "cli-repo"
    repo.mkdir()
    service = TicketHubService(Database(db))
    slug = service.create_project(name="CLI Repo", repo_path=str(repo))["slug"]
    k1 = _ticket(service, slug, "Mascot art")["key"]
    k2 = _ticket(service, slug, "Pricing copy")["key"]
    common = ["--project", slug, "--db", str(db), "--json"]

    res = runner.invoke(
        cli_app,
        ["block", k1, "--category", "budget", "--reason", "No image credits left", "--recheck-minutes", "90", *common],
    )
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["ticket"]["blocker"]["reason"] == "No image credits left"
    bad = runner.invoke(cli_app, ["block", k1, "--reason", "  ", *common])
    assert bad.exit_code == 1 and "validation_error" in bad.output

    listing = json.loads(runner.invoke(cli_app, ["blocked", *common]).output)
    assert listing["total"] == 1 and listing["blocked"][0]["key"] == k1
    table = runner.invoke(cli_app, ["blocked", "--project", slug, "--db", str(db)])
    assert table.exit_code == 0 and "No image credits left" in table.output

    res = runner.invoke(cli_app, ["blocker-check", k1, "--note", "Still none", "--by", "Dispatcher", *common])
    assert json.loads(res.output)["ticket"]["blocker"]["check_count"] == 1
    res = runner.invoke(cli_app, ["blocker-check", k1, "--resolved", "--note", "Credits added", *common])
    assert json.loads(res.output)["ticket"]["status"] == "ready"

    async def _mcp() -> None:
        mcp = create_mcp_server(str(db))

        async def call(tool: str, args: dict) -> dict:
            res = await mcp.call_tool(tool, args)
            blocks = res.content if hasattr(res, "content") else (res[0] if isinstance(res, tuple) else res)
            return json.loads(blocks[0].text)

        blocked = await call(
            "ticket_block",
            {"project": slug, "ticket_key": k2, "category": "human_input", "reason": "Need approved prices", **DEV,
             "session_id": "mcp-1"},
        )
        assert blocked["ticket"]["blocker"]["category"] == "human_input"
        empty = await call("ticket_block", {"project": slug, "ticket_key": k2, "reason": ""})
        assert empty["error"] == "validation_error"
        listed = await call("ticket_list_blocked", {"project": slug})
        assert [b["key"] for b in listed["blocked"]] == [k2]
        checked = await call(
            "ticket_check_blocker", {"project": slug, "ticket_key": k2, "still_blocked": True, "note": "Asked again"}
        )
        assert checked["ticket"]["blocker"]["last_checked_by"] == "Agent (MCP)"
        unblocked = await call("ticket_unblock", {"project": slug, "ticket_key": k2, "note": "Prices approved"})
        assert unblocked["ticket"]["status"] == "ready"

    asyncio.run(_mcp())
