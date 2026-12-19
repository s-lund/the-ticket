# the-ticket

An **agent-first, local-first ticketing hub** with a **Trello-inspired web UI** for humans, `(model, thinking_effort)` capability tiers, self-teaching workflow playbooks, URL-only handover guides for local or remote models, and **HTTP REST + MCP + CLI** interfaces for Antigravity, Claude Code, Codex CLI, Cursor, and OpenCode.

## Quick Start

```powershell
# Install Python dependencies
uv sync --extra dev

# Build the React web UI (first time)
cd frontend
npm install
npm run build
cd ..

# Start the hub (Web UI + REST API + dynamic guides + live SSE updates)
uv run ticket serve
# Or bind to all interfaces so models on another machine can reach it:
# uv run ticket serve --host 0.0.0.0 --port 4242
```

Then open **http://127.0.0.1:4242** in your browser, register a project repository, and copy a 1–2 line handover prompt (or optional local MCP snippet) from **Playbooks & Connect** (or run `uv run ticket setup all`).

## Project plans and milestones

Open **Roadmap** to edit the project or product plan, order milestones (work packages), and
group new or existing tickets across execution plans. The **Plans** tab still manages individual
requests, their subplans and approvals. Use the milestone filter on the board to focus on a delivery.

The [roadmap API walkthrough](backend/the_ticket/core/roadmap.md) covers setup, assignment, moves,
progress and removal. With the hub running, open [interactive API docs](http://127.0.0.1:4242/docs)
or [the live guide](http://127.0.0.1:4242/guides/roadmap.md?format=text). For a Markdown guide
with your own project URLs, request `GET /guides/roadmap.md?project=your-slug`.

## URL-Only Model Handover Guides (Local & Remote)

The hub serves two role-specific Markdown guides directly over HTTP with zero hardcoded local paths — the hub dynamically interpolates its own base URL (`http://127.0.0.1:4242` locally, or whatever LAN IP / Tailscale / reverse-proxy domain it is reached on from another machine):

- **Seeding / Planning Guide:** `GET <hub-url>/guides/seeding.md` (locally: `http://127.0.0.1:4242/guides/seeding.md`)
  - For a model that has an idea or interdependent plan and needs to register a project (if needed), create & claim a Plan, read live planning & tier-sizing playbooks, submit the full Subplan/Ticket/Precondition DAG atomically with concrete acceptance criteria and `T1`–`T4` tiers (plus optional `require_plan_approval`), verify the board, and stop without writing code.
- **Worker Guide:** `GET <hub-url>/guides/worker.md` (locally: `http://127.0.0.1:4242/guides/worker.md`)
  - For a worker model checking for eligible work: call `prime` / `work` with its `(model, effort)` (or tier), respect strict tier matching, claim/lock an item before editing, follow the returned stage playbook (`Dev`, `QA`, or `Alignment`), check off every acceptance criterion, submit required proof, or exit cleanly if nothing matches its tier.

Both guides document direct HTTP REST calls against `<hub-url>/api/...` as the universal zero-install workflow (so remote models do not need `the-ticket` cloned locally), alongside MCP tool equivalents when MCP is connected. Both endpoints also accept an optional `?project=<slug>` query parameter.

### Example 2-Line Handover Prompts

Open **Playbooks & Connect** in the Web UI for one-click copyable prompts pre-filled with the active project slug, or paste directly:

**Seeding / Planning Model**
```text
Read http://127.0.0.1:4242/guides/seeding.md and follow it to seed our plan into project "<project_slug>" on the-ticket.
Decompose into Subplans/Tickets with T1–T4 tiers, preconditions, and acceptance criteria, verify the board, and stop without writing code.
```

**Worker Model**
```text
Read http://127.0.0.1:4242/guides/worker.md and follow it to check for eligible work in project "<project_slug>" matching your (model, effort) tier.
Claim and complete one matching Dev, QA, or Alignment item with full proof, or exit cleanly if nothing matches your tier.
```
