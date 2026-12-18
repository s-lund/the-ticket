# the-ticket

An **agent-first, local-first ticketing hub** with a **Trello-inspired web UI** for humans, `(model, thinking_effort)` capability tiers, self-teaching workflow playbooks, and dual **MCP + CLI** interfaces for Antigravity, Claude Code, Codex CLI, Cursor, and OpenCode.

## Quick Start

```powershell
# Install Python dependencies
uv sync --extra dev

# Build the React web UI (first time)
cd frontend
npm install
npm run build
cd ..

# Start the local hub (Web UI + REST API + live SSE updates)
uv run ticket serve
```

Then open **http://127.0.0.1:4242** in your browser, register a project repository, and copy your harness setup snippet from **Playbooks & Connect** (or run `uv run ticket setup all`).
