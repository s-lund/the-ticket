"""Integration tests for multi-project isolation, error boundaries, config knobs, and recovery."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from the_ticket.api.app import create_app
from the_ticket.core.models import AgentIdentityInput, ProjectConfig


def _parse_sse_block(raw_block: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in raw_block.splitlines():
        if not line or line.startswith(":"):
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            parsed[k.strip()] = v.strip()
    return parsed


def test_multi_project_isolation_playbooks_and_delete_cascade(tmp_path: Path) -> None:
    db = tmp_path / "multi-project.db"
    repo_a = tmp_path / "alpha-repo"
    repo_b = tmp_path / "beta-repo"
    repo_a.mkdir()
    repo_b.mkdir()

    app = create_app(db_path=db)
    client = TestClient(app)

    alpha = client.post("/api/projects", json={"name": "Alpha", "repo_path": str(repo_a)}).json()
    beta = client.post("/api/projects", json={"name": "Beta", "repo_path": str(repo_b)}).json()
    assert alpha["slug"] == "alpha"
    assert beta["slug"] == "beta"

    # Independent PLN-1 / TKT-1 key sequences per project
    p_a = client.post(f"/api/projects/{alpha['slug']}/plans", json={"title": "Alpha Plan"}).json()
    p_b = client.post(f"/api/projects/{beta['slug']}/plans", json={"title": "Beta Plan"}).json()
    assert p_a["key"] == "PLN-1"
    assert p_b["key"] == "PLN-1"

    t_a = client.post(
        f"/api/projects/{alpha['slug']}/tickets",
        json={
            "plan_ref": p_a["key"],
            "draft": {"title": "Alpha Ticket", "acceptance_criteria": ["Alpha passes"], "tier_code": "T2"},
        },
    ).json()
    t_b = client.post(
        f"/api/projects/{beta['slug']}/tickets",
        json={
            "plan_ref": p_b["key"],
            "draft": {"title": "Beta Ticket", "acceptance_criteria": ["Beta passes"], "tier_code": "T2"},
        },
    ).json()
    assert t_a["key"] == "TKT-1"
    assert t_b["key"] == "TKT-1"

    # Updating beta with alpha's repo_path must return 409 Conflict (never 500 IntegrityError)
    dup_patch = client.patch(f"/api/projects/{beta['slug']}", json={"repo_path": str(repo_a)})
    assert dup_patch.status_code == 409
    assert dup_patch.json()["error"] == "conflict"

    # Empty name / repo_path updates must return 422 ValidationError
    empty_name = client.patch(f"/api/projects/{beta['slug']}", json={"name": "   "})
    assert empty_name.status_code == 422
    empty_repo = client.patch(f"/api/projects/{beta['slug']}", json={"repo_path": "   "})
    assert empty_repo.status_code == 422

    # Project-scoped playbook override affects alpha only, and DELETE resets back to global default
    global_dev = client.get("/api/playbooks/dev").json()["content_md"]
    override_res = client.put(
        "/api/playbooks/dev",
        json={"content_md": "ALPHA CUSTOM DEV PLAYBOOK", "project_ref": alpha["slug"]},
    )
    assert override_res.status_code == 200
    assert override_res.json()["is_project_override"] is True

    dev_ident = {"model": "claude-sonnet-5-5", "effort": "medium"}
    alpha_claim = client.post(
        f"/api/projects/{alpha['slug']}/tickets/{t_a['key']}/claim",
        json={**dev_ident, "stage": "dev", "session_id": "a-dev"},
    )
    assert alpha_claim.status_code == 200
    assert alpha_claim.json()["playbook"]["content_md"] == "ALPHA CUSTOM DEV PLAYBOOK"

    beta_claim = client.post(
        f"/api/projects/{beta['slug']}/tickets/{t_b['key']}/claim",
        json={**dev_ident, "stage": "dev", "session_id": "b-dev"},
    )
    assert beta_claim.status_code == 200
    assert beta_claim.json()["playbook"]["content_md"] == global_dev

    reset_pb = client.delete(f"/api/playbooks/dev?project_ref={alpha['slug']}")
    assert reset_pb.status_code == 200
    assert reset_pb.json()["is_project_override"] is False
    assert reset_pb.json()["content_md"] == global_dev

    # Delete alpha while both a project SSE stream and a global SSE stream are open
    async def _delete_while_sse_open() -> None:
        async def _open_stream(path: str):
            recv_queue: asyncio.Queue[dict[str, object]] = asyncio.Queue()
            blocks: list[dict[str, str]] = []
            buffer = ""
            ready_ev = asyncio.Event()
            closed_ev = asyncio.Event()
            status_holder = {"status": 0}

            async def receive():
                return await recv_queue.get()

            async def send(message: dict[str, object]):
                nonlocal buffer
                mtype = message["type"]
                if mtype == "http.response.start":
                    status_holder["status"] = int(message["status"])  # type: ignore[arg-type]
                elif mtype == "http.response.body":
                    chunk = bytes(message.get("body", b"")).decode("utf-8")
                    buffer += chunk
                    while "\n\n" in buffer:
                        raw, buffer = buffer.split("\n\n", 1)
                        if raw.strip():
                            parsed = _parse_sse_block(raw)
                            if parsed:
                                blocks.append(parsed)
                                if parsed.get("event") == "ready":
                                    ready_ev.set()
                    if not message.get("more_body", False):
                        closed_ev.set()

            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode("ascii"),
                "query_string": b"",
                "headers": [],
                "client": ("127.0.0.1", 12345),
                "server": ("testserver", 80),
            }
            task = asyncio.create_task(app(scope, receive, send))
            await asyncio.wait_for(ready_ev.wait(), timeout=3.0)
            return task, recv_queue, blocks, closed_ev, status_holder

        proj_task, proj_q, proj_blocks, proj_closed, proj_st = await _open_stream(
            f"/api/projects/{alpha['slug']}/events/stream"
        )
        glob_task, glob_q, glob_blocks, _glob_closed, glob_st = await _open_stream("/api/events/stream")
        assert proj_st["status"] == 200
        assert glob_st["status"] == 200

        del_res = await asyncio.to_thread(client.delete, f"/api/projects/{alpha['slug']}")
        assert del_res.status_code == 200
        assert del_res.json()["deleted"] is True

        # Project stream must terminate gracefully without crashing
        await asyncio.wait_for(proj_closed.wait(), timeout=4.0)
        await asyncio.wait_for(proj_task, timeout=2.0)

        # Global stream must receive project_deleted event
        deadline = asyncio.get_running_loop().time() + 4.0
        saw_global_delete = False
        while asyncio.get_running_loop().time() < deadline:
            for blk in glob_blocks:
                if blk.get("event") == "board_update":
                    ev_list = json.loads(blk["data"]).get("events", [])
                    if any(e.get("event_type") == "project_deleted" for e in ev_list):
                        saw_global_delete = True
                        break
            if saw_global_delete:
                break
            await asyncio.sleep(0.1)

        await glob_q.put({"type": "http.disconnect"})
        await asyncio.wait_for(glob_task, timeout=2.0)

        assert saw_global_delete, f"Global stream did not receive project_deleted; saw {glob_blocks}"
        assert any(b.get("event") == "project_deleted" for b in proj_blocks)

    asyncio.run(_delete_while_sse_open())

    # Beta remains intact while Alpha is gone
    assert client.get(f"/api/projects/{alpha['slug']}/board").status_code == 404
    beta_board = client.get(f"/api/projects/{beta['slug']}/board")
    assert beta_board.status_code == 200
    assert beta_board.json()["tickets"][0]["key"] == t_b["key"]


def test_alignment_drift_reopen_tickets_and_cross_plan_guards(tmp_path: Path) -> None:
    db = tmp_path / "drift-guards.db"
    repo = tmp_path / "drift-repo"
    repo.mkdir()
    app = create_app(db_path=db)
    client = TestClient(app)

    slug = client.post("/api/projects", json={"name": "Drift App", "repo_path": str(repo)}).json()["slug"]
    planner = {"model": "gemini-4-neon", "effort": "xhigh", "session_id": "planner-1"}

    pln1 = client.post(f"/api/projects/{slug}/plans", json={"title": "Plan One"}).json()
    client.post(f"/api/projects/{slug}/plans/{pln1['key']}/claim-planning", json=planner)
    sub1 = client.post(
        f"/api/projects/{slug}/plans/{pln1['key']}/submit",
        json={
            **planner,
            "spec_md": "Two subplans for alignment reopen testing",
            "subplans": [
                {"ref": "s1", "title": "Subplan 1", "scope_md": "Core"},
                {"ref": "s2", "title": "Subplan 2", "scope_md": "UI", "depends_on_refs": ["s1"]},
            ],
            "tickets": [
                {"ref": "t1", "subplan_ref": "s1", "title": "Core task", "acceptance_criteria": ["Core ok"], "tier_code": "T2"},
                {"ref": "t2", "subplan_ref": "s2", "title": "UI task", "acceptance_criteria": ["UI ok"], "tier_code": "T2"},
            ],
        },
    ).json()
    t1_key = sub1["tickets"][0]["key"]

    pln2 = client.post(f"/api/projects/{slug}/plans", json={"title": "Plan Two"}).json()
    t3 = client.post(
        f"/api/projects/{slug}/tickets",
        json={
            "plan_ref": pln2["key"],
            "draft": {"title": "Other Plan Ticket", "acceptance_criteria": ["Other ok"], "tier_code": "T2"},
        },
    ).json()

    # Cross-plan subplan_ref must be rejected cleanly with 422
    cross_sp = client.post(
        f"/api/projects/{slug}/tickets",
        json={
            "plan_ref": pln2["key"],
            "subplan_ref": "SUB-1",
            "draft": {"title": "Mismatched subplan", "acceptance_criteria": ["Nope"], "tier_code": "T2"},
        },
    )
    assert cross_sp.status_code == 422

    # Predicted next ticket key as self-precondition must return 404/422, NEVER 500 IntegrityError
    predicted_self = client.post(
        f"/api/projects/{slug}/tickets",
        json={
            "plan_ref": pln2["key"],
            "draft": {
                "title": "Predicted self dep",
                "acceptance_criteria": ["Should fail cleanly"],
                "precondition_refs": ["TKT-4"],
                "tier_code": "T2",
            },
        },
    )
    assert predicted_self.status_code in (404, 422)

    # Complete TKT-1 so SUB-1 becomes ready_for_alignment
    dev = {"model": "claude-sonnet-5-5", "effort": "medium", "session_id": "d-1"}
    qa = {"model": "gpt-6.3-sol", "effort": "medium", "session_id": "q-1"}
    assert client.post(f"/api/projects/{slug}/tickets/{t1_key}/claim", json={**dev, "stage": "dev"}).status_code == 200
    assert (
        client.post(
            f"/api/projects/{slug}/tickets/{t1_key}/submit-dev",
            json={**dev, "summary": "Done", "tests_run": ["pytest"], "checked_criteria": [1]},
        ).status_code
        == 200
    )
    assert client.post(f"/api/projects/{slug}/tickets/{t1_key}/claim", json={**qa, "stage": "qa"}).status_code == 200
    assert (
        client.post(
            f"/api/projects/{slug}/tickets/{t1_key}/submit-qa",
            json={**qa, "outcome": "pass", "verification_summary": "Ok", "checks_run": ["pytest"]},
        ).status_code
        == 200
    )

    assert client.post(f"/api/projects/{slug}/alignment/subplan/SUB-1/claim", json=planner).status_code == 200

    # Reopening a ticket belonging to PLN-2 during SUB-1 alignment must fail with 422
    bad_reopen = client.post(
        f"/api/projects/{slug}/alignment/subplan/SUB-1/submit",
        json={
            **planner,
            "outcome": "drift",
            "summary": "Wrong plan ticket",
            "drift_findings": ["Cross-plan leak"],
            "reopen_ticket_keys": [t3["key"]],
        },
    )
    assert bad_reopen.status_code == 422

    # Valid reopen of TKT-1 puts TKT-1 into rework and SUB-1 back into active
    good_reopen = client.post(
        f"/api/projects/{slug}/alignment/subplan/SUB-1/submit",
        json={
            **planner,
            "outcome": "drift",
            "summary": "Need edge case handling in core",
            "drift_findings": ["Missing edge case"],
            "reopen_ticket_keys": [t1_key],
        },
    )
    assert good_reopen.status_code == 200
    assert good_reopen.json()["reopened_tickets"] == [t1_key]

    t1_detail = client.get(f"/api/projects/{slug}/tickets/{t1_key}").json()["ticket"]
    assert t1_detail["status"] == "rework"
    assert t1_detail["rework_count"] == 1

    # Rework Dev -> QA -> SUB-1 re-aligns cleanly -> done
    dev2 = {"model": "claude-sonnet-5-5", "effort": "medium", "session_id": "d-2"}
    qa2 = {"model": "gpt-6.3-sol", "effort": "medium", "session_id": "q-2"}
    assert client.post(f"/api/projects/{slug}/tickets/{t1_key}/claim", json={**dev2, "stage": "dev"}).status_code == 200
    assert (
        client.post(
            f"/api/projects/{slug}/tickets/{t1_key}/submit-dev",
            json={**dev2, "summary": "Fixed edge case", "tests_run": ["pytest"]},
        ).status_code
        == 200
    )
    assert client.post(f"/api/projects/{slug}/tickets/{t1_key}/claim", json={**qa2, "stage": "qa"}).status_code == 200
    assert (
        client.post(
            f"/api/projects/{slug}/tickets/{t1_key}/submit-qa",
            json={**qa2, "outcome": "pass", "verification_summary": "Verified edge case", "checks_run": ["pytest"]},
        ).status_code
        == 200
    )
    assert client.post(f"/api/projects/{slug}/alignment/subplan/SUB-1/claim", json=planner).status_code == 200
    realigned = client.post(
        f"/api/projects/{slug}/alignment/subplan/SUB-1/submit",
        json={**planner, "outcome": "aligned", "summary": "SUB-1 now aligned"},
    )
    assert realigned.status_code == 200
    assert realigned.json()["outcome"] == "aligned"


def test_human_overrides_blocked_human_recovery_and_sightings_api(tmp_path: Path) -> None:
    db = tmp_path / "human-sightings.db"
    repo = tmp_path / "human-repo"
    repo.mkdir()
    app = create_app(db_path=db)
    client = TestClient(app)

    slug = client.post("/api/projects", json={"name": "Human Repo", "repo_path": str(repo)}).json()["slug"]
    plan_key = client.post(f"/api/projects/{slug}/plans", json={"title": "Human Plan"}).json()["key"]
    tkt = client.post(
        f"/api/projects/{slug}/tickets",
        json={
            "plan_ref": plan_key,
            "draft": {"title": "Initial title", "acceptance_criteria": ["Works"], "tier_code": "T2"},
        },
    ).json()

    # Claim as Dev, then flag blocked_human via comment -> lease released & status=blocked (human_input)
    dev = {"model": "claude-sonnet-5-5", "effort": "medium", "session_id": "d-block"}
    assert client.post(f"/api/projects/{slug}/tickets/{tkt['key']}/claim", json={**dev, "stage": "dev"}).status_code == 200
    blk = client.post(
        f"/api/projects/{slug}/comments",
        json={
            "entity_type": "ticket",
            "entity_ref": tkt["key"],
            "body_md": "Blocked on product copy",
            "author_type": "agent",
            "flag_blocked_human": True,
        },
    )
    assert blk.status_code == 201
    detail = client.get(f"/api/projects/{slug}/tickets/{tkt['key']}").json()["ticket"]
    assert detail["status"] == "blocked"
    assert detail["blocker"]["category"] == "human_input"
    assert detail["blocker"]["reason"] == "Blocked on product copy"
    assert detail["active_lease"] is None

    # Empty title patch must fail cleanly with 422
    bad_title = client.patch(f"/api/projects/{slug}/tickets/{tkt['key']}", json={"title": "   "})
    assert bad_title.status_code == 422

    # Editing ONLY title + description_md must advance latest_event_seq and emit human_updated_ticket
    seq_before = client.get(f"/api/projects/{slug}/board").json()["latest_event_seq"]
    edit_res = client.patch(
        f"/api/projects/{slug}/tickets/{tkt['key']}",
        json={"title": "Updated title", "description_md": "Clarified product copy"},
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["title"] == "Updated title"
    seq_after = client.get(f"/api/projects/{slug}/board").json()["latest_event_seq"]
    assert seq_after > seq_before

    detail_events = client.get(f"/api/projects/{slug}/tickets/{tkt['key']}").json()["events"]
    assert any(ev["event_type"] == "human_updated_ticket" for ev in detail_events)

    # Human moves ticket back to ready -> blocker cleared -> agent claims it
    assert client.patch(f"/api/projects/{slug}/tickets/{tkt['key']}", json={"status": "ready"}).status_code == 200
    assert client.get(f"/api/projects/{slug}/tickets/{tkt['key']}").json()["ticket"]["blocker"] is None
    assert client.post(f"/api/projects/{slug}/tickets/{tkt['key']}/claim", json={**dev, "stage": "dev"}).status_code == 200

    # Unmapped sighting -> resolve via API -> prime succeeds -> delete mapping
    unmapped_prime = client.post(
        f"/api/projects/{slug}/prime",
        json={"model": "brand-new-model-x", "effort": "high", "session_id": "new-1"},
    )
    assert unmapped_prime.status_code == 200
    assert unmapped_prime.json()["ok"] is False

    sightings = client.get("/api/sightings").json()
    assert len(sightings) == 1
    sid = sightings[0]["id"]

    resolved = client.post(
        f"/api/sightings/{sid}/resolve",
        json={"tier_code": "T3", "display_name": "Brand New Model X"},
    )
    assert resolved.status_code == 200
    mapping_id = resolved.json()["mapping_id"]

    ok_prime = client.post(
        f"/api/projects/{slug}/prime",
        json={"model": "brand-new-model-x", "effort": "high", "session_id": "new-1"},
    )
    assert ok_prime.status_code == 200
    assert ok_prime.json()["ok"] is True
    assert ok_prime.json()["identity"]["tier_code"] == "T3"

    del_map = client.delete(f"/api/matrix/{mapping_id}")
    assert del_map.status_code == 200
    assert del_map.json()["deleted"] is True


def test_project_config_knobs_and_planning_alignment_lease_recovery(tmp_path: Path) -> None:
    db = tmp_path / "config-recovery.db"
    repo_custom = tmp_path / "custom-cfg-repo"
    repo_default = tmp_path / "default-cfg-repo"
    repo_custom.mkdir()
    repo_default.mkdir()

    app = create_app(db_path=db)
    service = app.state.service

    proj = service.create_project(
        name="Custom Config",
        repo_path=str(repo_custom),
        config=ProjectConfig(min_planning_tier_code="T3", align_subplans=False, prevent_self_qa=False),
    )
    slug = proj["slug"]
    plan = service.create_plan(project_ref=slug, title="T3 Planned")

    # T3 planner can claim planning; test stale expiry AND voluntary release_lease
    t3_planner = AgentIdentityInput(model="claude-sonnet-5-5", effort="high", session_id="t3-plan")
    c1 = service.claim_planning(plan_ref=plan["key"], project_ref=slug, identity=t3_planner)
    past = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    with service.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = ? WHERE id = ?", (past, c1["lease"]["id"]))
    assert service.expire_stale_leases_if_due(slug) == 1
    assert service.get_plan_detail(slug, plan["key"])["plan"]["status"] == "needs_plan"

    c2 = service.claim_planning(plan_ref=plan["key"], project_ref=slug, identity=t3_planner)
    service.release_lease(c2["lease"]["id"], reason="abort_plan")
    assert service.get_plan_detail(slug, plan["key"])["plan"]["status"] == "needs_plan"

    # Re-claim and submit a 2-subplan plan
    service.claim_planning(plan_ref=plan["key"], project_ref=slug, identity=t3_planner)
    from the_ticket.core.models import (
        AlignmentSubmissionInput,
        DevSubmissionInput,
        PlanSubmissionInput,
        QaSubmissionInput,
        SubplanDraftInput,
        TicketDraftInput,
    )

    sub = service.submit_plan(
        plan_ref=plan["key"],
        project_ref=slug,
        identity=t3_planner,
        submission=PlanSubmissionInput(
            spec_md="Two subplans with align_subplans=False",
            subplans=[
                SubplanDraftInput(ref="s1", title="S1"),
                SubplanDraftInput(ref="s2", title="S2"),
            ],
            tickets=[
                TicketDraftInput(subplan_ref="s1", title="T1", acceptance_criteria=["Done 1"], tier_code="T2"),
                TicketDraftInput(subplan_ref="s2", title="T2", acceptance_criteria=["Done 2"], tier_code="T2"),
            ],
        ),
    )

    # Same session can QA its own code when prevent_self_qa=False
    same_dev_qa = AgentIdentityInput(model="claude-sonnet-5-5", effort="medium", session_id="same-sess")
    for t in sub["tickets"]:
        service.claim_ticket(ticket_ref=t["key"], stage="dev", project_ref=slug, identity=same_dev_qa)
        service.submit_dev(
            ticket_ref=t["key"],
            project_ref=slug,
            identity=same_dev_qa,
            submission=DevSubmissionInput(summary="Done", tests_run=["pytest"], checked_criteria=[1]),
        )
        service.claim_ticket(ticket_ref=t["key"], stage="qa", project_ref=slug, identity=same_dev_qa)
        service.submit_qa(
            ticket_ref=t["key"],
            project_ref=slug,
            identity=same_dev_qa,
            submission=QaSubmissionInput(outcome="pass", verification_summary="Ok", checks_run=["pytest"]),
        )

    # Because align_subplans=False, both subplans go directly to done and plan goes to ready_for_alignment
    plan_after_qa = service.get_plan_detail(slug, plan["key"])["plan"]
    assert all(sp["status"] == "done" for sp in plan_after_qa["subplans"])
    assert plan_after_qa["status"] == "ready_for_alignment"

    # Alignment lease expiry & manual release_lease both recover plan back to ready_for_alignment
    a1 = service.claim_alignment(entity_type="plan", entity_ref=plan["key"], project_ref=slug, identity=t3_planner)
    with service.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = ? WHERE id = ?", (past, a1["lease"]["id"]))
    assert service.expire_stale_leases_if_due(slug) == 1
    assert service.get_plan_detail(slug, plan["key"])["plan"]["status"] == "ready_for_alignment"

    a2 = service.claim_alignment(entity_type="plan", entity_ref=plan["key"], project_ref=slug, identity=t3_planner)
    service.release_lease(a2["lease"]["id"], reason="defer_align")
    assert service.get_plan_detail(slug, plan["key"])["plan"]["status"] == "ready_for_alignment"

    service.claim_alignment(entity_type="plan", entity_ref=plan["key"], project_ref=slug, identity=t3_planner)
    done_res = service.submit_alignment(
        entity_type="plan",
        entity_ref=plan["key"],
        project_ref=slug,
        identity=t3_planner,
        submission=AlignmentSubmissionInput(outcome="aligned", summary="All good"),
    )
    assert done_res["plan"]["status"] == "done"

    # Also verify allow_self_qa=True overrides prevent_self_qa=True on default project
    def_proj = service.create_project(name="Default Guard", repo_path=str(repo_default))
    def_plan = service.create_plan(project_ref=def_proj["slug"], title="Self QA Escape Hatch")
    def_tkt = service.create_ticket(
        project_ref=def_proj["slug"],
        plan_ref=def_plan["key"],
        draft=TicketDraftInput(title="Quick fix", acceptance_criteria=["Works"], tier_code="T2"),
    )
    solo = AgentIdentityInput(model="claude-sonnet-5-5", effort="medium", session_id="solo-1")
    service.claim_ticket(ticket_ref=def_tkt["key"], stage="dev", project_ref=def_proj["slug"], identity=solo)
    service.submit_dev(
        ticket_ref=def_tkt["key"],
        project_ref=def_proj["slug"],
        identity=solo,
        submission=DevSubmissionInput(summary="Fixed", tests_run=["pytest"], checked_criteria=[1]),
    )
    qa_claimed = service.claim_ticket(
        ticket_ref=def_tkt["key"],
        stage="qa",
        project_ref=def_proj["slug"],
        identity=solo,
        allow_self_qa=True,
    )
    assert qa_claimed["ticket"]["status"] == "in_qa"
