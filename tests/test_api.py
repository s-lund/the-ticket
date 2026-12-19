"""FastAPI REST API tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from the_ticket.api.app import create_app


def test_standalone_ticket_uses_same_subplan_field_as_plan_drafts(db_path: Path, project: dict) -> None:
    client = TestClient(create_app(db_path))
    base = f"/api/projects/{project['slug']}"
    plan = client.post(base + "/plans", json={"title": "Reports"}).json()
    draft = {"title": "Export", "acceptance_criteria": ["Can export CSV"]}
    submitted = client.post(base + f"/plans/{plan['key']}/submit", json={
        "tier": "T4", "session_id": "planner", "spec_md": "Build reports",
        "subplans": [{"ref": "api", "title": "API"}, {"ref": "ui", "title": "UI"}],
        "tickets": [{**draft, "subplan_ref": "api"}],
    }).json()
    first, second = submitted["plan"]["subplans"]
    body = {"plan_ref": plan["key"], "draft": {**draft, "subplan_ref": second["key"]}}
    path = base + "/tickets"
    conflict = client.post(path, json={**body, "subplan_ref": first["key"]})
    assert conflict.status_code == 422 and conflict.json()["error"] == "validation_error"
    assert len(client.get(base + "/board").json()["tickets"]) == 1
    for payload in (body, {**body, "subplan_ref": second["id"]}, {**body, "draft": draft, "subplan_ref": second["key"]}):
        created = client.post(path, json=payload)
        assert created.status_code == 201 and created.json()["subplan_id"] == second["id"]


def test_api_error_contract_and_project_config(db_path: Path, project: dict) -> None:
    client = TestClient(create_app(db_path))
    base = f"/api/projects/{project['slug']}"
    malformed = client.post(base + "/tickets", json={"plan_ref": "PLN-1"})
    assert malformed.json()["detail"][0]["loc"] == ["body", "draft"]
    assert "draft" in malformed.json()["message"]
    for response in (
        malformed,
        client.get(base + "/work?stage=wrong"),
        client.post(base + "/milestones", json={"title": "  "}),
        client.post(base + "/plans", json={"title": ""}),
        client.patch(base, json={"config": {"lease_ttl_minutes": "invalid"}}),
        client.post("/api/projects", json={
            "name": "Bad tier", "repo_path": "https://example.org/bad", "config": {"min_planning_tier_code": "T9"},
        }),
    ):
        assert response.status_code == 422
        assert response.json()["error"] == "validation_error" and response.json()["message"]
    for method in ("get", "post"):
        missing = client.request(method, "/api/nonexistent")
        assert missing.status_code == 404 and missing.json()["error"] == "not_found"
    wrong_method = client.post(base + "/board")
    assert wrong_method.status_code == 405 and wrong_method.json()["error"] == "method_not_allowed"
    assert "GET" in wrong_method.headers["allow"]
    client.patch(base, json={"config": {"require_plan_approval": True}})
    updated = client.patch(base, json={"config": {"lease_ttl_minutes": 15}}).json()
    assert updated["config"]["require_plan_approval"] and updated["config"]["lease_ttl_minutes"] == 15


def test_api_projects_plans_matrix_and_playbooks(tmp_path: Path) -> None:
    db = tmp_path / "api.db"
    repo = tmp_path / "web-repo"
    repo.mkdir()
    app = create_app(db_path=db)
    client = TestClient(app)

    assert client.get("/api/health").status_code == 200

    # Create project
    p_res = client.post("/api/projects", json={"name": "Web Repo", "repo_path": str(repo)})
    assert p_res.status_code == 201
    slug = p_res.json()["slug"]

    # Create plan
    pl_res = client.post(
        f"/api/projects/{slug}/plans",
        json={"title": "Onboarding Flow", "raw_request": "Build welcome wizard"},
    )
    assert pl_res.status_code == 201
    assert pl_res.json()["key"] == "PLN-1"

    # Toggle gates
    gate_res = client.patch(
        f"/api/projects/{slug}/plans/PLN-1/gates",
        json={"require_plan_approval": True},
    )
    assert gate_res.status_code == 200
    assert gate_res.json()["effective_gates"]["require_plan_approval"] is True

    # Fetch board
    board = client.get(f"/api/projects/{slug}/board")
    assert board.status_code == 200
    assert len(board.json()["plans"]) == 1
    assert len(board.json()["tiers"]) == 4

    # Update matrix cell with category
    mat_res = client.put(
        "/api/matrix",
        json={
            "model_pattern": "custom-coder*",
            "display_name": "Custom Coder",
            "effort_level": "xhigh",
            "tier_code": "T3",
            "category": "open_source",
            "notes": "Local strong coder",
        },
    )
    assert mat_res.status_code == 200
    assert mat_res.json()["tier_code"] == "T3"
    assert mat_res.json()["category"] == "open_source"

    # Matrix reset endpoint (merge keeps custom; replace_all resets cleanly)
    sync_res = client.post("/api/matrix/reset", json={"replace_all": False})
    assert sync_res.status_code == 200
    assert any(m["model_pattern"] == "custom-coder*" for m in sync_res.json())
    assert any(m["model_pattern"] == "deepseek-v*" and m["category"] == "open_source" for m in sync_res.json())

    reset_res = client.post("/api/matrix/reset", json={"replace_all": True})
    assert reset_res.status_code == 200
    assert not any(m["model_pattern"] == "custom-coder*" for m in reset_res.json())
    assert any(m["model_pattern"] == "gpt-*-astra*" and m["category"] == "proprietary" for m in reset_res.json())
    assert any(m["model_pattern"] == "gpt-*-terra*" and m["category"] == "proprietary" for m in reset_res.json())

    # Playbooks & harness setup
    pbs = client.get("/api/playbooks")
    assert pbs.status_code == 200
    assert len(pbs.json()) >= 5

    setup = client.get("/api/setup/harnesses")
    assert setup.status_code == 200
    assert {h["id"] for h in setup.json()} == {"antigravity", "claude-code", "codex", "cursor", "opencode"}


def test_api_preconditions_and_acceptance_criteria_endpoints(tmp_path: Path) -> None:
    db = tmp_path / "api-precond.db"
    repo = tmp_path / "api-repo"
    repo.mkdir()
    app = create_app(db_path=db)
    client = TestClient(app)

    slug = client.post("/api/projects", json={"name": "API Repo", "repo_path": str(repo)}).json()["slug"]
    plan_key = client.post(
        f"/api/projects/{slug}/plans",
        json={"title": "API Plan", "raw_request": "Test preconditions & criteria via REST"},
    ).json()["key"]

    # Create TKT-1 with 2 acceptance criteria
    t1_res = client.post(
        f"/api/projects/{slug}/tickets",
        json={
            "plan_ref": plan_key,
            "draft": {
                "title": "Database schema",
                "acceptance_criteria": ["Table created", "Index added"],
                "tier_code": "T2",
            },
        },
    )
    assert t1_res.status_code == 201
    t1 = t1_res.json()
    assert t1["acceptance_criteria_total"] == 2
    assert t1["acceptance_criteria_checked"] == 0

    # Create TKT-2 with TKT-1 as precondition
    t2_res = client.post(
        f"/api/projects/{slug}/tickets",
        json={
            "plan_ref": plan_key,
            "draft": {
                "title": "REST endpoints",
                "acceptance_criteria": ["GET works"],
                "precondition_refs": [t1["key"]],
                "tier_code": "T2",
            },
        },
    )
    assert t2_res.status_code == 201
    t2 = t2_res.json()
    assert t2["is_blocked"] is True
    assert t2["preconditions"][0]["key"] == t1["key"]

    # Cannot move TKT-2 to in_dev while TKT-1 is unfinished (409)
    blocked = client.patch(f"/api/projects/{slug}/tickets/{t2['key']}", json={"status": "in_dev"})
    assert blocked.status_code == 409

    # Circular precondition TKT-1 -> TKT-2 rejected (422)
    cycle = client.put(
        f"/api/projects/{slug}/tickets/{t1['key']}/preconditions",
        json={"precondition_refs": [t2["key"]]},
    )
    assert cycle.status_code == 422

    # Cannot mark TKT-1 done with unchecked acceptance criteria (422)
    unchecked_done = client.patch(f"/api/projects/{slug}/tickets/{t1['key']}", json={"status": "done"})
    assert unchecked_done.status_code == 422

    # Add a 3rd criterion, then delete it, check off both remaining criteria with proof notes
    add_c = client.post(
        f"/api/projects/{slug}/tickets/{t1['key']}/criteria",
        json={"text": "Temporary criterion"},
    )
    assert add_c.status_code == 201
    temp_id = add_c.json()["criterion"]["id"]
    del_c = client.delete(f"/api/projects/{slug}/tickets/{t1['key']}/criteria/{temp_id}")
    assert del_c.status_code == 200

    for crit in t1["acceptance_criteria"]:
        chk = client.patch(
            f"/api/projects/{slug}/tickets/{t1['key']}/criteria/{crit['id']}",
            json={"checked": True, "evidence_note": f"Verified {crit['text']}"},
        )
        assert chk.status_code == 200

    # Now TKT-1 can finish (done), which unblocks TKT-2 so dev can start!
    done_t1 = client.patch(f"/api/projects/{slug}/tickets/{t1['key']}", json={"status": "done"})
    assert done_t1.status_code == 200
    assert done_t1.json()["status"] == "done"

    start_t2 = client.patch(f"/api/projects/{slug}/tickets/{t2['key']}", json={"status": "in_dev"})
    assert start_t2.status_code == 200
    assert start_t2.json()["status"] == "in_dev"
    assert start_t2.json()["preconditions"][0]["satisfied"] is True
    # Moving to in_dev automatically creates a manual work lock so parallel models won't pick it up
    assert start_t2.json()["is_being_worked_on"] is True
    assert start_t2.json()["active_lease"]["manual_lock"] is True

    # Explicit stop-work unlocks TKT-2, then start-work locks it with a custom worker & branch
    stop_res = client.post(
        f"/api/projects/{slug}/tickets/{t2['key']}/stop-work",
        json={"reason": "switching_worker"},
    )
    assert stop_res.status_code == 200
    assert stop_res.json()["ticket"]["status"] == "ready"
    assert stop_res.json()["ticket"]["is_being_worked_on"] is False

    lock_res = client.post(
        f"/api/projects/{slug}/tickets/{t2['key']}/start-work",
        json={"worker_label": "Claude Opus", "branch_or_worktree": "feat/rest", "manual_lock": True},
    )
    assert lock_res.status_code == 200
    assert lock_res.json()["ticket"]["status"] == "in_dev"
    assert lock_res.json()["ticket"]["worked_on_by"] == "Claude Opus"
    assert lock_res.json()["lease"]["branch_or_worktree"] == "feat/rest"

    # Second concurrent start-work attempt is rejected (409)
    dup_lock = client.post(
        f"/api/projects/{slug}/tickets/{t2['key']}/start-work",
        json={"worker_label": "Codex"},
    )
    assert dup_lock.status_code == 409


def test_data_persists_across_server_shutdown_and_restart(tmp_path: Path) -> None:
    db = tmp_path / "persistent.db"
    repo = tmp_path / "persisted-repo"
    repo.mkdir()

    # First server lifecycle: create project, plan, ticket, criterion check, comment, matrix entry
    with TestClient(create_app(db_path=db)) as client1:
        proj = client1.post("/api/projects", json={"name": "Persisted App", "repo_path": str(repo)}).json()
        slug = proj["slug"]
        plan = client1.post(
            f"/api/projects/{slug}/plans",
            json={"title": "Persistent Plan", "raw_request": "Must survive server restart"},
        ).json()
        tkt = client1.post(
            f"/api/projects/{slug}/tickets",
            json={
                "plan_ref": plan["key"],
                "draft": {
                    "title": "Survives restart",
                    "description_md": "Verify SQLite durability",
                    "acceptance_criteria": ["Persists after shutdown"],
                    "tier_code": "T3",
                },
            },
        ).json()
        crit_id = tkt["acceptance_criteria"][0]["id"]
        client1.patch(
            f"/api/projects/{slug}/tickets/{tkt['key']}/criteria/{crit_id}",
            json={"checked": True, "evidence_note": "Checked before shutdown"},
        )
        client1.post(
            f"/api/projects/{slug}/comments",
            json={"entity_type": "ticket", "entity_ref": tkt["key"], "body_md": "Still here after restart"},
        )
        client1.put(
            "/api/matrix",
            json={
                "model_pattern": "custom-local*",
                "display_name": "Custom Local",
                "effort_level": "high",
                "tier_code": "T3",
            },
        )

    # Second completely fresh server lifecycle reading the same DB file on disk
    with TestClient(create_app(db_path=db)) as client2:
        projects = client2.get("/api/projects").json()
        assert len(projects) == 1
        assert projects[0]["slug"] == slug

        board = client2.get(f"/api/projects/{slug}/board").json()
        assert len(board["plans"]) == 1
        assert board["plans"][0]["title"] == "Persistent Plan"
        assert len(board["tickets"]) == 1
        assert board["tickets"][0]["key"] == tkt["key"]
        assert board["tickets"][0]["tier"]["code"] == "T3"
        assert board["tickets"][0]["acceptance_criteria_checked"] == 1

        detail = client2.get(f"/api/projects/{slug}/tickets/{tkt['key']}").json()
        assert detail["comments"][0]["body_md"] == "Still here after restart"
        assert detail["ticket"]["acceptance_criteria"][0]["evidence_note"] == "Checked before shutdown"

        matrix = client2.get("/api/matrix").json()
        assert any(m["model_pattern"] == "custom-local*" and m["tier_code"] == "T3" for m in matrix)
