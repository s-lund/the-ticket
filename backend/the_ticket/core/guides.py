"""One HTTP entry point and project-aware Markdown walkthroughs for the-ticket."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote


def _encoded_project(project_slug: str | None) -> str:
    return quote((project_slug or "").strip(), safe="")


def guide_url(hub_url: str, name: str = "index", project_slug: str | None = None) -> str:
    project = _encoded_project(project_slug)
    query = f"?project={project}" if project else ""
    return f"{hub_url.rstrip('/')}/guides/{name}.md{query}"


def render_index_guide(hub_url: str, project_slug: str | None = None) -> str:
    guide = Path(__file__).with_name("index.md").read_text(encoding="utf-8")
    for name in ("seeding", "worker", "roadmap"):
        guide = guide.replace(f"<{name}-guide>", guide_url(hub_url, name, project_slug))
    project = _encoded_project(project_slug)
    return (
        guide.replace("<project-api>", "<hub-url>/api/projects/<project_slug>")
        .replace("<hub-url>", hub_url.rstrip("/"))
        .replace("<project_slug>", project or "<project_slug>")
        .replace("<project-query>", f"?project_ref={project}" if project else "")
    )


def render_roadmap_guide(hub_url: str, project_slug: str | None = None) -> str:
    guide = Path(__file__).with_name("roadmap.md").read_text(encoding="utf-8")
    slug = _encoded_project(project_slug) or "<project_slug>"
    return (
        guide.replace("<hub-url>", hub_url.rstrip("/"))
        .replace("<project_slug>", slug)
        .replace("<index-guide>", guide_url(hub_url, "index", project_slug))
    )


def _format_tiers_table(tiers: list[dict[str, Any]] | None) -> str:
    if not tiers:
        return (
            "| Tier | Name | Guidance |\n"
            "| --- | --- | --- |\n"
            "| `T1` | Fast | Mechanical, localized 1–2 file edits, docs/copy, simple tests |\n"
            "| `T2` | Standard | Self-contained feature or bug fix within one layer/module |\n"
            "| `T3` | Deep | Cross-module logic, state machines, concurrency, hard bugs |\n"
            "| `T4` | Frontier | Planning, Plan Alignment, architecture, security-critical work |"
        )
    lines = ["| Tier | Name | Guidance |", "| --- | --- | --- |"]
    for t in tiers:
        code = str(t.get("code", "")).strip()
        name = str(t.get("name", "")).strip()
        guidance = str(t.get("sizing_guidance") or t.get("description") or "").strip().replace("\n", " ")
        lines.append(f"| `{code}` | {name} | {guidance} |")
    return "\n".join(lines)


def render_seeding_guide(
    hub_url: str,
    *,
    tiers: list[dict[str, Any]] | None = None,
    project_slug: str | None = None,
) -> str:
    """Render the URL-only Seeding / Planning Model guide with live hub URL interpolation."""
    base = hub_url.rstrip("/")
    slug = _encoded_project(project_slug) or "<project_slug>"
    tiers_table = _format_tiers_table(tiers)

    return f"""# the-ticket — Seeding & Planning Model Guide

[Documentation hub]({guide_url(base, "index", project_slug)})

**Hub Base URL:** `{base}`

> **Role Boundary (Read First):** You are acting strictly as a **Seeding / Planning Architect**.
> Your job is to turn the user's idea or interdependent plan into a clean **Plan -> Subplans -> Atomic Tickets + Preconditions DAG** in `the-ticket`, verify the resulting board state, and **STOP without writing or modifying application code**.

## Transport & Identity Rules

- **Universal zero-install path (local or remote):** Call the Hub HTTP REST API directly at `{base}/api/...` (no local repo clone or CLI install of `the-ticket` is required).
- **Optional MCP path:** If the `the-ticket` MCP server is connected in your harness, equivalent MCP tool names are listed alongside each step.
- Planning requires the project's minimum planning tier (default `T4` Frontier). Declare your real `(model, effort)` pair or an explicit `tier_override` given by the user.
- Replace `seeder-1` in the examples with a unique `session_id` for this run. Reuse it for `prime`, `claim-planning` and `submit` so the hub can verify lease ownership.

---

## Step 1 — Verify Hub Health & Find (or Register) the Project

1. Check connectivity and list existing projects:
   - `GET {base}/api/health`
   - `GET {base}/api/projects`
2. Locate the target project's `slug` (or verify `{slug}` if provided in your prompt).
3. If registration is part of the task and the project is missing, register it.
   - **HTTP:** `POST {base}/api/projects`
   ```json
   {{
     "name": "My App",
     "slug": "my-app",
     "repo_path": "https://github.com/org/my-app",
     "description": "Concise repository description"
   }}
   ```
   - `repo_path` may be a repository URL (`https://...` / `git@...`) or the repository path on the machine that owns the codebase. Save the returned `slug` for all subsequent requests.

---

## Step 2 — Check Existing Board & Confirm Your Planning Tier

Check `GET {base}/api/projects/{slug}/project-plan` for the product goals and ordered milestones.
When planning for a work package, pass its key as `milestone_ref` when creating the plan (new tickets then inherit that milestone automatically unless a draft sets `milestone_ref` explicitly or `null`), or set `milestone_ref` on individual tickets in the submission.
The project plan spans execution Plans. See the [roadmap guide]({guide_url(base, "roadmap", project_slug)}) for creating milestones, linking existing plans (`plan_ref`) and grouping existing work.

1. Inspect the current board so you avoid duplicating plans and can link preconditions to any existing ticket keys (e.g. `TKT-3`):
   - **HTTP:** `GET {base}/api/projects/{slug}/board`
2. Verify your `(model, effort)` resolves to the planning tier (`can_plan_or_align: true`):
   - **HTTP:** `POST {base}/api/projects/{slug}/prime` *(MCP: `ticket_prime`)*
   ```json
   {{
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "seeder-1"
   }}
   ```
   - If `"ok": false` (e.g. `unmapped_model_effort`), the hub records your `(model, effort)` in the **Model Matrix** UI automatically. Stop and ask the user to map it or give you an explicit `tier_override`.
   - If `can_plan_or_align` is false, report `min_planning_tier` and stop before creating or claiming a plan.
   - You can also inspect mapped models at `GET {base}/api/matrix` and tiers at `GET {base}/api/tiers`.

---

## Step 3 — Find or Create the Plan

If the requested plan already exists in `needs_plan`, use its key and go to Step 4.
For a new request, omit gate overrides to inherit the project defaults.

- **HTTP:** `POST {base}/api/projects/{slug}/plans` *(MCP: `ticket_create_plan`)*
```json
{{
  "title": "Concise Plan Title",
  "raw_request": "Full goal, context, constraints, and desired user-visible outcomes.",
  "actor_type": "agent",
  "actor_label": "Seeder"
}}
```
- **Optional milestone link** — Set `"milestone_ref": "MS-1"` to link this plan to an unlinked milestone so new tickets inherit it by default.
- **Optional approval gate** — Set `"require_plan_approval": true` (inside `gate_overrides` or as a top-level boolean) when the user wants to review the ticket graph before work starts. Check the returned `effective_gates`. If approval is required, submission leaves the plan in `awaiting_plan_approval` and tickets in `draft` until a human approves.
- Save the returned plan `key` (e.g. `PLN-1`).

---

## Step 4 — Claim the Plan & Read Live Playbooks

- **HTTP:** `POST {base}/api/projects/{slug}/plans/<plan_key>/claim-planning` *(MCP: `ticket_claim_planning`)*
```json
{{
  "model": "<your-model>",
  "effort": "<your-effort>",
  "session_id": "seeder-1"
}}
```
- **Read the response carefully before slicing:** It returns:
  - `playbook.content_md` — live planning instructions, also available under `playbooks.planning.content_md`
  - `playbooks.sizing_rubric` — live Capability Tier Sizing Rubric
  - `capability_tiers` — live `T1`–`T4` sizing guidance
  - `lease.id` — your active planning lease (renew with `POST {base}/api/leases/<lease_id>/heartbeat` on long sessions, or release with `POST {base}/api/leases/<lease_id>/release` if aborting)
- You can also read playbooks directly anytime via `GET {base}/api/playbooks?project_ref={slug}` or `GET {base}/api/playbooks/planning?project_ref={slug}` and `GET {base}/api/playbooks/sizing_rubric?project_ref={slug}`.

### Live Capability Tiers (`T1`–`T4`)

{tiers_table}

---

## Step 5 — Submit the Full Subplan / Ticket / Precondition DAG Atomically

- **HTTP:** `POST {base}/api/projects/{slug}/plans/<plan_key>/submit` *(MCP: `ticket_submit_plan`)*
```json
{{
  "model": "<your-model>",
  "effort": "<your-effort>",
  "session_id": "seeder-1",
  "spec_md": "Architecture, key contracts, constraints, and verification strategy.",
  "goals": [
    "Concrete outcome that MUST be true when the plan is done"
  ],
  "non_goals": [
    "Explicitly out-of-scope item to prevent scope drift"
  ],
  "acceptance_criteria": [
    "End-to-end verifiable plan outcome"
  ],
  "subplans": [
    {{
      "ref": "sp-core",
      "title": "Core Data & API",
      "scope_md": "Owned modules and responsibilities",
      "interfaces_md": "Exact data shapes, routes, or function contracts shared with other subplans",
      "depends_on_refs": []
    }},
    {{
      "ref": "sp-ui",
      "title": "UI Integration",
      "scope_md": "Views and client wiring",
      "interfaces_md": "Consumes sp-core API contracts",
      "depends_on_refs": ["sp-core"]
    }}
  ],
  "tickets": [
    {{
      "ref": "t-schema",
      "subplan_ref": "sp-core",
      "title": "Add schema and persistence layer",
      "description_md": "Clear technical goal, edge cases, and implementation details.",
      "acceptance_criteria": [
        "Schema migration applies cleanly on existing and new databases",
        "Unit tests cover create, read, update, and invalid input paths"
      ],
      "file_hints": ["src/db.py", "tests/test_db.py"],
      "kind": "feature",
      "tier_code": "T2",
      "precondition_refs": []
    }},
    {{
      "ref": "t-routes",
      "subplan_ref": "sp-core",
      "title": "Expose REST endpoints and validation",
      "description_md": "Wire HTTP endpoints on top of the persistence layer.",
      "acceptance_criteria": [
        "Endpoints return expected status codes and payloads",
        "API tests pass covering happy path and error cases"
      ],
      "file_hints": ["src/api.py", "tests/test_api.py"],
      "kind": "feature",
      "tier_code": "T2",
      "precondition_refs": ["t-schema"]
    }},
    {{
      "ref": "t-ui",
      "subplan_ref": "sp-ui",
      "title": "Connect UI view to endpoints",
      "description_md": "Render data and handle loading/error states.",
      "acceptance_criteria": [
        "UI displays live data and updates cleanly after mutation",
        "Typecheck and production build succeed"
      ],
      "file_hints": ["frontend/src/View.tsx"],
      "kind": "feature",
      "tier_code": "T2",
      "precondition_refs": ["t-routes"]
    }}
  ]
}}
```

### Atomic DAG Requirements Enforced by the Hub
- **Concrete `acceptance_criteria` on every ticket:** Every ticket must have at least 1 verifiable criterion (aim for 2+ for features/bugs). Downstream workers cannot submit Dev or pass QA until every criterion is checked off.
- **Honest `T1`–`T4` sizing:** Strict tier matching applies to all Worker models. Do not mark routine work `T4` or complex cross-module state logic `T1`.
- **Valid acyclic DAG:** `depends_on_refs` (between subplans) and `precondition_refs` (same-plan ticket `ref`s or existing project keys like `"TKT-5"`) are validated for cycles across the entire project graph (`422` if circular).
- **Need to adjust later?** You can add standalone tickets via `POST {base}/api/projects/{slug}/tickets` *(MCP: `ticket_create_ticket`)* or update preconditions via `PUT {base}/api/projects/{slug}/tickets/<ticket_key>/preconditions` *(MCP: `ticket_set_preconditions`)*.

---

## Step 6 — Verify the Board & STOP

1. Fetch the submitted plan and board to confirm everything landed cleanly:
   - `GET {base}/api/projects/{slug}/plans/<plan_key>`
   - `GET {base}/api/projects/{slug}/board`
2. Verify:
   - Plan status is `active` (or `awaiting_plan_approval` if `require_plan_approval` was enabled).
   - Every Subplan, Ticket, `T1`–`T4` tier, `acceptance_criteria` list, and `preconditions` / `is_blocked` flag matches your intended DAG.
3. Report a concise summary to the user:
   - Hub Web UI URL: `{base}`
   - Project `slug`, Plan `key` & status, Subplan count, Ticket count & tier breakdown (`T1`/`T2`/`T3`/`T4`), and which tickets are immediately unblocked (`ready`) vs waiting on preconditions.
4. **STOP HERE — DO NOT WRITE OR EDIT APPLICATION CODE.** Hand off execution using the [worker guide]({guide_url(base, "worker", project_slug)}).
"""


def render_worker_guide(
    hub_url: str,
    *,
    tiers: list[dict[str, Any]] | None = None,
    project_slug: str | None = None,
) -> str:
    """Render the URL-only Worker Model guide with live hub URL interpolation."""
    base = hub_url.rstrip("/")
    slug = _encoded_project(project_slug) or "<project_slug>"
    tiers_table = _format_tiers_table(tiers)

    return f"""# the-ticket — Worker Model Guide (Dev · QA · Alignment)

[Documentation hub]({guide_url(base, "index", project_slug)})

**Hub Base URL:** `{base}`

> **Mission:** Check `the-ticket` for eligible unblocked work strictly matching your `(model, effort)` capability tier, claim and lock ONE item before editing code, follow the stage playbook returned by the hub (`dev`, `qa`, or `alignment`), check off every acceptance criterion, submit required proof — or **exit cleanly** if nothing matches your tier. Along the way, recheck any blocked ticket whose blocker check is due, and block a ticket yourself when something outside your control stops it.

## Core Rules (Non-Negotiable)

1. **Universal zero-install path (local or remote):** Use direct HTTP REST calls against `{base}/api/...` (no local clone or CLI install of `the-ticket` required). If the `the-ticket` MCP server is connected, MCP equivalents are noted inline.
2. **Never guess your model or effort:** Always pass your real `(model, effort)` pair (or an explicit `tier_override` if the user told you one). If `prime` returns `"ok": false`, STOP and report `identity.reason` and `instructions` to the user.
3. Only claim eligible items within the user's request. Dev and QA require an exact tier match. Alignment and planning require the project's minimum planning tier (default `T4`).
4. Replace the sample session names throughout with one unique `session_id` for this run. Use it unchanged on `prime`, `claim`, criterion checks, `submit-*` and `stop-work`. QA must run independently. Never change session IDs to review your own work.
5. **Claim & lock BEFORE editing:** Never touch repository code until the hub accepts your claim and returns an active `lease`.
6. **Exit cleanly if no eligible work exists for your tier:** Do not invent work, bypass locks, or work on another tier's tickets.

---

## Step 1 — Identify the Project

- If your prompt already includes the project slug (`{slug}`), use it directly.
- Otherwise list registered projects:
  - **HTTP:** `GET {base}/api/projects`

---

## Step 2 — Prime & Inspect Eligible Work

Tickets may include `milestone_key` and `milestone_title`. Read `GET {base}/api/projects/{slug}/project-plan`
for product goals and work package progress. Milestones do not change eligibility or the claim rules.
See the [roadmap guide]({guide_url(base, "roadmap", project_slug)}) for details.

Call `prime` with your `(model, effort)` (or `"tier_override": "T2"` if explicitly assigned a tier):

- **HTTP:** `POST {base}/api/projects/{slug}/prime` *(MCP: `ticket_prime`)*
```json
{{
  "model": "<your-model>",
  "effort": "<your-effort>",
  "session_id": "worker-1"
}}
```
*(You can also call `GET {base}/api/projects/{slug}/prime?model=<model>&effort=<effort>&session_id=worker-1` or filter to one stage with `POST {base}/api/projects/{slug}/work` *(MCP: `ticket_list_work`)* passing `"stage": "dev" | "qa" | "alignment" | "planning" | "blocked"`.)*

### Decide What To Do Next
1. If `"ok": false`: STOP and show the user `identity.reason` and `instructions` (unmapped `(model, effort)` pairs are automatically logged in the hub's **Model Matrix** UI for 1-click assignment).
2. Inspect `next_action` and `queues` (priority order: **Due blocker check > Alignment > QA > Dev (Rework before Ready) > Planning**).
3. **If `next_action.action` is `check_blocker`**, follow Path D below first. It takes a minute, needs no lease or tier match, then prime again.
4. **If `next_action` is `null` or its stage is `planning`**, there is no eligible worker task for your tier.
   - Note any items in `other_tiers_waiting`, `queues.qa_self_blocked`, `blocked` (with each `blocker.reason`), or `in_progress`.
   - Report your resolved tier (`identity.tier_code`) and a short status summary to the user, then **EXIT CLEANLY** without editing any files.
   - If explicitly asked to plan, use the [planning guide]({guide_url(base, "seeding", project_slug)}) and reuse the pending plan key.

---

## Step 3 — Claim, Follow Returned Playbook & Submit Proof

### Path A — Dev Ticket (`next_action.action == "claim_ticket"` and `stage == "dev"`)

1. **Claim & lock the ticket** (moves ticket to `in_dev` and blocks parallel workers):
   - **HTTP:** `POST {base}/api/projects/{slug}/tickets/<ticket_key>/claim` *(MCP: `ticket_claim` or `ticket_start_work`)*
   ```json
   {{
     "stage": "dev",
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "worker-1",
     "branch_or_worktree": "<optional-git-branch>"
   }}
   ```
   - Read the returned `playbook.content_md`, `ticket` (`description_md`, `acceptance_criteria`, `file_hints`), and `context` (`plan`, `subplan.interfaces_md`, `recent_handoffs` including any prior QA failure repros, and `comments`). Save `lease.id`.
2. **Renew the lease before `lease.expires_at` on long tasks.** This applies to every stage.
   - **HTTP:** `POST {base}/api/leases/<lease_id>/heartbeat` *(MCP: `ticket_heartbeat`)*
   ```json
   {{ "extend_minutes": 30 }}
   ```
3. **Implement & test:** Stay strictly inside ticket/subplan scope, respect `plan.non_goals`, and run targeted + related tests locally until passing.
4. **Check off EVERY acceptance criterion after verifying it:**
   - **HTTP:** `PATCH {base}/api/projects/{slug}/tickets/<ticket_key>/criteria/<criterion_id_or_1_based_index>` *(MCP: `ticket_check_criterion`)*
   ```json
   {{
     "checked": true,
     "evidence_note": "Verified by unit test test_foo and live run",
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "worker-1"
   }}
   ```
   *(You may also pass `checked_criteria` inside `submit-dev`, e.g. `[{{"criterion": 1, "checked": true, "evidence_note": "..."}}]` or `[1, 2]`. Submission is rejected with `422` if any criterion remains unchecked.)*
5. **Submit Dev proof** (releases lease and moves ticket to `ready_for_qa`):
   - **HTTP:** `POST {base}/api/projects/{slug}/tickets/<ticket_key>/submit-dev` *(MCP: `ticket_submit_dev`)*
   ```json
   {{
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "worker-1",
     "summary": "Concise summary of what changed and why",
     "tests_run": ["pytest -q (20 passed)"],
     "test_status": "passed",
     "files_changed": ["src/module.py", "tests/test_module.py"],
     "notes_for_qa": "Key edge cases or runtime flows QA should probe",
     "checked_criteria": []
   }}
   ```
   - `test_status` MUST be `"passed"` and `tests_run` MUST list the actual test commands executed.

---

### Path B — QA Ticket (`next_action.action == "claim_ticket"` and `stage == "qa"`)

1. **Claim & lock for QA** (must use a fresh `session_id` different from `last_dev_session_id`):
   - **HTTP:** `POST {base}/api/projects/{slug}/tickets/<ticket_key>/claim` *(MCP: `ticket_claim`)*
   ```json
   {{
     "stage": "qa",
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "qa-worker-1"
   }}
   ```
   - Follow the returned `playbook.content_md`. Independently audit every checked acceptance criterion, inspect the real diff, run tests/linters/typechecks, and exercise real runtime behavior & edge cases.
2. **Submit QA verdict:**
   - **HTTP:** `POST {base}/api/projects/{slug}/tickets/<ticket_key>/submit-qa` *(MCP: `ticket_submit_qa`)*
   - **Pass** (requires all acceptance criteria checked + non-empty `checks_run`):
   ```json
   {{
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "qa-worker-1",
     "outcome": "pass",
     "verification_summary": "Verified every acceptance criterion and live runtime behavior.",
     "checks_run": ["pytest -q", "npm run build"],
     "evidence_paths": []
   }}
   ```
   - **Fail** (returns ticket to `rework`; repeated failures auto-escalate tier):
   ```json
   {{
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "qa-worker-1",
     "outcome": "fail",
     "verification_summary": "Edge case fails when input payload is empty.",
     "checks_run": ["pytest tests/test_edge.py"],
     "failure_reason": "Unhandled exception on empty payload",
     "repro_steps": "Send POST with {{}} -> returns 500 instead of 422",
     "uncheck_criteria": [2]
   }}
   ```

---

### Path C — Subplan / Plan Alignment (`next_action.action == "claim_alignment"`, Top Tier Only)

1. **Claim alignment audit** (`<entity_type>` is `subplan` or `plan`, `<entity_key>` is e.g. `SUB-1` or `PLN-1`):
   - **HTTP:** `POST {base}/api/projects/{slug}/alignment/<entity_type>/<entity_key>/claim` *(MCP: `ticket_claim_alignment`)*
   ```json
   {{
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "align-worker-1"
   }}
   ```
   - Read `original_plan`, `child_tickets` (with Dev & QA reports), and `playbook.content_md` (also under `playbooks.alignment.content_md`). Audit integrated reality against the original plan's goals, non-goals, and acceptance criteria.
2. **Submit alignment verdict:**
   - **HTTP:** `POST {base}/api/projects/{slug}/alignment/<entity_type>/<entity_key>/submit` *(MCP: `ticket_submit_alignment`)*
   - **Aligned:**
   ```json
   {{
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "align-worker-1",
     "outcome": "aligned",
     "summary": "Integrated implementation satisfies all plan goals, contracts, and criteria."
   }}
   ```
   - **Drift** (must include `drift_findings` plus `reopen_ticket_keys` and/or `remediation_tickets`):
   ```json
   {{
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "align-worker-1",
     "outcome": "drift",
     "summary": "Concise summary of spec drift.",
     "drift_findings": ["Concrete gap between implementation and original plan"],
     "reopen_ticket_keys": ["TKT-2"],
     "remediation_tickets": [
       {{
         "title": "Fix alignment gap",
         "description_md": "Exact fix required.",
         "acceptance_criteria": ["Concrete verifiable fix"],
         "tier_code": "T2"
       }}
     ]
   }}
   ```

---

### Path D — Blocker Check (`next_action.action == "check_blocker"`, Any Tier)

Blocked tickets wait for something outside the workers' control (`blocker.category`: `human_input`, `budget`, `tooling`, `access`, `external` or `other`). Each has a `blocker.recheck_at`. Once `blocker.recheck_due` is true, any worker or dispatcher should check whether the reason still applies. Dispatchers can list them with `GET {base}/api/projects/{slug}/blocked?due=true` *(MCP: `ticket_list_blocked`)*.

1. Read `GET {base}/api/projects/{slug}/tickets/<ticket_key>`: `ticket.blocker.reason`, `last_check_note` and new `comments` (a human may have answered).
2. Verify the reason. For example, query the remaining image budget or quota, retry the tool or credential, or look for the requested human decision. Do not change code or start the ticket.
3. Record the result:
   - **HTTP:** `POST {base}/api/projects/{slug}/tickets/<ticket_key>/blocker-check` *(MCP: `ticket_check_blocker`)*
   ```json
   {{
     "model": "<your-model>",
     "effort": "<your-effort>",
     "session_id": "worker-1",
     "still_blocked": true,
     "note": "Image budget still exhausted (0 of 50 left). Resets on the 1st.",
     "recheck_after_minutes": 240
   }}
   ```
   - `still_blocked: true` schedules the next check (`recheck_after_minutes` or the project's `blocked_recheck_minutes`). Pick a sensible interval, e.g. until a known reset time.
   - `still_blocked: false` with a note on what changed returns the ticket to `blocker.resume_status` (its earlier queue). Never unblock without verifying.
4. Prime again and continue with the next action.

---

## Step 4 — Handling Conflicts, Early Exit & Blockers

- **Claim returned `409 Conflict`:** Another worker claimed it first or a precondition isn't finished. Re-check `POST {base}/api/projects/{slug}/work` and pick the next eligible item, or exit cleanly.
- **Need to stop early?** Release your lock immediately so another worker can pick it up:
  - Ticket: `POST {base}/api/projects/{slug}/tickets/<ticket_key>/stop-work` *(MCP: `ticket_stop_work`)* with `{{"model": "...", "effort": "...", "session_id": "worker-1", "reason": "paused"}}`
  - Any lease: `POST {base}/api/leases/<lease_id>/release` *(MCP: `ticket_release_lease`)* with `{{"reason": "released", "actor_type": "agent", "actor_label": "Worker"}}`
- **Blocked by something outside your control?** Examples: the image generation budget is exhausted, a product decision or other serious human input is needed, a tool, credential or third party is unavailable. Do not guess or work around it. Block the ticket with a clear reason. This releases your lease and moves it to the **Blocked** column. Comment first if you have more context to share.
  - **HTTP:** `POST {base}/api/projects/{slug}/tickets/<ticket_key>/block` *(MCP: `ticket_block`)*
  ```json
  {{
    "model": "<your-model>",
    "effort": "<your-effort>",
    "session_id": "worker-1",
    "category": "budget",
    "reason": "Ticket needs 6 generated images but the image generation budget is exhausted until the monthly reset.",
    "recheck_after_minutes": 240
  }}
  ```
  - Use `human_input` with the exact question when a person must decide. Ordinary bugs and failing tests are not blockers. Unfinished preconditions already gate the ticket.
  - Calling `block` again on a blocked ticket updates its category and reason.

---

## Live Hub Reference

| Purpose | HTTP Endpoint | MCP Equivalent |
| --- | --- | --- |
| Prime & resolve tier | `POST {base}/api/projects/{slug}/prime` | `ticket_prime` |
| List filtered work | `POST {base}/api/projects/{slug}/work` | `ticket_list_work` |
| Inspect ticket detail | `GET {base}/api/projects/{slug}/tickets/<key>` | *(included on claim)* |
| Claim Dev / QA ticket | `POST {base}/api/projects/{slug}/tickets/<key>/claim` | `ticket_claim` |
| Check criterion | `PATCH {base}/api/projects/{slug}/tickets/<key>/criteria/<ref>` | `ticket_check_criterion` |
| Submit Dev proof | `POST {base}/api/projects/{slug}/tickets/<key>/submit-dev` | `ticket_submit_dev` |
| Submit QA verdict | `POST {base}/api/projects/{slug}/tickets/<key>/submit-qa` | `ticket_submit_qa` |
| Claim Alignment | `POST {base}/api/projects/{slug}/alignment/<type>/<key>/claim` | `ticket_claim_alignment` |
| Submit Alignment | `POST {base}/api/projects/{slug}/alignment/<type>/<key>/submit` | `ticket_submit_alignment` |
| Heartbeat lease | `POST {base}/api/leases/<lease_id>/heartbeat` | `ticket_heartbeat` |
| Release lease / Stop | `POST {base}/api/leases/<lease_id>/release` | `ticket_release_lease` |
| Block ticket | `POST {base}/api/projects/{slug}/tickets/<key>/block` | `ticket_block` |
| List blocked tickets | `GET {base}/api/projects/{slug}/blocked` | `ticket_list_blocked` |
| Record blocker check | `POST {base}/api/projects/{slug}/tickets/<key>/blocker-check` | `ticket_check_blocker` |
| Unblock ticket | `POST {base}/api/projects/{slug}/tickets/<key>/unblock` | `ticket_unblock` |
| Comment | `POST {base}/api/projects/{slug}/comments` | `ticket_add_comment` |

### Live Capability Tiers (`T1`–`T4`)

{tiers_table}

*For a new plan, see the [planning guide]({guide_url(base, "seeding", project_slug)}).*
"""
