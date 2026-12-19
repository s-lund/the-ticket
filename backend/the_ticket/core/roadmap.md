# Project plans and milestones

Each project or product has one **project plan** (roadmap). It describes the intended outcomes
and lists the **milestones** (work packages) in delivery order. A milestone can group tickets
from several execution plans. A ticket can belong to one milestone or remain unassigned.

The existing **execution plan** (`PLN-*`) still owns the subplans, tickets, approvals and alignment
checks for a specific request. Adding a milestone does not create tickets, change their workflow
or make one milestone block another. Use ticket preconditions for dependencies.

## 1. Read the current roadmap

Use `GET <hub-url>/api/projects` to find the project slug or ID. Send JSON bodies with
`Content-Type: application/json`. The examples use sample keys. Substitute the keys returned by
your hub. Project-local keys are case insensitive. IDs also work.

```http
GET <hub-url>/api/projects/<project_slug>/project-plan
```

New projects have a default title, empty goals and null timestamps until the first PUT.
Read this endpoint before replacing existing goals. The response includes ordered `milestones`,
`milestone_done`, `ticket_done`, `ticket_total` and `unassigned_ticket_keys`. Project ticket totals
include the unassigned backlog. The board endpoint returns the same object under `project_plan`
alongside the full `tickets` and execution `plans`.

## 2. Set the project or product direction

```http
PUT <hub-url>/api/projects/<project_slug>/project-plan
Content-Type: application/json

{"title":"Self-service reporting","overview_md":"Let customers export their own reports.","goals":["Export monthly sales","Support CSV downloads"]}
```

PUT replaces the three editable fields. Supply a nonblank title. Omitted overview and goals reset
to empty. Milestones and tickets are managed separately and survive every PUT.

## 3. Create and order work packages

```http
POST <hub-url>/api/projects/<project_slug>/milestones
Content-Type: application/json

{"title":"First CSV export","description_md":"Download a single month of sales.","target_date":"2027-03-31","sort_order":10}
```

Only `title` is required. A successful POST returns 201 and a milestone including its `key`
(for example `MS-1`), `id`, `status`, `ticket_keys`, `ticket_done` and `ticket_total`.
Omit `sort_order` to append. Lower nonnegative numbers come first, with ties in creation order.
Use `GET <hub-url>/api/projects/<project_slug>/milestones` to list them.

## 4. Assign tickets

To move **one existing ticket**, change just that ticket. Send `null` to unassign it.
Omitting `milestone_ref` in a ticket edit leaves membership alone.

```http
PATCH <hub-url>/api/projects/<project_slug>/tickets/TKT-1
Content-Type: application/json

{"milestone_ref":"MS-1"}
```

To add a **new ticket** to an existing execution plan, put `milestone_ref` inside `draft`.
The same field works on each item in `tickets` during `POST /plans/{plan_ref}/submit`
and in `remediation_tickets` during alignment. The normal planning and claim rules still apply.

```http
POST <hub-url>/api/projects/<project_slug>/tickets
Content-Type: application/json

{"plan_ref":"PLN-1","draft":{"title":"Write CSV header","tier_code":"T2","milestone_ref":"MS-1","acceptance_criteria":["First row contains date and amount"]}}
```

To group **several existing tickets**, supply `ticket_refs` on milestone creation or edit.
This **replaces the full membership** in one transaction. Listed tickets move from their previous
milestone, omitted members become unassigned, and `[]` removes all members. Omit the field to
preserve membership. Check the current list before replacing it.

```http
PATCH <hub-url>/api/projects/<project_slug>/milestones/MS-1
Content-Type: application/json

{"ticket_refs":["TKT-1","TKT-2"],"sort_order":5,"target_date":null}
```

PATCH changes only supplied fields. Use an ISO calendar date or `null` to clear the target.
Ticket responses include `milestone_id`, `milestone_key` and `milestone_title`, all null when unassigned.

## 5. Verify progress

```http
GET <hub-url>/api/projects/<project_slug>/milestones/MS-1
```

| Computed status | When it applies |
| --- | --- |
| `planned` | Empty, or every ticket is draft or ready |
| `in_progress` | Work has started, is blocked, or awaits QA, alignment or approval |
| `done` | At least one ticket and every member is done |

Only `done` tickets count towards completion. Reopening or moving tickets updates progress automatically.
Removing a work package with `DELETE <hub-url>/api/projects/<project_slug>/milestones/MS-1`
returns its tickets to the unassigned backlog with their workflow states and history intact.

Unknown or out-of-project references return 404. Invalid fields and duplicate ticket references
return 422. A failed membership change leaves the previous grouping intact.
Use `<hub-url>/docs` for the interactive request and response schemas.

## CLI and MCP equivalents

The CLI accepts the same JSON bodies saved as UTF-8 files. Replace `demo` with the project slug.

```sh
ticket project plan -p demo --file project-plan.json
ticket milestone create -p demo --file milestone.json
ticket milestone update MS-1 -p demo --file changes.json
ticket milestone list -p demo
ticket milestone show MS-1 -p demo
ticket project plan -p demo --json
```

Use `ticket create --milestone MS-1` with the normal execution plan, title and criteria options
for a new ticket. `ticket milestone delete MS-1 -p demo` removes only the grouping.

MCP tools take `project` (slug or ID) and the additional arguments below.

| Tool | Additional arguments |
| --- | --- |
| `ticket_get_project_plan` | None. Returns all milestones too. |
| `ticket_put_project_plan` | `plan` with the PUT body |
| `ticket_create_milestone` | `draft` with the POST body |
| `ticket_get_milestone` | `milestone_key` |
| `ticket_update_milestone` | `milestone_key`, `changes` with the PATCH body |
| `ticket_delete_milestone` | `milestone_key` |

Pass `milestone_ref` to `ticket_create_ticket` or include it per ticket in `ticket_submit_plan`.
