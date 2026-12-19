# the-ticket

A local-first ticketing hub for people and agents. Track roadmaps, plans, tickets and reviews on a
shared board. Agents can use HTTP, MCP or the CLI.

## Give an agent one link

**[the-ticket documentation hub](http://127.0.0.1:4242/guides/index.md)** is the starting point for
any ticketing task. With the server running, select a project in **Playbooks & Connect** and use
**Copy link**. Send that link and your request to a model that can reach the server and make HTTP
requests. For example, with a project called `reports`:

```text
Read http://127.0.0.1:4242/guides/index.md?project=reports
Find out what is blocking TKT-12 and summarize the next steps. Leave the board unchanged.
```

Use the same link to file a bug, plan a feature, group tickets into milestones, implement eligible
work or review a change. The hub explains how to find the project, choose the right workflow, make
requests and verify the result. It links to detailed walkthroughs and the live API schema.

- Omit `?project=reports` for project discovery. Add `format=text` to any guide's query to
  [read it in a browser](http://127.0.0.1:4242/guides/index.md?format=text).
- On another machine, use a reachable address for the hub. Loopback addresses point to the
  agent's own machine. The guides use the request host and honor forwarded host, protocol and prefix.
- Agents need no local installation of the-ticket for HTTP. Working on code still requires
  repository access, a mapped model and effort or an explicitly assigned tier, and a work lease.

## Run locally

```powershell
uv sync --extra dev

# Optional web UI
cd frontend
npm ci
npm run build
cd ..

# Serve the guides, REST API, live events and any built web UI
uv run ticket serve
```

Open [the board](http://127.0.0.1:4242) to register a project. For a trusted private network,
`uv run ticket serve --host 0.0.0.0 --port 4242` listens on all interfaces. The API has no built-in
authentication. Limit access to trusted clients.

**Roadmap** manages project goals and milestones. Open **Milestones** to compare delivery dates
and progress across the selected project. Filter by **Needs attention** to find overdue targets,
blockers, dependencies, rework and pending approvals. Select a milestone to see the linked plan's
goals, success criteria and progress by work area. Expand a work area to open individual tickets.
Only tickets marked **Done** count toward completion. Copy the page URL to share a milestone
with someone who can access the same hub.

**Plans** manages requests, subplans and approvals. **Playbooks & Connect** also provides
example prompts and optional local MCP setup.
Run `uv run ticket setup all` for the same harness snippets or `uv run ticket --help` for CLI commands.

## Blocked tickets

The board's **Blocked** column holds tickets that cannot progress for a reason outside the
workers' control. Examples include an exhausted image generation budget, a needed human decision
or a missing credential. Each blocked ticket shows a category, the reason and when it should be
checked next. Agents block tickets with `POST /api/projects/<slug>/tickets/<key>/block`, the
`ticket_block` MCP tool or `ticket block`. Workers and dispatchers recheck blockers whose check is
due. `prime` recommends due checks as `check_blocker`, and `GET /api/projects/<slug>/blocked?due=true`
or `ticket blocked --due` lists them. A resolved check returns the ticket to its earlier queue. People
can drag a card to **Blocked** and record checks in the ticket drawer. Set the default check interval
with the project's `blocked_recheck_minutes` (60 by default). The
[documentation hub](backend/the_ticket/core/index.md) describes the full workflow.

## Development

Run `uv run pytest -q` for backend and integration tests. In `frontend`, run `npm test` with Node 24
for the milestone summary tests or `npm run dev` with the backend on port 4242 for development.
Vite proxies the guides and API to the same hub.

Edit the [hub Markdown template](backend/the_ticket/core/index.md) and
[guide renderers](backend/the_ticket/core/guides.py) when changing a workflow.
The [guide tests](tests/test_guides_and_remote_api.py) exercise the served examples and links.
