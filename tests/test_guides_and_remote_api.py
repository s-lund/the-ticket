"""Tests for dynamic URL-only handover guides and full remote HTTP API parity."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from the_ticket.api.app import create_app


LOCAL_PATH_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\"),
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:/"),
    re.compile(r"(^|[\s\"'`])/Users/"),
    re.compile(r"(^|[\s\"'`])/home/"),
    re.compile(r"(^|[\s\"'`])~/"),
)


def _assert_no_local_paths(markdown: str) -> None:
    for pattern in LOCAL_PATH_PATTERNS:
        match = pattern.search(markdown)
        assert match is None, f"Found forbidden local filesystem path {match.group(0)!r} in guide"


def test_documentation_hub_discovery_and_navigation(db_path: Path) -> None:
    client = TestClient(create_app(db_path))
    url = client.get("/api/health").json()["documentation_url"]
    assert url == "http://testserver/guides/index.md"
    index = client.get(url)
    assert index.status_code == 200 and "<project_slug>" in index.text
    _assert_no_local_paths(index.text)
    for path in ("/guides", "/guides/", "/llms.txt"):
        assert client.get(path, follow_redirects=False).text == index.text
    assert url in client.get("/guides/missing.md").json()["hint"]
    schema = client.get("/openapi.json").json()
    assert "guides/index.md" in schema["info"]["description"]
    assert "/guides/index.md" in schema["paths"]
    assert "/{full_path}" not in schema["paths"]

    headers = {
        "x-forwarded-host": "tickets.example.com", "x-forwarded-proto": "https", "x-forwarded-prefix": "/hub",
    }
    base = "https://tickets.example.com/hub"
    assert client.get("/api/health", headers=headers).json()["documentation_url"] == f"{base}/guides/index.md"
    for guide in ("index", "seeding", "worker", "roadmap"):
        path = f"/guides/{guide}.md"
        responses = schema["paths"][path]["get"]["responses"]
        assert set(responses["200"]["content"]) == {"text/markdown", "text/plain"}
        assert "application/json" in responses["422"]["content"]
        response = client.get(path, params={"project": "demo-app"}, headers=headers)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/markdown")
        assert response.headers["content-disposition"] == "inline"
        assert response.headers["cache-control"] == "no-cache"
        assert f"{base}/api/projects/demo-app/" in response.text
        assert "<project_slug>" not in response.text and "testserver" not in response.text
        if guide == "index":
            for other in ("seeding", "worker", "roadmap"):
                assert f"]({base}/guides/{other}.md?project=demo-app)" in response.text
            assert f"{base}/openapi.json" in response.text
            assert f"{base}/api/playbooks?project_ref=demo-app" in response.text
        else:
            assert f"]({base}/guides/index.md?project=demo-app)" in response.text
        text = client.get(path, params={"project": "demo-app", "format": "text"}, headers=headers)
        assert text.headers["content-type"].startswith("text/plain")
        assert text.text == response.text
        assert client.get(path, params={"format": "bogus"}).status_code == 422
        escaped = client.get(path, params={"project": "a?b &c\n#link"}).text
        assert "/api/projects/a%3Fb%20%26c%0A%23link/" in escaped
        assert "?project=a%3Fb%20%26c%0A%23link" in escaped


def test_hub_ticket_examples_run_as_written(db_path: Path, project: dict) -> None:
    client = TestClient(create_app(db_path))
    page = client.get("/guides/index.md", params={"project": project["slug"]}).text
    for link in re.findall(r"\]\((http://testserver/[^)]+)\)", page):
        assert client.get(link).status_code == 200, link
    base = "/api/projects/demo-app"
    client.post(base + "/plans", json={"title": "CSV exports"})
    examples = re.findall(r"```http\n(.*?)\n```", page, flags=re.DOTALL)
    assert len(examples) == 3
    for example in examples:
        request_line, body = example.split("\nContent-Type: application/json\n\n")
        method, url = request_line.split()
        response = client.request(method, url, json=json.loads(body))
        assert response.is_success, response.text
    detail = client.get(base + "/tickets/TKT-1").json()
    assert detail["ticket"]["title"] == "Quote CSV fields containing commas"
    assert detail["ticket"]["acceptance_criteria_total"] == 1
    assert detail["comments"][0]["author_type"] == "agent"


def test_documented_http_routes_exist_in_openapi(db_path: Path) -> None:
    client = TestClient(create_app(db_path))
    paths = client.get("/openapi.json").json()["paths"]
    routes = {
        re.compile(re.sub(r"\{[^}]+\}", "[^/]+", path)): methods
        for path, methods in paths.items() if path.startswith("/api/")
    }
    for guide in ("index", "seeding", "worker", "roadmap"):
        page = client.get(f"/guides/{guide}.md?project=demo-app").text
        assert "<project-api>" not in page
        examples = re.findall(r"(GET|POST|PATCH|PUT|DELETE) http://testserver(/api/[^\s`?]+)", page)
        assert examples, guide
        for method, path in examples:
            assert any(pattern.fullmatch(path) and method.lower() in verbs for pattern, verbs in routes.items()), (
                guide, method, path
            )


@pytest.mark.parametrize("endpoint", ["prime", "work"])
def test_get_and_post_work_identity_parity(db_path: Path, project: dict, endpoint: str) -> None:
    client = TestClient(create_app(db_path))
    base = f"/api/projects/{project['slug']}"
    client.post(base + "/plans", json={"title": "Reports"})
    fields = {"tier": "T4", "session_id": "run-1", "branch_or_worktree": "feat/reports", "harness": "test"}
    if endpoint == "work":
        fields["stage"] = "planning"
    path = f"{base}/{endpoint}"
    response = client.get(path, params=fields).json()
    assert response == client.post(path, json=fields).json()
    assert response["ok"] and response["identity"]["branch_or_worktree"] == "feat/reports"
    assert response["next_action"]["stage"] == "planning"
    assert response["next_action"]["entity_type"] == "plan"
    params = client.get("/openapi.json").json()["paths"][f"/api/projects/{{project_ref}}/{endpoint}"]["get"]["parameters"]
    assert fields.keys() <= {param["name"] for param in params if param["in"] == "query"}


def test_guide_endpoints_dynamic_base_url_and_no_local_paths(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "guides.db")
    client = TestClient(app)

    # 1. Default TestClient host
    seeding = client.get("/guides/seeding.md")
    assert seeding.status_code == 200
    assert seeding.headers["content-type"].startswith("text/markdown")
    assert "inline" in seeding.headers.get("content-disposition", "")
    assert "http://testserver/api/projects" in seeding.text
    assert "require_plan_approval" in seeding.text
    assert "claim-planning" in seeding.text
    assert "STOP without writing" in seeding.text or "DO NOT WRITE" in seeding.text
    assert "ticket_submit_plan" in seeding.text
    _assert_no_local_paths(seeding.text)

    worker = client.get("/guides/worker.md")
    assert worker.status_code == 200
    assert worker.headers["content-type"].startswith("text/markdown")
    assert "http://testserver/api/projects" in worker.text
    assert "submit-dev" in worker.text
    assert "submit-qa" in worker.text
    assert "alignment" in worker.text
    assert "EXIT CLEANLY" in worker.text
    assert "ticket_prime" in worker.text
    _assert_no_local_paths(worker.text)

    # 2. Custom LAN host/port dynamically interpolated (zero hardcoded 127.0.0.1:4242)
    lan_seeding = client.get(
        "/guides/seeding.md?project=acme-web",
        headers={"host": "192.168.1.55:4310"},
    )
    assert lan_seeding.status_code == 200
    assert "http://192.168.1.55:4310/api/projects/acme-web/plans" in lan_seeding.text
    assert "127.0.0.1:4242" not in lan_seeding.text
    assert "testserver" not in lan_seeding.text
    _assert_no_local_paths(lan_seeding.text)

    # 3. Reverse-proxy forwarded headers (https + host + prefix)
    proxied_worker = client.get(
        "/guides/worker.md?project=acme-web",
        headers={
            "x-forwarded-proto": "https",
            "x-forwarded-host": "tickets.example.com",
            "x-forwarded-prefix": "/hub",
        },
    )
    assert proxied_worker.status_code == 200
    assert "https://tickets.example.com/hub/api/projects/acme-web/prime" in proxied_worker.text
    assert "https://tickets.example.com/hub/guides/seeding.md" in proxied_worker.text
    assert "127.0.0.1:4242" not in proxied_worker.text
    _assert_no_local_paths(proxied_worker.text)

    # 4. Live capability tier edits reflect immediately in served guides
    patch_res = client.patch(
        "/api/tiers/T2",
        json={"sizing_guidance": "Custom T2 guidance for remote verification"},
    )
    assert patch_res.status_code == 200
    assert "Custom T2 guidance for remote verification" in client.get("/guides/seeding.md").text
    assert "Custom T2 guidance for remote verification" in client.get("/guides/worker.md").text

    # 5. Unknown /guides/* returns JSON 404, not SPA index.html
    missing = client.get("/guides/unknown.md")
    assert missing.status_code == 404
    assert missing.json()["error"] == "not_found"


def test_remote_seeding_and_worker_full_http_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(db_path=tmp_path / "remote.db")
    client = TestClient(app)

    # Hub-host env vars must NEVER leak into remote HTTP identity resolution
    monkeypatch.setenv("TICKET_TIER", "T4")
    monkeypatch.setenv("TICKET_MODEL", "host-local-model")
    monkeypatch.setenv("TICKET_EFFORT", "xhigh")

    # 1. Remote Seeding model registers project using a Git URL (no local filesystem path)
    proj_res = client.post(
        "/api/projects",
        json={
            "name": "Remote Service",
            "slug": "remote-service",
            "repo_path": "https://github.com/acme/remote-service.git",
            "description": "API backend developed from multiple machines",
        },
    )
    assert proj_res.status_code == 201
    slug = proj_res.json()["slug"]
    assert slug == "remote-service"

    # Duplicate normalized URL (trailing slash + uppercase) is rejected cleanly with 409
    dup_res = client.post(
        "/api/projects",
        json={
            "name": "Remote Service Dup",
            "repo_path": "HTTPS://GITHUB.COM/ACME/REMOTE-SERVICE.GIT/",
        },
    )
    assert dup_res.status_code == 409

    # Missing identity over HTTP must NOT inherit host env vars
    missing_ident = client.post(f"/api/projects/{slug}/prime", json={})
    assert missing_ident.status_code == 200
    assert missing_ident.json()["ok"] is False
    assert missing_ident.json()["identity"]["reason"] == "missing_model"

    # Single playbook endpoint works & returns 404 on unknown stage
    pb_plan = client.get(f"/api/playbooks/planning?project_ref={slug}")
    assert pb_plan.status_code == 200
    assert pb_plan.json()["stage_key"] == "planning"
    assert client.get("/api/playbooks/no-such-stage").status_code == 404

    # 2. Seeding model creates Plan with top-level require_plan_approval=True
    plan_res = client.post(
        f"/api/projects/{slug}/plans",
        json={
            "title": "Remote Auth Overhaul",
            "raw_request": "Add JWT auth and rate limiting across 2 subplans.",
            "require_plan_approval": True,
            "actor_type": "agent",
            "actor_label": "Seeder T4",
        },
    )
    assert plan_res.status_code == 201
    plan_key = plan_res.json()["key"]
    assert plan_res.json()["effective_gates"]["require_plan_approval"] is True

    # Lower tier cannot claim planning (403)
    low_claim = client.post(
        f"/api/projects/{slug}/plans/{plan_key}/claim-planning",
        json={"model": "claude-sonnet-5-5", "effort": "medium", "session_id": "low-1"},
    )
    assert low_claim.status_code == 403

    # T4 planner primes, claims planning, reads playbooks, heartbeats lease, submits DAG atomically
    planner_ident = {"model": "gemini-4-neon", "effort": "xhigh", "session_id": "seeder-1"}
    primed_p = client.post(f"/api/projects/{slug}/prime", json=planner_ident)
    assert primed_p.status_code == 200
    assert primed_p.json()["ok"] is True
    assert primed_p.json()["can_plan_or_align"] is True
    assert primed_p.json()["next_action"]["action"] == "claim_planning"

    claimed_p = client.post(
        f"/api/projects/{slug}/plans/{plan_key}/claim-planning",
        json=planner_ident,
    )
    assert claimed_p.status_code == 200
    assert "planning" in claimed_p.json()["playbooks"]
    assert claimed_p.json()["playbook"] == claimed_p.json()["playbooks"]["planning"]
    assert "sizing_rubric" in claimed_p.json()["playbooks"]
    plan_lease_id = claimed_p.json()["lease"]["id"]

    hb = client.post(f"/api/leases/{plan_lease_id}/heartbeat", json={"extend_minutes": 45})
    assert hb.status_code == 200
    assert hb.json()["id"] == plan_lease_id

    sub_res = client.post(
        f"/api/projects/{slug}/plans/{plan_key}/submit",
        json={
            **planner_ident,
            "spec_md": "Implement JWT middleware in SP1, then add rate limiter in SP2.",
            "goals": ["JWT verified on protected routes", "Rate limits enforced per token"],
            "non_goals": ["OAuth2 social login"],
            "acceptance_criteria": ["Protected endpoints reject invalid tokens and enforce burst limits"],
            "subplans": [
                {
                    "ref": "sp-auth",
                    "title": "JWT Verification",
                    "scope_md": "Token parser & middleware",
                    "interfaces_md": "request.state.user_id: str",
                },
                {
                    "ref": "sp-rate",
                    "title": "Rate Limiter",
                    "scope_md": "Per-user token bucket",
                    "interfaces_md": "Consumes request.state.user_id",
                    "depends_on_refs": ["sp-auth"],
                },
            ],
            "tickets": [
                {
                    "ref": "t-jwt",
                    "subplan_ref": "sp-auth",
                    "title": "Add JWT verification middleware",
                    "description_md": "Validate signature and exp claim.",
                    "acceptance_criteria": [
                        "Valid JWT attaches user_id to request.state",
                        "Expired or malformed JWT returns 401",
                    ],
                    "file_hints": ["src/auth.py"],
                    "tier_code": "T2",
                },
                {
                    "ref": "t-rate",
                    "subplan_ref": "sp-rate",
                    "title": "Add per-user rate limiter",
                    "description_md": "Enforce sliding window limit.",
                    "acceptance_criteria": ["Exceeding limit returns 429"],
                    "file_hints": ["src/ratelimit.py"],
                    "tier_code": "T3",
                    "precondition_refs": ["t-jwt"],
                },
            ],
        },
    )
    assert sub_res.status_code == 200
    assert sub_res.json()["plan"]["status"] == "awaiting_plan_approval"
    t1_key, t2_key = [t["key"] for t in sub_res.json()["tickets"]]

    # Human approves plan so tickets become ready
    approved = client.post(f"/api/projects/{slug}/plans/{plan_key}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "active"

    # 3. T1 worker checks prime/work via GET -> nothing matches T1 -> exits cleanly
    t1_prime = client.get(
        f"/api/projects/{slug}/prime",
        params={"model": "gemini-3.8-flash", "effort": "low", "session_id": "t1-idle"},
    )
    assert t1_prime.status_code == 200
    assert t1_prime.json()["ok"] is True
    assert t1_prime.json()["next_action"] is None
    assert t1_prime.json()["queues"]["dev"] == []
    assert "T2 Standard (Dev)" in t1_prime.json()["other_tiers_waiting"]

    # 4. T2 worker lists dev work, tries start-work + stop-work, then claims TKT-1
    t2_dev = {"model": "claude-sonnet-5-5", "effort": "medium", "session_id": "dev-t2-1"}
    t2_work = client.post(f"/api/projects/{slug}/work", json={**t2_dev, "stage": "dev"})
    assert t2_work.json()["next_action"]["entity_type"] == "ticket"
    assert t2_work.status_code == 200
    assert [t["key"] for t in t2_work.json()["queues"]["dev"]] == [t1_key]

    # Strict tier check: T2 cannot claim T3 ticket (403)
    wrong_tier = client.post(
        f"/api/projects/{slug}/tickets/{t2_key}/claim",
        json={**t2_dev, "stage": "dev"},
    )
    assert wrong_tier.status_code == 403

    # Agent start-work locks TKT-1; another agent stop-work is rejected (409); owner stops cleanly
    started = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/start-work",
        json={**t2_dev, "branch_or_worktree": "feat/jwt"},
    )
    assert started.status_code == 200
    assert started.json()["ticket"]["status"] == "in_dev"
    assert started.json()["playbook"]["stage_key"] == "dev"

    bad_stop = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/stop-work",
        json={"model": "claude-sonnet-5-5", "effort": "medium", "session_id": "other-dev", "reason": "hijack"},
    )
    assert bad_stop.status_code == 409

    good_stop = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/stop-work",
        json={**t2_dev, "reason": "handoff"},
    )
    assert good_stop.status_code == 200
    assert good_stop.json()["ticket"]["status"] == "ready"

    # Re-claim via /claim
    dev_claim = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/claim",
        json={**t2_dev, "stage": "dev"},
    )
    assert dev_claim.status_code == 200
    assert dev_claim.json()["playbook"]["stage_key"] == "dev"

    # Submitting dev before checking criteria fails (422)
    unchecked_sub = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/submit-dev",
        json={**t2_dev, "summary": "Added JWT middleware", "tests_run": ["pytest -q"]},
    )
    assert unchecked_sub.status_code == 422

    # Check criterion 1 via PATCH with agent identity, criterion 2 via submit-dev checked_criteria
    other_check = client.patch(
        f"/api/projects/{slug}/tickets/{t1_key}/criteria/1",
        json={"checked": True, "model": "claude-sonnet-5-5", "effort": "medium", "session_id": "other-dev"},
    )
    assert other_check.status_code == 409

    chk1 = client.patch(
        f"/api/projects/{slug}/tickets/{t1_key}/criteria/1",
        json={"checked": True, "evidence_note": "Unit tested valid JWT", **t2_dev},
    )
    assert chk1.status_code == 200
    assert chk1.json()["criterion"]["checked_by_type"] == "agent"

    dev_sub = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/submit-dev",
        json={
            **t2_dev,
            "summary": "Added JWT verification middleware",
            "tests_run": ["pytest tests/test_auth.py (5 passed)"],
            "files_changed": ["src/auth.py", "tests/test_auth.py"],
            "checked_criteria": [{"criterion": 2, "checked": True, "evidence_note": "401 verified"}],
        },
    )
    assert dev_sub.status_code == 200
    assert dev_sub.json()["ticket"]["status"] == "ready_for_qa"

    # Self-QA is rejected (409)
    self_qa = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/claim",
        json={**t2_dev, "stage": "qa"},
    )
    assert self_qa.status_code == 409

    # 5. Fresh T2 QA worker verifies and passes TKT-1 -> SUB-1 becomes ready_for_alignment
    t2_qa = {"tier": "T2", "session_id": "qa-t2-1"}
    qa_list = client.get(
        f"/api/projects/{slug}/work",
        params={"tier": "T2", "session_id": "qa-t2-1", "stage": "qa"},
    )
    assert qa_list.status_code == 200
    assert qa_list.json()["next_action"]["entity_type"] == "ticket"
    assert [t["key"] for t in qa_list.json()["queues"]["qa"]] == [t1_key]

    qa_claim = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/claim",
        json={**t2_qa, "stage": "qa"},
    )
    assert qa_claim.status_code == 200
    assert qa_claim.json()["playbook"]["stage_key"] == "qa"

    qa_pass = client.post(
        f"/api/projects/{slug}/tickets/{t1_key}/submit-qa",
        json={
            **t2_qa,
            "outcome": "pass",
            "verification_summary": "Verified valid & expired JWT handling.",
            "checks_run": ["pytest tests/test_auth.py"],
        },
    )
    assert qa_pass.status_code == 200
    assert qa_pass.json()["ticket"]["status"] == "qa_passed"

    # 6. T4 worker aligns SUB-1 -> unlocks SUB-2 & TKT-2!
    align_t4 = {"model": "claude-opus-5-5", "effort": "high", "session_id": "align-1"}
    action = client.post(f"/api/projects/{slug}/prime", json=align_t4).json()["next_action"]
    assert (action["stage"], action["entity_type"], action["key"]) == ("alignment", "subplan", "SUB-1")
    sub1_claim = client.post(
        f"/api/projects/{slug}/alignment/subplan/SUB-1/claim",
        json=align_t4,
    )
    assert sub1_claim.status_code == 200
    assert sub1_claim.json()["playbooks"]["alignment"]["stage_key"] == "alignment"
    assert sub1_claim.json()["playbook"] == sub1_claim.json()["playbooks"]["alignment"]

    sub1_done = client.post(
        f"/api/projects/{slug}/alignment/subplan/SUB-1/submit",
        json={**align_t4, "outcome": "aligned", "summary": "Auth subplan matches interface contract."},
    )
    assert sub1_done.status_code == 200
    assert sub1_done.json()["outcome"] == "aligned"

    # 7. T3 worker claims TKT-2, tests agent comment + lease release, then completes Dev & QA
    t3_dev = {"model": "claude-sonnet-5-5", "effort": "high", "session_id": "dev-t3-1"}
    t2_claim = client.post(
        f"/api/projects/{slug}/tickets/{t2_key}/claim",
        json={**t3_dev, "stage": "dev"},
    )
    assert t2_claim.status_code == 200
    t2_lease_id = t2_claim.json()["lease"]["id"]

    # Release lease as agent and re-claim
    rel = client.post(
        f"/api/leases/{t2_lease_id}/release",
        json={"reason": "paused", "actor_type": "agent", "actor_label": "Dev T3"},
    )
    assert rel.status_code == 200
    assert rel.json()["released"] is True

    # Add agent comment (non-blocking)
    cmt = client.post(
        f"/api/projects/{slug}/comments",
        json={
            "entity_type": "ticket",
            "entity_ref": t2_key,
            "body_md": "Confirmed burst limit defaults to 60 req/min.",
            "author_type": "agent",
            "author_label": "Dev T3",
        },
    )
    assert cmt.status_code == 201
    assert cmt.json()["author_type"] == "agent"

    assert client.post(
        f"/api/projects/{slug}/tickets/{t2_key}/claim",
        json={**t3_dev, "stage": "dev"},
    ).status_code == 200
    assert client.post(
        f"/api/projects/{slug}/tickets/{t2_key}/submit-dev",
        json={
            **t3_dev,
            "summary": "Added sliding window rate limiter",
            "tests_run": ["pytest tests/test_ratelimit.py (4 passed)"],
            "checked_criteria": [1],
        },
    ).status_code == 200

    t3_qa = {"model": "gemini-4-neon", "effort": "medium", "session_id": "qa-t3-1"}
    assert client.post(
        f"/api/projects/{slug}/tickets/{t2_key}/claim",
        json={**t3_qa, "stage": "qa"},
    ).status_code == 200
    assert client.post(
        f"/api/projects/{slug}/tickets/{t2_key}/submit-qa",
        json={
            **t3_qa,
            "outcome": "pass",
            "verification_summary": "429 triggered at threshold.",
            "checks_run": ["pytest tests/test_ratelimit.py"],
        },
    ).status_code == 200

    # 8. Align SUB-2 and final Plan PLN-1 -> DONE!
    assert client.post(
        f"/api/projects/{slug}/alignment/subplan/SUB-2/claim",
        json=align_t4,
    ).status_code == 200
    assert client.post(
        f"/api/projects/{slug}/alignment/subplan/SUB-2/submit",
        json={**align_t4, "outcome": "aligned", "summary": "Rate limiter aligns with SP2."},
    ).status_code == 200

    assert client.post(
        f"/api/projects/{slug}/alignment/plan/{plan_key}/claim",
        json=align_t4,
    ).status_code == 200
    final_align = client.post(
        f"/api/projects/{slug}/alignment/plan/{plan_key}/submit",
        json={**align_t4, "outcome": "aligned", "summary": "Full plan delivered end-to-end."},
    )
    assert final_align.status_code == 200
    assert final_align.json()["plan"]["status"] == "done"
