"""Integration tests for the Typer CLI and FastMCP server."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from typer.testing import CliRunner

from the_ticket.cli.main import app as cli_app
from the_ticket.mcp_server.server import create_mcp_server

runner = CliRunner()


def test_cli_end_to_end_flow(tmp_path: Path) -> None:
    db = str(tmp_path / "cli.db")
    repo = tmp_path / "my-repo"
    repo.mkdir()

    res = runner.invoke(
        cli_app, ["project", "create", "--name", "My Repo", "--repo", str(repo), "--db", db, "--json"]
    )
    assert res.exit_code == 0, res.output
    proj = json.loads(res.output)
    assert proj["slug"] == "my-repo"

    res = runner.invoke(
        cli_app,
        ["plan", "create", "--title", "Add Healthcheck", "--request", "Expose /health", "--repo", str(repo), "--db", db, "--json"],
    )
    assert res.exit_code == 0, res.output
    plan = json.loads(res.output)
    assert plan["key"] == "PLN-1"

    res = runner.invoke(
        cli_app,
        ["prime", "--repo", str(repo), "--model", "gemini-4-neon", "--effort", "xhigh", "--session", "p1", "--db", db, "--json"],
    )
    assert res.exit_code == 0, res.output
    primed = json.loads(res.output)
    assert primed["ok"] is True
    assert primed["identity"]["tier_code"] == "T4"
    assert len(primed["queues"]["planning"]) == 1

    res = runner.invoke(
        cli_app,
        ["plan", "claim", "PLN-1", "--repo", str(repo), "--model", "gemini-4-neon", "--effort", "xhigh", "--session", "p1", "--db", db, "--json"],
    )
    assert res.exit_code == 0, res.output

    payload_file = tmp_path / "plan.json"
    payload_file.write_text(
        json.dumps(
            {
                "spec_md": "Add GET /health endpoint returning ok=true",
                "goals": ["Health endpoint responds 200"],
                "tickets": [
                    {
                        "title": "Add /health route",
                        "acceptance_criteria": ["GET /health returns 200"],
                        "tier_code": "T1",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    res = runner.invoke(
        cli_app,
        [
            "plan", "submit", "PLN-1", "--file", str(payload_file),
            "--repo", str(repo), "--model", "gemini-4-neon", "--effort", "xhigh",
            "--session", "p1", "--db", db, "--json",
        ],
    )
    assert res.exit_code == 0, res.output

    # Create standalone ticket via CLI with precondition & multiple criteria
    res = runner.invoke(
        cli_app,
        [
            "create",
            "--plan", "PLN-1",
            "--title", "Add readiness probe",
            "--criterion", "GET /ready returns 200",
            "--criterion", "Checks DB connectivity",
            "--precondition", "TKT-1",
            "--tier", "T1",
            "--repo", str(repo),
            "--db", db,
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    t2 = json.loads(res.output)
    assert t2["key"] == "TKT-2"
    assert t2["is_blocked"] is True
    assert t2["preconditions"][0]["key"] == "TKT-1"
    assert t2["acceptance_criteria_total"] == 2
    assert t2["acceptance_criteria_checked"] == 0

    # Claiming TKT-2 before precondition TKT-1 finishes must fail
    blocked_claim = runner.invoke(
        cli_app,
        ["claim", "TKT-2", "--stage", "dev", "--repo", str(repo), "--model", "gemini-3.8-flash", "--effort", "low", "--session", "dev-1", "--db", db, "--json"],
    )
    assert blocked_claim.exit_code == 1

    # Claim TKT-1, attempt submit-dev before checking criterion -> fails; check -> succeeds!
    res = runner.invoke(
        cli_app,
        ["claim", "TKT-1", "--stage", "dev", "--repo", str(repo), "--model", "gemini-3.8-flash", "--effort", "low", "--session", "dev-1", "--db", db, "--json"],
    )
    assert res.exit_code == 0, res.output
    fail_dev = runner.invoke(
        cli_app,
        ["submit-dev", "TKT-1", "--summary", "Added route", "--test", "pytest", "--repo", str(repo), "--model", "gemini-3.8-flash", "--effort", "low", "--session", "dev-1", "--db", db, "--json"],
    )
    assert fail_dev.exit_code == 1

    chk = runner.invoke(
        cli_app,
        ["check", "TKT-1", "--criterion", "1", "--note", "curl verified 200", "--repo", str(repo), "--model", "gemini-3.8-flash", "--effort", "low", "--session", "dev-1", "--db", db, "--json"],
    )
    assert chk.exit_code == 0, chk.output
    assert json.loads(chk.output)["ticket"]["all_acceptance_criteria_checked"] is True

    ok_dev = runner.invoke(
        cli_app,
        ["submit-dev", "TKT-1", "--summary", "Added route", "--test", "pytest", "--repo", str(repo), "--model", "gemini-3.8-flash", "--effort", "low", "--session", "dev-1", "--db", db, "--json"],
    )
    assert ok_dev.exit_code == 0, ok_dev.output

    # Pass QA on TKT-1 -> unblocks TKT-2!
    res = runner.invoke(
        cli_app,
        ["claim", "TKT-1", "--stage", "qa", "--repo", str(repo), "--model", "claude-haiku-5-5", "--effort", "low", "--session", "qa-1", "--db", db, "--json"],
    )
    assert res.exit_code == 0, res.output
    res = runner.invoke(
        cli_app,
        ["submit-qa", "TKT-1", "--outcome", "pass", "--summary", "Verified", "--check", "pytest", "--repo", str(repo), "--model", "claude-haiku-5-5", "--effort", "low", "--session", "qa-1", "--db", db, "--json"],
    )
    assert res.exit_code == 0, res.output

    # TKT-2 can now be marked as being worked on via CLI start-work, blocking parallel claims, then stopped via stop-work!
    res = runner.invoke(
        cli_app,
        ["start-work", "TKT-2", "--by", "Gemini CLI", "--branch", "feat/ready", "--repo", str(repo), "--db", db, "--json"],
    )
    assert res.exit_code == 0, res.output
    started = json.loads(res.output)
    assert started["ticket"]["status"] == "in_dev"
    assert started["ticket"]["worked_on_by"] == "Gemini CLI"

    dup_claim = runner.invoke(
        cli_app,
        ["claim", "TKT-2", "--stage", "dev", "--repo", str(repo), "--model", "gemini-3.8-flash", "--effort", "low", "--session", "dev-2", "--db", db, "--json"],
    )
    assert dup_claim.exit_code == 1

    stop = runner.invoke(
        cli_app,
        ["stop-work", "TKT-2", "--human", "--repo", str(repo), "--db", db, "--json"],
    )
    assert stop.exit_code == 0, stop.output
    assert json.loads(stop.output)["ticket"]["status"] == "ready"

    # Now agent dev-2 can claim TKT-2 cleanly
    res = runner.invoke(
        cli_app,
        ["claim", "TKT-2", "--stage", "dev", "--repo", str(repo), "--model", "gemini-3.8-flash", "--effort", "low", "--session", "dev-2", "--db", db, "--json"],
    )
    assert res.exit_code == 0, res.output

    # Setup command outputs all 5 harnesses
    setup_res = runner.invoke(cli_app, ["setup", "all", "--json"])
    assert setup_res.exit_code == 0, setup_res.output
    harnesses = {h["id"] for h in json.loads(setup_res.output)}
    assert harnesses == {"antigravity", "claude-code", "codex", "cursor", "opencode"}


def test_mcp_server_tools_end_to_end(tmp_path: Path) -> None:
    db = str(tmp_path / "mcp.db")
    repo = tmp_path / "mcp-repo"
    repo.mkdir()

    # Register project via CLI or core
    from the_ticket.core.db import Database
    from the_ticket.core.service import TicketHubService

    TicketHubService(Database(db)).create_project(name="MCP Repo", repo_path=str(repo))
    mcp = create_mcp_server(db)

    async def _exercise() -> None:
        tools = await mcp.list_tools()
        tool_names = {t.name for t in tools}
        assert {
            "ticket_prime",
            "ticket_claim_planning",
            "ticket_submit_plan",
            "ticket_create_ticket",
            "ticket_set_preconditions",
            "ticket_check_criterion",
            "ticket_start_work",
            "ticket_stop_work",
            "ticket_claim",
            "ticket_submit_dev",
            "ticket_submit_qa",
            "ticket_claim_alignment",
            "ticket_submit_alignment",
        } <= tool_names

        def _parse(res):
            blocks = res.content if hasattr(res, "content") else (res[0] if isinstance(res, tuple) else res)
            return json.loads(blocks[0].text)

        created = _parse(await mcp.call_tool("ticket_create_plan", {"repo_path": str(repo), "title": "MCP Plan"}))
        assert created["key"] == "PLN-1"

        primed = _parse(
            await mcp.call_tool(
                "ticket_prime",
                {"repo_path": str(repo), "model": "claude-opus-5-5", "effort": "max", "session_id": "mcp-p"},
            )
        )
        assert primed["ok"] is True
        assert primed["identity"]["tier_code"] == "T4"

        await mcp.call_tool(
            "ticket_claim_planning",
            {"plan_key": "PLN-1", "repo_path": str(repo), "model": "claude-opus-5-5", "effort": "max", "session_id": "mcp-p"},
        )
        sub = _parse(
            await mcp.call_tool(
                "ticket_submit_plan",
                {
                    "plan_key": "PLN-1",
                    "repo_path": str(repo),
                    "model": "claude-opus-5-5",
                    "effort": "max",
                    "session_id": "mcp-p",
                    "spec_md": "Tiny plan via MCP",
                    "tickets": [
                        {"title": "Implement helper", "acceptance_criteria": ["Unit tested"], "tier_code": "T2"}
                    ],
                },
            )
        )
        t_key = sub["tickets"][0]["key"]

        # Start work via ticket_start_work -> blocks parallel model -> stop -> re-claim -> Dev -> QA -> Alignment
        started_mcp = _parse(
            await mcp.call_tool(
                "ticket_start_work",
                {"ticket_key": t_key, "repo_path": str(repo), "model": "claude-sonnet-5-5", "effort": "low", "session_id": "mcp-d"},
            )
        )
        assert started_mcp["ticket"]["status"] == "in_dev"
        assert started_mcp["ticket"]["is_being_worked_on"] is True

        parallel_blocked = _parse(
            await mcp.call_tool(
                "ticket_start_work",
                {"ticket_key": t_key, "repo_path": str(repo), "model": "gpt-6.3-sol", "effort": "medium", "session_id": "mcp-other"},
            )
        )
        assert parallel_blocked["error"] == "conflict"

        stopped_mcp = _parse(
            await mcp.call_tool(
                "ticket_stop_work",
                {"ticket_key": t_key, "repo_path": str(repo), "model": "claude-sonnet-5-5", "effort": "low", "session_id": "mcp-d"},
            )
        )
        assert stopped_mcp["ticket"]["status"] == "ready"

        # Dev -> QA -> Alignment all through MCP
        await mcp.call_tool(
            "ticket_claim",
            {"ticket_key": t_key, "stage": "dev", "repo_path": str(repo), "model": "claude-sonnet-5-5", "effort": "low", "session_id": "mcp-d"},
        )
        # Cannot submit dev before acceptance criteria are check-marked
        blocked_submit = _parse(
            await mcp.call_tool(
                "ticket_submit_dev",
                {
                    "ticket_key": t_key,
                    "repo_path": str(repo),
                    "model": "claude-sonnet-5-5",
                    "effort": "low",
                    "session_id": "mcp-d",
                    "summary": "Implemented helper",
                    "tests_run": ["pytest -q"],
                },
            )
        )
        assert blocked_submit["error"] == "validation_error"

        checked_res = _parse(
            await mcp.call_tool(
                "ticket_check_criterion",
                {
                    "ticket_key": t_key,
                    "criterion": 1,
                    "checked": True,
                    "evidence_note": "Unit tests added and passing",
                    "repo_path": str(repo),
                    "model": "claude-sonnet-5-5",
                    "effort": "low",
                    "session_id": "mcp-d",
                },
            )
        )
        assert checked_res["ticket"]["all_acceptance_criteria_checked"] is True

        await mcp.call_tool(
            "ticket_submit_dev",
            {
                "ticket_key": t_key,
                "repo_path": str(repo),
                "model": "claude-sonnet-5-5",
                "effort": "low",
                "session_id": "mcp-d",
                "summary": "Implemented helper",
                "tests_run": ["pytest -q"],
            },
        )
        await mcp.call_tool(
            "ticket_claim",
            {"ticket_key": t_key, "stage": "qa", "repo_path": str(repo), "model": "gpt-6.3-sol", "effort": "medium", "session_id": "mcp-q"},
        )
        await mcp.call_tool(
            "ticket_submit_qa",
            {
                "ticket_key": t_key,
                "repo_path": str(repo),
                "model": "gpt-6.3-sol",
                "effort": "medium",
                "session_id": "mcp-q",
                "outcome": "pass",
                "verification_summary": "All good",
                "checks_run": ["pytest -q"],
            },
        )
        await mcp.call_tool(
            "ticket_claim_alignment",
            {"entity_type": "plan", "entity_key": "PLN-1", "repo_path": str(repo), "model": "claude-opus-5-5", "effort": "max", "session_id": "mcp-a"},
        )
        aligned = _parse(
            await mcp.call_tool(
                "ticket_submit_alignment",
                {
                    "entity_type": "plan",
                    "entity_key": "PLN-1",
                    "repo_path": str(repo),
                    "model": "claude-opus-5-5",
                    "effort": "max",
                    "session_id": "mcp-a",
                    "outcome": "aligned",
                    "summary": "Matches spec.",
                },
            )
        )
        assert aligned["plan"]["status"] == "done"

    asyncio.run(_exercise())
