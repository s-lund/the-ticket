"""Cross-surface live integration tests (HTTP Uvicorn + SSE + CLI + MCP on shared SQLite WAL)."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from typer.testing import CliRunner

from the_ticket.api.app import create_app
from the_ticket.cli.main import app as cli_app
from the_ticket.core.db import Database
from the_ticket.core.service import TicketHubService
from the_ticket.mcp_server.server import create_mcp_server

runner = CliRunner()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _parse_mcp_result(res) -> dict:
    blocks = res.content if hasattr(res, "content") else (res[0] if isinstance(res, tuple) else res)
    return json.loads(blocks[0].text)


def test_live_http_server_cli_mcp_and_sse_shared_wal_integration(tmp_path: Path) -> None:
    db = tmp_path / "live-wal.db"
    repo = tmp_path / "wal-repo"
    repo.mkdir()
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"

    app = create_app(db_path=db)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        # Wait for real TCP HTTP server readiness
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                r = httpx.get(f"{base_url}/api/health", timeout=1.0)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.05)
        else:
            raise AssertionError("Live uvicorn server did not become healthy within 10s")

        # Verify guides, SPA root, and API 404 JSON
        seeding_guide = httpx.get(f"{base_url}/guides/seeding.md", timeout=2.0)
        assert seeding_guide.status_code == 200
        assert f"http://127.0.0.1:{port}/api/projects" in seeding_guide.text

        worker_guide = httpx.get(f"{base_url}/guides/worker.md", timeout=2.0)
        assert worker_guide.status_code == 200
        assert f"http://127.0.0.1:{port}/api/projects" in worker_guide.text

        root_res = httpx.get(f"{base_url}/", timeout=2.0)
        assert root_res.status_code == 200

        not_found = httpx.get(f"{base_url}/api/nonexistent", timeout=2.0)
        assert not_found.status_code == 404
        assert not_found.json()["error"] == "not_found"

        # Create project via live HTTP REST
        proj_res = httpx.post(
            f"{base_url}/api/projects",
            json={"name": "Live WAL App", "repo_path": str(repo)},
            timeout=2.0,
        )
        assert proj_res.status_code == 201
        slug = proj_res.json()["slug"]

        # Start live HTTP SSE listener in background thread
        sse_ready = threading.Event()
        sse_stop = threading.Event()
        collected_frames: list[dict[str, str]] = []
        sse_errors: list[BaseException] = []

        def _sse_reader() -> None:
            try:
                with httpx.Client(timeout=httpx.Timeout(connect=3.0, read=1.5, write=2.0, pool=2.0)) as client:
                    with client.stream("GET", f"{base_url}/api/projects/{slug}/events/stream") as resp:
                        assert resp.status_code == 200
                        current: dict[str, str] = {}
                        for line in resp.iter_lines():
                            if sse_stop.is_set():
                                break
                            if line == "":
                                if current:
                                    collected_frames.append(current)
                                    if current.get("event") == "ready":
                                        sse_ready.set()
                                    current = {}
                                continue
                            if line.startswith(":"):
                                continue
                            if ":" in line:
                                k, v = line.split(":", 1)
                                current[k.strip()] = v.strip()
            except httpx.ReadTimeout:
                pass
            except BaseException as exc:
                if not sse_stop.is_set():
                    sse_errors.append(exc)

        sse_thread = threading.Thread(target=_sse_reader, daemon=True)
        sse_thread.start()
        assert sse_ready.wait(timeout=5.0), "SSE stream did not emit ready frame"

        # 1. CLI creates and claims plan against shared SQLite WAL
        r1 = runner.invoke(
            cli_app,
            [
                "plan", "create",
                "--title", "Cross-Surface Auth",
                "--request", "Plan via CLI, dev via MCP, QA via CLI, align via HTTP",
                "--repo", str(repo),
                "--db", str(db),
                "--json",
            ],
        )
        assert r1.exit_code == 0, r1.output
        plan_key = json.loads(r1.output)["key"]

        r2 = runner.invoke(
            cli_app,
            [
                "plan", "claim", plan_key,
                "--repo", str(repo),
                "--model", "gemini-4-neon",
                "--effort", "xhigh",
                "--session", "cross-p1",
                "--db", str(db),
                "--json",
            ],
        )
        assert r2.exit_code == 0, r2.output

        # 2. MCP submits plan, lists work, claims Dev, heartbeats, checks criterion, submits Dev
        mcp = create_mcp_server(str(db))

        async def _mcp_dev_phase() -> str:
            sub = _parse_mcp_result(
                await mcp.call_tool(
                    "ticket_submit_plan",
                    {
                        "plan_key": plan_key,
                        "repo_path": str(repo),
                        "model": "gemini-4-neon",
                        "effort": "xhigh",
                        "session_id": "cross-p1",
                        "spec_md": "Single ticket cross-surface integration test.",
                        "tickets": [
                            {
                                "title": "Implement token check",
                                "acceptance_criteria": ["Validates signature"],
                                "tier_code": "T2",
                            }
                        ],
                    },
                )
            )
            t_key = sub["tickets"][0]["key"]

            work = _parse_mcp_result(
                await mcp.call_tool(
                    "ticket_list_work",
                    {
                        "repo_path": str(repo),
                        "model": "claude-sonnet-5-5",
                        "effort": "medium",
                        "session_id": "mcp-dev-1",
                        "stage": "dev",
                    },
                )
            )
            assert [t["key"] for t in work["queues"]["dev"]] == [t_key]

            claimed = _parse_mcp_result(
                await mcp.call_tool(
                    "ticket_claim",
                    {
                        "ticket_key": t_key,
                        "stage": "dev",
                        "repo_path": str(repo),
                        "model": "claude-sonnet-5-5",
                        "effort": "medium",
                        "session_id": "mcp-dev-1",
                    },
                )
            )
            lease_id = claimed["lease"]["id"]

            hb = _parse_mcp_result(
                await mcp.call_tool("ticket_heartbeat", {"lease_id": lease_id, "extend_minutes": 40})
            )
            assert hb["id"] == lease_id

            chk = _parse_mcp_result(
                await mcp.call_tool(
                    "ticket_check_criterion",
                    {
                        "ticket_key": t_key,
                        "criterion": 1,
                        "checked": True,
                        "evidence_note": "Unit tested",
                        "repo_path": str(repo),
                        "model": "claude-sonnet-5-5",
                        "effort": "medium",
                        "session_id": "mcp-dev-1",
                    },
                )
            )
            assert chk["ticket"]["all_acceptance_criteria_checked"] is True

            dev_sub = _parse_mcp_result(
                await mcp.call_tool(
                    "ticket_submit_dev",
                    {
                        "ticket_key": t_key,
                        "repo_path": str(repo),
                        "model": "claude-sonnet-5-5",
                        "effort": "medium",
                        "session_id": "mcp-dev-1",
                        "summary": "Added signature validator",
                        "tests_run": ["pytest -q (3 passed)"],
                    },
                )
            )
            assert dev_sub["ticket"]["status"] == "ready_for_qa"
            return t_key

        t_key = asyncio.run(_mcp_dev_phase())

        # 3. CLI claims QA and passes it
        r3 = runner.invoke(
            cli_app,
            [
                "claim", t_key,
                "--stage", "qa",
                "--repo", str(repo),
                "--model", "gpt-6.3-sol",
                "--effort", "medium",
                "--session", "cli-qa-1",
                "--db", str(db),
                "--json",
            ],
        )
        assert r3.exit_code == 0, r3.output

        r4 = runner.invoke(
            cli_app,
            [
                "submit-qa", t_key,
                "--outcome", "pass",
                "--summary", "Verified live",
                "--check", "pytest -q",
                "--repo", str(repo),
                "--model", "gpt-6.3-sol",
                "--effort", "medium",
                "--session", "cli-qa-1",
                "--db", str(db),
                "--json",
            ],
        )
        assert r4.exit_code == 0, r4.output

        # 4. Live HTTP REST claims and submits final alignment -> done
        align_ident = {"model": "gemini-4-neon", "effort": "xhigh", "session_id": "http-align-1"}
        ac_res = httpx.post(
            f"{base_url}/api/projects/{slug}/alignment/plan/{plan_key}/claim",
            json=align_ident,
            timeout=2.0,
        )
        assert ac_res.status_code == 200, ac_res.text

        as_res = httpx.post(
            f"{base_url}/api/projects/{slug}/alignment/plan/{plan_key}/submit",
            json={**align_ident, "outcome": "aligned", "summary": "All cross-surface checks pass."},
            timeout=2.0,
        )
        assert as_res.status_code == 200, as_res.text
        assert as_res.json()["plan"]["status"] == "done"

        # Wait briefly for SSE loop (0.4s poll interval) to flush all events
        expected_events = {
            "plan_created",
            "plan_submitted",
            "dev_claimed",
            "dev_submitted",
            "qa_passed",
            "alignment_passed",
        }
        seen_events: set[str] = set()
        wait_until = time.monotonic() + 4.0
        while time.monotonic() < wait_until:
            for frame in list(collected_frames):
                if frame.get("event") == "board_update":
                    payload = json.loads(frame["data"])
                    for ev in payload.get("events", []):
                        seen_events.add(ev["event_type"])
            if expected_events <= seen_events:
                break
            time.sleep(0.1)

        sse_stop.set()
        sse_thread.join(timeout=3.0)
        assert not sse_errors, f"Unexpected SSE errors: {sse_errors}"
        assert expected_events <= seen_events, f"Missing SSE events: {expected_events - seen_events}"
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)

    # Verify durable persistence after server shutdown
    reopened = TicketHubService(Database(db))
    board = reopened.get_board(slug)
    assert board["plans"][0]["status"] == "done"
    assert board["tickets"][0]["status"] == "done"


def test_mcp_resources_and_remaining_tools_integration(tmp_path: Path) -> None:
    db = str(tmp_path / "mcp-extra.db")
    repo = tmp_path / "mcp-extra-repo"
    repo.mkdir()
    TicketHubService(Database(db)).create_project(name="MCP Extra", repo_path=str(repo))
    mcp = create_mcp_server(db)

    async def _run() -> None:
        # Resource reads
        res_ok = await mcp.read_resource("the-ticket://playbooks/dev")
        dev_text = res_ok[0].content if isinstance(res_ok, (list, tuple)) else str(res_ok)
        assert "Dev" in dev_text or "unit" in dev_text.lower()

        res_missing = await mcp.read_resource("the-ticket://playbooks/does-not-exist")
        miss_text = res_missing[0].content if isinstance(res_missing, (list, tuple)) else str(res_missing)
        assert "Unknown playbook" in miss_text

        plan = _parse_mcp_result(
            await mcp.call_tool("ticket_create_plan", {"repo_path": str(repo), "title": "MCP Extra Plan"})
        )
        t1 = _parse_mcp_result(
            await mcp.call_tool(
                "ticket_create_ticket",
                {
                    "repo_path": str(repo),
                    "plan_key": plan["key"],
                    "title": "First ticket",
                    "acceptance_criteria": ["Step 1 works"],
                    "tier_code": "T2",
                },
            )
        )
        t2 = _parse_mcp_result(
            await mcp.call_tool(
                "ticket_create_ticket",
                {
                    "repo_path": str(repo),
                    "plan_key": plan["key"],
                    "title": "Second ticket",
                    "acceptance_criteria": ["Step 2 works"],
                    "tier_code": "T2",
                },
            )
        )
        pre_res = _parse_mcp_result(
            await mcp.call_tool(
                "ticket_set_preconditions",
                {"repo_path": str(repo), "ticket_key": t2["key"], "precondition_refs": [t1["key"]]},
            )
        )
        assert pre_res["ticket"]["is_blocked"] is True
        assert pre_res["ticket"]["preconditions"][0]["key"] == t1["key"]

        # Claim TKT-1, heartbeat, release lease, re-claim, then flag blocked_human via comment
        claim = _parse_mcp_result(
            await mcp.call_tool(
                "ticket_claim",
                {
                    "repo_path": str(repo),
                    "ticket_key": t1["key"],
                    "stage": "dev",
                    "model": "claude-sonnet-5-5",
                    "effort": "medium",
                    "session_id": "mcp-w1",
                },
            )
        )
        lease_id = claim["lease"]["id"]
        hb = _parse_mcp_result(await mcp.call_tool("ticket_heartbeat", {"lease_id": lease_id, "extend_minutes": 20}))
        assert hb["id"] == lease_id

        rel = _parse_mcp_result(await mcp.call_tool("ticket_release_lease", {"lease_id": lease_id, "reason": "paused"}))
        assert rel["released"] is True

        _parse_mcp_result(
            await mcp.call_tool(
                "ticket_claim",
                {
                    "repo_path": str(repo),
                    "ticket_key": t1["key"],
                    "stage": "dev",
                    "model": "claude-sonnet-5-5",
                    "effort": "medium",
                    "session_id": "mcp-w2",
                },
            )
        )
        cmt = _parse_mcp_result(
            await mcp.call_tool(
                "ticket_add_comment",
                {
                    "repo_path": str(repo),
                    "entity_type": "ticket",
                    "entity_key": t1["key"],
                    "body_md": "Need API key decision from human",
                    "flag_blocked_human": True,
                },
            )
        )
        assert cmt["author_type"] == "agent"

        work_after = _parse_mcp_result(
            await mcp.call_tool(
                "ticket_list_work",
                {
                    "repo_path": str(repo),
                    "model": "claude-sonnet-5-5",
                    "effort": "medium",
                    "session_id": "mcp-w3",
                },
            )
        )
        assert work_after["queues"]["dev"] == []

    asyncio.run(_run())


def test_cli_full_command_surface_integration(tmp_path: Path) -> None:
    db = str(tmp_path / "cli-full.db")
    repo = tmp_path / "cli-full-repo"
    repo.mkdir()

    # Create project & list projects
    res = runner.invoke(
        cli_app, ["project", "create", "--name", "CLI Full", "--repo", str(repo), "--db", db, "--json"]
    )
    assert res.exit_code == 0, res.output
    slug = json.loads(res.output)["slug"]

    list_res = runner.invoke(cli_app, ["project", "list", "--db", db, "--json"])
    assert list_res.exit_code == 0, list_res.output
    assert len(json.loads(list_res.output)) == 1

    # Create plan with approval gate, claim & submit, then approve via CLI
    plan_res = runner.invoke(
        cli_app,
        [
            "plan", "create",
            "--title", "CLI Gated Plan",
            "--request", "Test plan gates and CLI surface",
            "--require-plan-approval",
            "--repo", str(repo),
            "--db", db,
            "--json",
        ],
    )
    assert plan_res.exit_code == 0, plan_res.output
    plan_key = json.loads(plan_res.output)["key"]

    assert (
        runner.invoke(
            cli_app,
            [
                "plan", "claim", plan_key,
                "--repo", str(repo), "--model", "gemini-4-neon", "--effort", "xhigh",
                "--session", "cli-p", "--db", db, "--json",
            ],
        ).exit_code
        == 0
    )

    plan_file = tmp_path / "cli-plan.json"
    plan_file.write_text(
        json.dumps(
            {
                "spec_md": "Two-ticket plan for CLI integration",
                "tickets": [
                    {"ref": "a", "title": "Ticket A", "acceptance_criteria": ["A done"], "tier_code": "T1"},
                    {"ref": "b", "title": "Ticket B", "acceptance_criteria": ["B done"], "tier_code": "T1"},
                ],
            }
        ),
        encoding="utf-8",
    )
    sub_res = runner.invoke(
        cli_app,
        [
            "plan", "submit", plan_key, "--file", str(plan_file),
            "--repo", str(repo), "--model", "gemini-4-neon", "--effort", "xhigh",
            "--session", "cli-p", "--db", db, "--json",
        ],
    )
    assert sub_res.exit_code == 0, sub_res.output
    assert json.loads(sub_res.output)["plan"]["status"] == "awaiting_plan_approval"

    app_res = runner.invoke(
        cli_app, ["plan", "approve", plan_key, "--project", slug, "--db", db, "--json"]
    )
    assert app_res.exit_code == 0, app_res.output
    assert json.loads(app_res.output)["status"] == "active"

    # Preconditions --requires and --clear
    p_set = runner.invoke(
        cli_app, ["preconditions", "TKT-2", "--requires", "TKT-1", "--repo", str(repo), "--db", db, "--json"]
    )
    assert p_set.exit_code == 0, p_set.output
    assert json.loads(p_set.output)["ticket"]["is_blocked"] is True

    p_clr = runner.invoke(
        cli_app, ["preconditions", "TKT-2", "--clear", "--repo", str(repo), "--db", db, "--json"]
    )
    assert p_clr.exit_code == 0, p_clr.output
    assert json.loads(p_clr.output)["ticket"]["is_blocked"] is False

    # Work command
    work_res = runner.invoke(
        cli_app,
        ["work", "--repo", str(repo), "--tier", "T1", "--session", "cli-w1", "--stage", "dev", "--db", db, "--json"],
    )
    assert work_res.exit_code == 0, work_res.output
    assert len(json.loads(work_res.output)["queues"]["dev"]) == 2

    # Claim TKT-1, heartbeat & release lease, comment --block-human then human unblock, complete TKT-1 & TKT-2
    c1 = runner.invoke(
        cli_app,
        ["claim", "TKT-1", "--stage", "dev", "--repo", str(repo), "--tier", "T1", "--session", "cli-w1", "--db", db, "--json"],
    )
    assert c1.exit_code == 0, c1.output
    lease_id = json.loads(c1.output)["lease"]["id"]

    assert runner.invoke(cli_app, ["lease", "heartbeat", lease_id, "--minutes", "25", "--db", db, "--json"]).exit_code == 0
    assert runner.invoke(cli_app, ["lease", "release", lease_id, "--reason", "handoff", "--db", db, "--json"]).exit_code == 0

    # Re-claim and comment --block-human
    assert (
        runner.invoke(
            cli_app,
            ["claim", "TKT-1", "--stage", "dev", "--repo", str(repo), "--tier", "T1", "--session", "cli-w2", "--db", db, "--json"],
        ).exit_code
        == 0
    )
    cmt_res = runner.invoke(
        cli_app,
        ["comment", "ticket", "TKT-1", "--body", "Waiting on confirmation", "--block-human", "--repo", str(repo), "--db", db, "--json"],
    )
    assert cmt_res.exit_code == 0, cmt_res.output

    # Unblock via service/human, then finish TKT-1 and TKT-2
    TicketHubService(Database(db)).human_update_ticket(project_ref=slug, ticket_ref="TKT-1", status="ready")

    for t_key in ("TKT-1", "TKT-2"):
        assert (
            runner.invoke(
                cli_app,
                ["claim", t_key, "--stage", "dev", "--repo", str(repo), "--tier", "T1", "--session", f"d-{t_key}", "--db", db, "--json"],
            ).exit_code
            == 0
        )
        assert (
            runner.invoke(
                cli_app,
                [
                    "submit-dev", t_key,
                    "--summary", "Done", "--test", "pytest",
                    "--check-criterion", "1",
                    "--repo", str(repo), "--tier", "T1", "--session", f"d-{t_key}", "--db", db, "--json",
                ],
            ).exit_code
            == 0
        )
        assert (
            runner.invoke(
                cli_app,
                ["claim", t_key, "--stage", "qa", "--repo", str(repo), "--tier", "T1", "--session", f"q-{t_key}", "--db", db, "--json"],
            ).exit_code
            == 0
        )
        assert (
            runner.invoke(
                cli_app,
                [
                    "submit-qa", t_key,
                    "--outcome", "pass", "--summary", "Verified", "--check", "pytest",
                    "--repo", str(repo), "--tier", "T1", "--session", f"q-{t_key}", "--db", db, "--json",
                ],
            ).exit_code
            == 0
        )

    # Align plan via CLI align claim / align submit
    assert (
        runner.invoke(
            cli_app,
            ["align", "claim", "plan", plan_key, "--repo", str(repo), "--tier", "T4", "--session", "cli-a", "--db", db, "--json"],
        ).exit_code
        == 0
    )
    al_sub = runner.invoke(
        cli_app,
        [
            "align", "submit", "plan", plan_key,
            "--outcome", "aligned", "--summary", "Matches spec",
            "--repo", str(repo), "--tier", "T4", "--session", "cli-a", "--db", db, "--json",
        ],
    )
    assert al_sub.exit_code == 0, al_sub.output
    assert json.loads(al_sub.output)["plan"]["status"] == "done"

    # Matrix CLI commands
    m_set = runner.invoke(
        cli_app,
        [
            "matrix", "set",
            "--pattern", "cli-custom*",
            "--effort", "high",
            "--tier", "T3",
            "--name", "CLI Custom",
            "--category", "custom",
            "--db", db,
            "--json",
        ],
    )
    assert m_set.exit_code == 0, m_set.output

    m_list = runner.invoke(cli_app, ["matrix", "list", "--db", db, "--json"])
    assert m_list.exit_code == 0, m_list.output
    assert any(m["model_pattern"] == "cli-custom*" for m in json.loads(m_list.output))

    m_reset = runner.invoke(cli_app, ["matrix", "reset", "--keep-custom", "--db", db, "--json"])
    assert m_reset.exit_code == 0, m_reset.output
    assert any(m["model_pattern"] == "cli-custom*" for m in json.loads(m_reset.output))
