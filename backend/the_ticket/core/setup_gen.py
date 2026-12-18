"""Generate minimal MCP and bootstrap instruction snippets for supported agent harnesses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

HARNESS_IDS = ("antigravity", "claude-code", "codex", "cursor", "opencode")

BOOTSTRAP_POINTER = """# the-ticket Workflow

This repository tracks plans, subplans, dev tickets, QA, and plan alignment in `the-ticket`.

1. Start by calling `ticket_prime` (MCP) or running `ticket prime --repo . --model "<your-model>" --effort "<your-effort>"` (CLI).
2. If you do not know your exact model or thinking effort, check `TICKET_MODEL` / `TICKET_EFFORT` / `TICKET_TIER` env vars or ask the user once — never guess.
3. Always claim / mark a ticket as being worked on (`ticket_claim` or `ticket_start_work`) BEFORE making edits so parallel models never pick up the same ticket.
4. Strict tier matching applies: only claim work returned for your resolved capability tier (`Planning` and `Plan Alignment` require the top tier).
5. Claiming any item returns the exact stage playbook (`planning`, `dev`, `qa`, or `alignment`). Follow that playbook, check off every acceptance criterion once fulfilled, and submit required proof/evidence.
"""


def _repo_root() -> str:
    # .../the-ticket/backend/the_ticket/core/setup_gen.py -> parents[3] == the-ticket
    return str(Path(__file__).resolve().parents[3])


def build_harness_snippets(project_repo_path: str | None = None, hub_root: str | None = None) -> list[dict[str, Any]]:
    root = hub_root or _repo_root()
    uv_args = ["--directory", root, "run", "the-ticket-mcp"]
    mcp_entry = {
        "command": "uv",
        "args": uv_args,
        "env": {
            "TICKET_HARNESS": "",
        },
    }

    antigravity_mcp = json.dumps(
        {"mcpServers": {"the-ticket": {**mcp_entry, "env": {"TICKET_HARNESS": "antigravity"}}}},
        indent=2,
    )
    antigravity_skill = (
        "---\n"
        "name: the-ticket\n"
        "description: Connect to the local the-ticket hub for planning, dev tickets, QA, and plan alignment.\n"
        "---\n\n"
        + BOOTSTRAP_POINTER
    )

    claude_mcp_cmd = f'claude mcp add the-ticket -- uv --directory "{root}" run the-ticket-mcp'
    claude_mcp_json = json.dumps(
        {"mcpServers": {"the-ticket": {**mcp_entry, "env": {"TICKET_HARNESS": "claude-code"}}}},
        indent=2,
    )

    codex_toml = (
        "[mcp_servers.the-ticket]\n"
        'command = "uv"\n'
        f"args = {json.dumps(uv_args)}\n"
        'env = { TICKET_HARNESS = "codex" }\n'
    )

    cursor_mcp = json.dumps(
        {"mcpServers": {"the-ticket": {**mcp_entry, "env": {"TICKET_HARNESS": "cursor"}}}},
        indent=2,
    )
    cursor_rule = (
        "---\n"
        "description: Use the-ticket for planning, tickets, QA, and alignment checks\n"
        "alwaysApply: true\n"
        "---\n\n"
        + BOOTSTRAP_POINTER
    )

    opencode_json = json.dumps(
        {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {
                "the-ticket": {
                    "type": "local",
                    "command": ["uv", *uv_args],
                    "environment": {
                        "TICKET_HARNESS": "opencode",
                    },
                    "enabled": True,
                }
            },
        },
        indent=2,
    )

    cli_repo_arg = f'"{project_repo_path}"' if project_repo_path else "."
    cli_example = (
        f'uv --directory "{root}" run ticket prime --repo {cli_repo_arg} '
        '--model "gemini-4-neon" --effort "high"'
    )

    return [
        {
            "id": "antigravity",
            "name": "Antigravity",
            "summary": "Register the MCP server and drop a tiny global/workspace skill so agents auto-onboard via ticket_prime.",
            "mcp_target": "Antigravity MCP config",
            "mcp_snippet": antigravity_mcp,
            "instruction_target": "~/.gemini/antigravity/skills/the-ticket/SKILL.md",
            "instruction_snippet": antigravity_skill,
            "cli_fallback": cli_example,
        },
        {
            "id": "claude-code",
            "name": "Claude Code",
            "summary": "Add the MCP server via CLI or .mcp.json and add the short pointer to CLAUDE.md.",
            "mcp_target": "Run command or place in .mcp.json",
            "mcp_snippet": f"# CLI command:\n{claude_mcp_cmd}\n\n# Or .mcp.json:\n{claude_mcp_json}",
            "instruction_target": "CLAUDE.md (or ~/.claude/CLAUDE.md)",
            "instruction_snippet": BOOTSTRAP_POINTER,
            "cli_fallback": cli_example,
        },
        {
            "id": "codex",
            "name": "Codex CLI",
            "summary": "Add the stdio MCP server in ~/.codex/config.toml and include the pointer in AGENTS.md.",
            "mcp_target": "~/.codex/config.toml",
            "mcp_snippet": codex_toml,
            "instruction_target": "AGENTS.md",
            "instruction_snippet": BOOTSTRAP_POINTER,
            "cli_fallback": cli_example,
        },
        {
            "id": "cursor",
            "name": "Cursor",
            "summary": "Configure .cursor/mcp.json and add a lightweight always-apply rule in .cursor/rules/.",
            "mcp_target": ".cursor/mcp.json",
            "mcp_snippet": cursor_mcp,
            "instruction_target": ".cursor/rules/the-ticket.mdc",
            "instruction_snippet": cursor_rule,
            "cli_fallback": cli_example,
        },
        {
            "id": "opencode",
            "name": "OpenCode",
            "summary": "Add the local MCP server in opencode.json and add the pointer to AGENTS.md.",
            "mcp_target": "opencode.json",
            "mcp_snippet": opencode_json,
            "instruction_target": "AGENTS.md",
            "instruction_snippet": BOOTSTRAP_POINTER,
            "cli_fallback": cli_example,
        },
    ]
