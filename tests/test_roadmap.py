"""Roadmap contracts shared by the hub, local tools and older databases."""

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from the_ticket.api.app import create_app
from the_ticket.cli.main import app as cli_app
from the_ticket.core.db import Database
from the_ticket.core.models import MilestoneCreate, TicketDraftInput
from the_ticket.core.service import TicketHubService
from the_ticket.mcp_server.server import create_mcp_server

BASE = "/api/projects/demo-app"
ROADMAP = BASE + "/project-plan"
MILESTONES = BASE + "/milestones"
TICKETS = BASE + "/tickets"
PLANNER = {"tier": "T4", "session_id": "planner"}
DRAFT = {"title": "Export", "acceptance_criteria": ["Sales exported"]}


@pytest.fixture
def client(db_path: Path, project: dict):
    with TestClient(create_app(db_path)) as http:
        yield http


def test_link_completed_plan_preserves_work_and_other_assignments(client: TestClient, db_path: Path):
    plans = BASE + "/plans"
    plan = client.post(plans, json={"title": "Restructuring"}).json()
    client.post(MILESTONES, json={"title": "Other"})
    for draft in (DRAFT, {**DRAFT, "milestone_ref": "MS-1"}):
        client.post(TICKETS, json={"plan_ref": plan["key"], "draft": draft})
    client.patch(TICKETS + "/TKT-1/criteria/1", json={"checked": True, "evidence_note": "Verified"})
    done = client.patch(TICKETS + "/TKT-1", json={"status": "done"}).json()
    client.post(plans, json={"title": "Separate"})
    client.post(TICKETS, json={"plan_ref": "PLN-2", "draft": DRAFT})

    response = client.post(MILESTONES, json={"title": "R6", "plan_ref": "pln-1"})
    assert response.status_code == 201
    ms = response.json()
    assert ms["plan_id"] == plan["id"] and ms["plan_key"] == plan["key"] and ms["plan_title"] == plan["title"]
    assert ms["ticket_keys"] == ["TKT-1"] and ms["status"] == "done"
    assert client.get(MILESTONES + "/MS-1").json()["ticket_keys"] == ["TKT-2"]
    assert client.get(ROADMAP).json()["unassigned_ticket_keys"] == ["TKT-3"]
    reopened = TestClient(create_app(db_path))
    detail = reopened.get(plans + "/PLN-1").json()
    assert detail["plan"]["milestone_key"] == "MS-2" and detail["plan"]["milestone_title"] == "R6"
    assert ms["plan_status"] == detail["plan"]["status"]
    assert detail["tickets"][0]["status"] == "done"
    assert detail["tickets"][0]["acceptance_criteria"] == done["acceptance_criteria"]
    assert any(e["event_type"] == "plan_milestone_changed" for e in detail["events"])
    assert reopened.get(BASE + "/board").json()["project_plan"]["milestones"][1] == ms
    assert client.patch(MILESTONES + "/MS-2", json={"title": "Revised"}).json()["plan_id"] == plan["id"]
    assert client.delete(MILESTONES + "/MS-2").status_code == 200
    detail = client.get(plans + "/PLN-1").json()
    assert detail["plan"]["milestone_id"] is None and detail["tickets"][0]["milestone_key"] is None


def test_plan_membership_is_atomic_scoped_and_explicit_tickets_win(client: TestClient):
    plan = client.post(BASE + "/plans", json={"title": "Exports"}).json()
    client.post(TICKETS, json={"plan_ref": plan["id"], "draft": DRAFT})
    ms = client.post(MILESTONES, json={"title": "Release"}).json()
    path = MILESTONES + "/" + ms["key"]
    client.post("/api/projects", json={"name": "Other", "repo_path": "other"})
    other = client.post("/api/projects/other/plans", json={"title": "Other project"}).json()
    before = client.get(BASE + "/board").json()
    assert client.patch(path, json={"plan_ref": other["id"]}).status_code == 404
    assert client.patch(path, json={"plan_ref": "  "}).status_code == 422
    assert client.patch(path, json={"plan_ref": plan["id"], "ticket_refs": ["missing"]}).status_code == 404
    assert client.get(BASE + "/board").json() == before
    linked = client.patch(path, json={"plan_ref": plan["id"], "ticket_refs": []}).json()
    assert linked["plan_key"] == "PLN-1" and not linked["ticket_keys"]
    assert client.patch(path, json={"plan_ref": "PLN-1"}).json()["ticket_keys"] == []
    assert client.post(MILESTONES, json={"title": "Duplicate", "plan_ref": plan["id"]}).status_code == 409
    assert client.post(BASE + "/plans", json={"title": "Duplicate", "milestone_ref": ms["id"]}).status_code == 409
    assert client.patch(path, json={"plan_ref": None}).json()["plan_key"] is None
    linked = client.patch(path, json={"plan_ref": plan["id"]}).json()
    assert linked["ticket_keys"] == ["TKT-1"]
    unlinked = client.patch(path, json={"plan_ref": None}).json()
    assert unlinked["ticket_keys"] == linked["ticket_keys"] and unlinked["plan_id"] is None
    assert client.get(BASE + "/plans/PLN-1").json()["plan"]["milestone_id"] is None


def test_plan_milestone_default_across_ticket_creation_paths(client: TestClient):
    ms = client.post(MILESTONES, json={"title": "Launch"}).json()
    client.post(MILESTONES, json={"title": "Later"})
    plan = client.post(BASE + "/plans", json={"title": "Reports", "milestone_ref": ms["id"]}).json()
    assert plan["milestone_key"] == "MS-1"
    submitted = client.post(BASE + "/plans/PLN-1/submit", json={
        **PLANNER, "spec_md": "Reports",
        "tickets": [DRAFT, {**DRAFT, "milestone_ref": None}, {**DRAFT, "milestone_ref": "MS-2"}],
    }).json()
    assert [t["milestone_key"] for t in submitted["tickets"]] == ["MS-1", None, "MS-2"]
    for t in submitted["tickets"]:
        path = TICKETS + "/" + t["key"]
        client.patch(path + "/criteria/1", json={"checked": True})
        client.patch(path, json={"status": "qa_passed"})
    alignment = BASE + "/alignment/plan/PLN-1"
    assert client.post(alignment + "/claim", json=PLANNER).status_code == 200
    drift = client.post(alignment + "/submit", json={
        **PLANNER, "outcome": "drift", "summary": "Missing report",
        "drift_findings": ["No sales report"], "remediation_tickets": [DRAFT],
    })
    assert drift.status_code == 200
    assert client.post(TICKETS, json={"plan_ref": "PLN-1", "draft": DRAFT}).json()["milestone_key"] == "MS-1"
    assert client.get(MILESTONES + "/MS-1").json()["ticket_keys"] == ["TKT-1", "TKT-4", "TKT-5"]


def test_upgrade_preserves_existing_milestone_membership(service: TicketHubService, db_path: Path, project: dict):
    slug = project["slug"]
    plan = service.create_plan(project_ref=slug, title="Existing")
    ticket = service.create_ticket(project_ref=slug, plan_ref=plan["key"], draft=TicketDraftInput(**DRAFT))
    service.create_milestone(slug, MilestoneCreate(title="Existing", ticket_refs=[ticket["key"]]))
    with sqlite3.connect(db_path) as conn:
        conn.executescript("DROP INDEX idx_milestones_plan; ALTER TABLE milestones DROP COLUMN plan_id;")
    upgraded = TicketHubService(Database(db_path))
    old = upgraded.get_milestone(slug, "MS-1")
    assert old["plan_id"] is None and old["ticket_keys"] == [ticket["key"]]
    with upgraded.db.read() as conn:
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_roadmap_progress_through_alignment_and_reopening(client: TestClient, db_path: Path):
    plan = client.get(ROADMAP).json()
    assert plan["created_at"] is None and plan["milestones"] == []
    goals = {"title": " Product direction ", "overview_md": "Launch exports", "goals": ["Self service"]}
    saved = client.put(ROADMAP, json=goals).json()
    assert saved["title"] == "Product direction" and saved["created_at"]
    later = client.post(MILESTONES, json={"title": "Later", "sort_order": 10}).json()
    response = client.post(MILESTONES, json={"title": "Launch", "target_date": "2027-01-30", "sort_order": 3})
    assert response.status_code == 201
    launch = response.json()
    assert launch["status"] == "planned" and launch["ticket_total"] == 0
    assert client.get(MILESTONES).json() == [launch, later]
    assert client.get(f"{MILESTONES}/ms-2").json() == launch

    client.post(BASE + "/plans", json={"title": "Exports", "require_final_approval": True})
    result = client.post(BASE + "/plans/PLN-1/submit", json={
        **PLANNER, "spec_md": "Export sales", "tickets": [{**DRAFT, "milestone_ref": launch["id"]}],
    }).json()
    ticket = result["tickets"][0]
    assert ticket["status"] == "ready" and ticket["milestone_key"] == "MS-2"
    assert client.get(MILESTONES + "/MS-2").json()["status"] == "planned"
    assert client.patch(TICKETS + "/TKT-1/criteria/1", json={"checked": True}).status_code == 200
    assert client.patch(TICKETS + "/TKT-1", json={"status": "qa_passed"}).json()["milestone_id"] == launch["id"]
    alignment = BASE + "/alignment/plan/PLN-1"
    assert client.post(alignment + "/claim", json=PLANNER).status_code == 200
    client.post(alignment + "/submit", json={**PLANNER, "outcome": "aligned", "summary": "All checked"})
    pending = client.get(MILESTONES + "/MS-2").json()
    assert pending["status"] == "in_progress" and pending["ticket_done"] == 0
    assert client.post(BASE + "/plans/PLN-1/approve").json()["status"] == "done"
    board = client.get(BASE + "/board").json()
    roadmap = board["project_plan"]
    assert roadmap == client.get(ROADMAP).json() == TicketHubService(Database(db_path)).get_project_plan("demo-app")
    assert roadmap["milestone_done"] == roadmap["ticket_done"] == roadmap["ticket_total"] == 1
    assert roadmap["milestones"][0]["status"] == "done"
    assert roadmap["unassigned_ticket_keys"] == []
    assert client.patch(TICKETS + "/TKT-1", json={"status": "rework"}).status_code == 200
    assert client.get(ROADMAP).json()["milestone_done"] == 0
    replaced = client.put(ROADMAP, json={"title": "New direction"}).json()
    assert replaced["created_at"] == saved["created_at"] and replaced["goals"] == []
    assert replaced["milestones"][0]["ticket_keys"] == ["TKT-1"]
    assert replaced["milestones"][0]["status"] == "in_progress"


def test_assignment_across_execution_plans_preserves_leases_and_preconditions(client: TestClient):
    client.post(MILESTONES, json={"title": "First", "target_date": "2027-03-16"})
    for i in [1, 2]:
        client.post(BASE + "/plans", json={"title": f"Plan {i}"})
        draft = {**DRAFT, "milestone_ref": "MS-1"} if i == 1 else {**DRAFT, "precondition_refs": ["TKT-1"]}
        assert client.post(TICKETS, json={"plan_ref": f"PLN-{i}", "draft": draft}).status_code == 201
    lock = client.post(TICKETS + "/TKT-1/start-work", json={"worker_label": "Dev"}).json()["lease"]
    assert client.get(ROADMAP).json()["unassigned_ticket_keys"] == ["TKT-2"]
    second = client.post(MILESTONES, json={"title": "Second", "ticket_refs": ["TKT-1", "tkt-2"]}).json()
    assert second["ticket_keys"] == ["TKT-1", "TKT-2"] and second["sort_order"] == 1
    assert client.get(MILESTONES + "/MS-1").json()["ticket_total"] == 0
    edited = client.patch(MILESTONES + "/MS-1", json={
        "target_date": None, "ticket_refs": ["TKT-2"], "title": "First release", "sort_order": 4,
    }).json()
    assert edited["target_date"] is None and edited["ticket_keys"] == ["TKT-2"]
    assert client.get(MILESTONES).json()[0]["key"] == "MS-2"
    ticket = client.get(TICKETS + "/TKT-2").json()["ticket"]
    assert ticket["milestone_title"] == "First release" and ticket["is_blocked"]
    assert ticket["preconditions"][0]["key"] == "TKT-1"
    moved = client.patch(TICKETS + "/TKT-2", json={"milestone_ref": second["id"]}).json()
    assert moved["milestone_key"] == "MS-2" and moved["plan_key"] == "PLN-2"
    assert client.patch(TICKETS + "/TKT-2", json={"milestone_ref": None}).json()["milestone_key"] is None
    assert client.delete(f"{MILESTONES}/{second['id']}").json()["deleted"]
    assert client.get(MILESTONES + "/MS-2").status_code == 404
    assert client.get(ROADMAP).json()["unassigned_ticket_keys"] == ["TKT-1", "TKT-2"]
    one = client.get(TICKETS + "/TKT-1").json()["ticket"]
    assert one["active_lease"]["id"] == lock["id"] and one["status"] == "in_dev"
    assert client.post(MILESTONES, json={"title": "Next"}).json()["key"] == "MS-3"
    events = client.app.state.service.list_events_since(0, "demo-app")
    assert {"milestone_created", "ticket_milestone_changed", "milestone_updated", "milestone_deleted"} <= {
        event["event_type"] for event in events
    }


def test_project_isolation_validation_and_atomic_rollback(client: TestClient):
    client.post("/api/projects", json={"name": "Other", "repo_path": "other"})
    foreign = client.post("/api/projects/other/milestones", json={"title": "Foreign"}).json()
    assert client.get(f"{MILESTONES}/{foreign['id']}").status_code == 404
    assert client.delete(f"{MILESTONES}/{foreign['id']}").status_code == 404
    assert client.put(ROADMAP, json={"title": "  "}).status_code == 422
    assert client.put(ROADMAP, json={"title": "X", "milestones": []}).status_code == 422
    for bad in [{"title": " "}, {"sort_order": -1}, {"target_date": "2026-02-29"}, {"status": "done"}]:
        assert client.post(MILESTONES, json={"title": "Invalid", **bad}).status_code == 422
    client.post(BASE + "/plans", json={"title": "Sales"})
    failed = client.post(BASE + "/plans/PLN-1/submit", json={
        **PLANNER, "spec_md": "Sales", "tickets": [DRAFT, {**DRAFT, "milestone_ref": foreign["id"]}],
    })
    assert failed.status_code == 404
    board = client.get(BASE + "/board").json()
    assert not board["tickets"] and not board["plans"][0]["subplans"]
    ticket = client.post(TICKETS, json={"plan_ref": "PLN-1", "draft": DRAFT}).json()
    assert ticket["key"] == "TKT-1"
    assert client.post(MILESTONES, json={"title": "Bad", "ticket_refs": ["TKT-1", "missing"]}).status_code == 404
    assert client.post("/api/projects/other/milestones", json={"title": "Bad", "ticket_refs": [ticket["id"]]}).status_code == 404
    local = client.post(MILESTONES, json={"title": "Local", "ticket_refs": ["TKT-1"]}).json()
    assert local["key"] == "MS-1"
    before = client.get(BASE + "/board").json()
    for changes in [{}, {"title": None}, {"ticket_refs": None}, {"ticket_refs": ["tkt-1", ticket["id"]]}]:
        assert client.patch(MILESTONES + "/MS-1", json=changes).status_code == 422
    assert client.patch(TICKETS + "/TKT-1", json={"milestone_ref": foreign["id"]}).status_code == 404
    assert client.patch(MILESTONES + "/MS-1", json={"title": "Oops", "ticket_refs": ["invalid"]}).status_code == 404
    assert client.get(BASE + "/board").json() == before
    assert client.patch(MILESTONES + "/MS-1", json={"ticket_refs": []}).json()["ticket_total"] == 0


def test_upgrade_preserves_legacy_tickets(service: TicketHubService, db_path: Path, project: dict):
    slug = project["slug"]
    plan = service.create_plan(project_ref=slug, title="Existing")
    ticket = service.create_ticket(project_ref=slug, plan_ref=plan["key"], draft=TicketDraftInput(**DRAFT))
    with sqlite3.connect(db_path) as conn:
        conn.executescript("""
            DROP INDEX idx_tickets_milestone;
            ALTER TABLE tickets DROP COLUMN milestone_id;
            ALTER TABLE projects DROP COLUMN next_milestone_seq;
            DROP TABLE project_plans;
            DROP TABLE milestones;
        """)
    upgraded = TicketHubService(Database(db_path))
    assert upgraded.get_board(slug)["tickets"] == [ticket]
    assert upgraded.get_project_plan(slug)["unassigned_ticket_keys"] == [ticket["key"]]
    ms = upgraded.create_milestone(slug, MilestoneCreate(title="Delivery", ticket_refs=[ticket["key"]]))
    assert ms["key"] == "MS-1"
    assert TicketHubService(Database(db_path)).get_milestone(slug, "MS-1") == ms
    upgraded.delete_project(slug)
    with upgraded.db.read() as conn:
        assert not conn.execute("SELECT * FROM milestones").fetchall()
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_roadmap_documentation_and_openapi(client: TestClient):
    response = client.get("/guides/roadmap.md?project=demo-app", headers={
        "x-forwarded-host": "tickets.example.com", "x-forwarded-proto": "https", "x-forwarded-prefix": "/hub",
    })
    assert response.headers["content-type"].startswith("text/markdown")
    assert "PUT https://tickets.example.com/hub/api/projects/demo-app/project-plan" in response.text
    assert "plan_ref" in response.text and "milestone_ref" in response.text and "ticket_refs" in response.text
    assert "plan_ref" in client.get("/guides/index.md").text
    assert "plan_ref" in client.get("/guides/seeding.md").text
    assert client.get("/guides/roadmap.md?format=text").headers["content-type"].startswith("text/plain")
    for guide in ["seeding", "worker"]:
        assert "/guides/roadmap.md" in client.get(f"/guides/{guide}.md").text
    schema = client.get("/openapi.json").json()
    assert "milestone_ref" in schema["components"]["schemas"]["TicketDraftInput"]["properties"]
    assert "milestone_ref" in schema["components"]["schemas"]["PlanCreateBody"]["properties"]
    assert "plan_ref" in schema["components"]["schemas"]["MilestoneCreate"]["properties"]
    assert "plan_ref" in schema["components"]["schemas"]["MilestoneUpdate"]["properties"]
    assert "membership" in schema["paths"]["/api/projects/{project_ref}/milestones/{milestone_ref}"]["patch"]["description"]


def test_cli_mcp_and_http_share_roadmap(client: TestClient, db_path: Path, tmp_path: Path):
    runner = CliRunner()
    payload = tmp_path / "input.json"

    def cli(*args):
        result = runner.invoke(cli_app, [*args, "-p", "demo-app", "--db", str(db_path), "--json"])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)

    payload.write_text('{"title":"Release","target_date":"2027-01-31"}', encoding="utf-8")
    assert cli("milestone", "create", "-f", str(payload))["key"] == "MS-1"
    client.post(BASE + "/plans", json={"title": "Exports"})
    assert cli("create", "--plan", "PLN-1", "--title", "Test", "-c", "Export", "--milestone", "MS-1")["milestone_key"] == "MS-1"
    server = create_mcp_server(str(db_path))

    async def call(name, **kwargs):
        result = await server.call_tool(name, {"project": "demo-app", **kwargs})
        return json.loads(result.content[0].text)

    async def exercise():
        roadmap = await call("ticket_put_project_plan", plan={"title": "Store"})
        assert roadmap == cli("project", "plan") == client.get(ROADMAP).json()
        assert (await call("ticket_get_project_plan"))["milestones"] == cli("milestone", "list")
        ms = await call("ticket_update_milestone", milestone_key="MS-1", changes={"title": "Release v1"})
        assert ms["ticket_keys"] == ["TKT-1"] and ms["target_date"] == "2027-01-31"
        assert ms == cli("milestone", "show", "MS-1")
        other = await call("ticket_create_milestone", draft={"title": "Next"})
        payload.write_text('{"ticket_refs":["TKT-1"]}', encoding="utf-8")
        updated = cli("milestone", "update", other["key"], "-f", str(payload))
        assert updated == await call("ticket_get_milestone", milestone_key=other["key"])
        assert (await call("ticket_delete_milestone", milestone_key=other["key"]))["deleted"]
        assert client.get(ROADMAP).json()["unassigned_ticket_keys"] == ["TKT-1"]
        linked = await call("ticket_update_milestone", milestone_key="MS-1", changes={"plan_ref": "PLN-1"})
        assert linked["plan_key"] == "PLN-1" and linked["ticket_keys"] == ["TKT-1"]
        assert cli("create", "--plan", "PLN-1", "--title", "Next", "-c", "Test")["milestone_key"] == "MS-1"
        added = await call("ticket_create_ticket", plan_key="PLN-1", title="Fix", acceptance_criteria=["Fixed"])
        assert added["milestone_key"] == "MS-1"
        ms = await call("ticket_create_milestone", draft={"title": "Next"})
        assert cli("plan", "create", "--title", "Next", "--milestone", ms["key"])["milestone_key"] == ms["key"]

    asyncio.run(exercise())
