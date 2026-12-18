"""Default capability tiers, (model, thinking_effort) lookup seeds, and self-teaching playbooks."""

from __future__ import annotations

import sqlite3
import uuid

from the_ticket.core.db import utc_now_iso

DEFAULT_TIERS: list[dict[str, object]] = [
    {
        "code": "T1",
        "name": "Fast",
        "rank": 1,
        "color": "#10b981",
        "description": "High-speed, low-cost capability for mechanical and isolated tasks.",
        "sizing_guidance": (
            "Assign T1 when the change is mechanical, localized (1-2 files), has zero architectural "
            "ambiguity, and has obvious verification: typos, copy tweaks, docs, boilerplate config, "
            "simple renames, or adding straightforward unit test cases to an existing suite."
        ),
    },
    {
        "code": "T2",
        "name": "Standard",
        "rank": 2,
        "color": "#3b82f6",
        "description": "Balanced capability for well-scoped implementation and standard QA.",
        "sizing_guidance": (
            "Assign T2 when the ticket has a clear contract inside a single module/layer: CRUD "
            "endpoints, self-contained React components, standard bug fixes with clear repros, "
            "schema additions, or routine integration tests."
        ),
    },
    {
        "code": "T3",
        "name": "Deep",
        "rank": 3,
        "color": "#8b5cf6",
        "description": "Strong reasoning for cross-module changes, hard bugs, and thorough QA.",
        "sizing_guidance": (
            "Assign T3 when work spans multiple modules, involves subtle state machines, async or "
            "concurrency safety, tricky debugging, non-trivial refactors, performance work, or "
            "adversarial edge-case QA."
        ),
    },
    {
        "code": "T4",
        "name": "Frontier",
        "rank": 4,
        "color": "#f59e0b",
        "description": "Top reasoning capability. Default required tier for Planning and Plan Alignment.",
        "sizing_guidance": (
            "Assign T4 to Planning, Plan Alignment, system architecture, ambiguous or high-risk "
            "design problems, security-critical logic, and tickets that failed lower-tier QA "
            "due to deep conceptual errors."
        ),
    },
]

# Illustrates effective capability of (model, thinking_effort):
# small effort shifts may stay in the same tier, while larger jumps (e.g. low -> high/xhigh)
# promote the same model into a higher capability tier.
DEFAULT_MODEL_MAPPINGS: list[tuple[str, str, str, str, int, str]] = [
    # (model_pattern, display_name, effort_level, tier_code, priority, notes)
    # Gemini 4 Neon
    ("gemini-4-neon*", "Gemini 4 Neon", "low", "T2", 120, "Fast mode for standard tickets"),
    ("gemini-4-neon*", "Gemini 4 Neon", "medium", "T3", 120, "Deep implementation & QA"),
    ("gemini-4-neon*", "Gemini 4 Neon", "high", "T4", 120, "Frontier planning, alignment & hard dev"),
    ("gemini-4-neon*", "Gemini 4 Neon", "xhigh", "T4", 120, "Maximum reasoning for planning & alignment"),
    ("gemini-4-neon*", "Gemini 4 Neon", "max", "T4", 120, "Maximum reasoning alias"),
    # Gemini 3 / 2.5 Pro
    ("gemini-*-pro*", "Gemini Pro", "low", "T2", 100, "Standard tasks"),
    ("gemini-*-pro*", "Gemini Pro", "medium", "T2", 100, "Standard tasks"),
    ("gemini-*-pro*", "Gemini Pro", "high", "T3", 100, "Deep reasoning jump"),
    ("gemini-*-pro*", "Gemini Pro", "xhigh", "T4", 100, "Frontier reasoning jump"),
    # Gemini Flash
    ("gemini-*-flash*", "Gemini Flash", "low", "T1", 100, "Fast mechanical edits"),
    ("gemini-*-flash*", "Gemini Flash", "medium", "T1", 100, "Fast mechanical edits"),
    ("gemini-*-flash*", "Gemini Flash", "high", "T2", 100, "Standard implementation jump"),
    ("gemini-*-flash*", "Gemini Flash", "xhigh", "T2", 100, "Standard implementation"),
    # Claude Opus 4.6
    ("claude-opus-4-6*", "Claude Opus 4.6", "low", "T3", 120, "Deep dev even at low effort"),
    ("claude-opus-4-6*", "Claude Opus 4.6", "medium", "T3", 120, "Deep dev & QA"),
    ("claude-opus-4-6*", "Claude Opus 4.6", "high", "T4", 120, "Frontier planning & alignment"),
    ("claude-opus-4-6*", "Claude Opus 4.6", "xhigh", "T4", 120, "Frontier planning & alignment"),
    ("claude-opus-4-6*", "Claude Opus 4.6", "max", "T4", 120, "Frontier planning & alignment"),
    # Claude Sonnet 4.6
    ("claude-sonnet-4-6*", "Claude Sonnet 4.6", "low", "T2", 120, "Standard implementation"),
    ("claude-sonnet-4-6*", "Claude Sonnet 4.6", "medium", "T2", 120, "Standard implementation"),
    ("claude-sonnet-4-6*", "Claude Sonnet 4.6", "high", "T3", 120, "Deep dev & thorough QA"),
    ("claude-sonnet-4-6*", "Claude Sonnet 4.6", "xhigh", "T3", 120, "Deep dev & thorough QA"),
    ("claude-sonnet-4-6*", "Claude Sonnet 4.6", "max", "T3", 120, "Deep dev & thorough QA"),
    # Claude Haiku
    ("claude-haiku*", "Claude Haiku", "low", "T1", 100, "Fast chores & edits"),
    ("claude-haiku*", "Claude Haiku", "medium", "T1", 100, "Fast chores & edits"),
    ("claude-haiku*", "Claude Haiku", "high", "T2", 100, "Standard single-module tasks"),
    # GPT-5.3 Codex / GPT-5
    ("gpt-5.3-codex*", "GPT-5.3 Codex", "low", "T2", 120, "Standard coding tasks"),
    ("gpt-5.3-codex*", "GPT-5.3 Codex", "medium", "T2", 120, "Standard coding tasks"),
    ("gpt-5.3-codex*", "GPT-5.3 Codex", "high", "T3", 120, "Deep coding & debugging"),
    ("gpt-5.3-codex*", "GPT-5.3 Codex", "xhigh", "T4", 120, "Frontier planning & alignment jump"),
    ("gpt-5.3-codex*", "GPT-5.3 Codex", "max", "T4", 120, "Frontier planning & alignment"),
    ("gpt-5*", "GPT-5", "low", "T2", 90, "Standard tasks"),
    ("gpt-5*", "GPT-5", "medium", "T3", 90, "Deep tasks"),
    ("gpt-5*", "GPT-5", "high", "T4", 90, "Frontier tasks"),
    ("gpt-5*", "GPT-5", "xhigh", "T4", 90, "Frontier tasks"),
]

DEFAULT_PLAYBOOKS: list[tuple[str, str, str]] = [
    (
        "planning",
        "Planning & Subplan Slicing Playbook",
        """# Planning & Slicing Playbook (Top Tier Only)

You are acting as the **Architect / Planner** for this plan. Downstream Dev and QA agents rely on your decomposition being crisp, parallelizable, and unambiguous.

## Step 1 — Clarify the Plan
1. Inspect the repository first (architecture, conventions, test commands, existing modules).
2. Write a concise `spec_md` capturing the approach, key constraints, and trade-offs.
3. Fill `goals` (what MUST be true), `non_goals` (explicitly out of scope to prevent drift), and top-level `acceptance_criteria` (verifiable end-to-end outcomes).

## Step 2 — Slice into Independent Subplans
- For anything non-trivial, divide the Plan into **2–5 independent Subplans** that minimize file collisions so parallel Dev agents can work safely.
- For small single-concern plans, **1 Subplan** is completely fine.
- Every Subplan MUST define:
  - `scope_md`: exact responsibility and owned modules/directories.
  - `interfaces_md`: data structures, API shapes, or function contracts shared with other Subplans.
  - `depends_on_refs`: only add a dependency when Subplan B genuinely needs Subplan A's merged contract/code first.

## Step 3 — Emit Atomic Dev Tickets
- Break each Subplan into **atomic, unit-testable tickets** (ideally 1 focused PR / 1–4 files each).
- Every ticket MUST include:
  - Clear `description_md` (context + exact technical goal, no hand-waving).
  - Concrete, testable `acceptance_criteria` (at least 2 bullet items for feature/bug tickets). Builders MUST fulfill and check off every single acceptance criterion before a ticket can be finished.
  - `file_hints`: expected files/directories to create or modify.
  - `tier_code`: assign `T1`, `T2`, `T3`, or `T4` using the **Tier Sizing Rubric** below (remember: strict matching applies, so do not over-assign `T4` to routine work or under-assign `T1` to multi-file state logic).
  - `precondition_refs` (or `blocked_by_refs`): list tickets (same-plan `ref`s or existing project keys like `TKT-1`) that MUST finish before development on this ticket can start.
""",
    ),
    (
        "sizing_rubric",
        "Capability Tier Sizing Rubric",
        """# Capability Tier Sizing Rubric

Assign exactly **one** tier (`T1`–`T4`) per ticket based on cognitive complexity and blast radius, NOT line count alone:

- **`T1` (Fast):** Purely mechanical, 1–2 files, zero ambiguity (copy/docs, config tweaks, renaming, adding straightforward test cases).
- **`T2` (Standard):** Self-contained feature or bug fix within one layer/module with a clear contract and standard unit tests.
- **`T3` (Deep):** Cross-module wiring, tricky concurrency/state machines, non-trivial refactors, subtle debugging, or high-edge-case logic.
- **`T4` (Frontier):** Reserved for Planning, Plan Alignment, ambiguous architecture, security-critical primitives, or tickets escalated after repeated T3 QA failures.

**Rule of thumb:** If you're unsure between two adjacent tiers, pick the lower tier only if the acceptance criteria and interface contracts are crystal-clear; otherwise pick the higher tier to avoid costly QA rework loops.
""",
    ),
    (
        "dev",
        "Dev Execution Playbook",
        """# Dev Execution Playbook

You have claimed and locked this **Dev** ticket strictly matching your capability tier — it is marked as **being worked on** so no other model can pick it up in parallel. If you have to stop before finishing, call `ticket_stop_work` / `ticket_release_lease` so another model can take over.

## Checklist
1. **Read full context:** Review the ticket description, every acceptance criterion (`acceptance_criteria`), `file_hints`, parent Subplan `interfaces_md`, Plan `non_goals`, and any **prior QA failure reports** or human comments.
2. **Renew lease on long tasks:** Call `heartbeat` if work runs longer than ~15 minutes.
3. **Stay inside scope:** Respect the Subplan contract and Plan `non_goals`. Do not perform unrelated refactors.
4. **Fulfill & check off every acceptance criterion:** Implement and verify each acceptance criterion one by one. Only after confirming a criterion is fulfilled, check it off via `ticket_check_criterion` (MCP) or `ticket check` (CLI) with an optional brief `evidence_note` (or pass `checked_criteria` when submitting). **All acceptance criteria MUST be check-marked before the ticket can be finished.**
5. **Write & run unit tests:** Add or update targeted unit tests covering every acceptance criterion and edge case. Run the test suite locally and verify it passes cleanly.
6. **If blocked by missing product clarity:** Add a comment explaining the blocker and call `flag_blocked_human` instead of guessing wildly.
7. **Submit with proof:** Call `submit_dev` with:
   - `summary`: concise explanation of what changed and why.
   - `tests_run`: exact commands executed and pass counts.
   - `test_status`: `"passed"` (never submit failing tests).
   - `files_changed`: list of modified/added files.
   - `notes_for_qa`: edge cases, setup hints, or runtime flows QA should probe.
""",
    ),
    (
        "qa",
        "QA Verification Playbook",
        """# QA Verification Playbook

You have claimed a **QA** ticket strictly matching your capability tier. Your job is rigorous independent verification — **do not rubber-stamp Dev's summary**.

## Checklist
1. **Audit every checked acceptance criterion:** Verify every check-marked acceptance criterion and parent Subplan contract against the actual code diff and runtime behavior. Do not trust checkmarks without verification.
2. **Run rigorous checks beyond Dev's unit tests:**
   - Run full relevant test suites (integration, regression, typechecks, linters).
   - Exercise real runtime paths, error/boundary conditions, and user-visible UI/CLI flows where applicable.
   - Probe edge cases Dev may have overlooked (empty inputs, invalid states, concurrency, Windows paths, etc.).
3. **Decide cleanly:**
   - **Pass (`outcome="pass"`):** Requires all acceptance criteria to be checked off. Provide `verification_summary`, exact `checks_run`, and optional `evidence_paths` (e.g., screenshots or logs).
   - **Fail (`outcome="fail"`):** Pass `uncheck_criteria` (criterion IDs or 1-based indices) for any criteria that are not truly fulfilled, plus a surgical `failure_reason` and deterministic `repro_steps` so the next Dev agent must re-fulfill and re-check them.
""",
    ),
    (
        "alignment",
        "Plan Alignment & Drift Audit Playbook",
        """# Plan Alignment & Drift Audit Playbook (Top Tier Only)

All tickets in this Subplan or Plan have passed QA. Your job is to step back and verify that the **integrated reality still matches the original Plan**.

## Audit Checklist
1. **Goals vs. Reality:** Does the combined implementation actually deliver every goal and acceptance criterion in the original Plan — not just isolated unit-tested pieces?
2. **Non-Goals & Constraints:** Were any explicit non-goals violated or architectural constraints quietly bypassed?
3. **Integration Seams:** Do the Subplans/tickets connect cleanly end-to-end (shared types, schemas, routes, error handling, UX flow)?
4. **Live Smoke Check:** Where practical, run an end-to-end verification across the integrated surface.

## Outcome
- **`aligned`:** Summarize how the outcome satisfies the original Plan. The Subplan/Plan advances to `done` (or awaits human sign-off if that gate is enabled).
- **`drift`:** List concrete `drift_findings` and either:
  - Emit targeted `remediation_tickets` (automatically tagged `alignment_fix`, sized with `T1`–`T4`), and/or
  - Specify `reopen_ticket_keys` for tickets whose implementation diverged from spec.
""",
    ),
]


def ensure_seed_data(conn: sqlite3.Connection) -> None:
    """Idempotently seed default capability tiers, model matrix, and global playbooks."""
    now = utc_now_iso()

    tier_count = conn.execute("SELECT COUNT(*) FROM capability_tiers").fetchone()[0]
    if tier_count == 0:
        for tier in DEFAULT_TIERS:
            conn.execute(
                """
                INSERT INTO capability_tiers (id, code, name, rank, color, description, sizing_guidance, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"tier_{str(tier['code']).lower()}",
                    tier["code"],
                    tier["name"],
                    tier["rank"],
                    tier["color"],
                    tier["description"],
                    tier["sizing_guidance"],
                    now,
                ),
            )

    mapping_count = conn.execute("SELECT COUNT(*) FROM model_mappings").fetchone()[0]
    if mapping_count == 0:
        tiers_by_code = {
            row["code"]: row["id"]
            for row in conn.execute("SELECT id, code FROM capability_tiers").fetchall()
        }
        for pattern, display_name, effort, tier_code, priority, notes in DEFAULT_MODEL_MAPPINGS:
            tier_id = tiers_by_code.get(tier_code)
            if not tier_id:
                continue
            conn.execute(
                """
                INSERT INTO model_mappings
                    (id, model_pattern, display_name, effort_level, tier_id, notes, priority, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"map_{uuid.uuid4().hex[:12]}",
                    pattern,
                    display_name,
                    effort,
                    tier_id,
                    notes,
                    priority,
                    now,
                ),
            )

    for stage_key, title, content_md in DEFAULT_PLAYBOOKS:
        existing = conn.execute(
            "SELECT id, version, content_md FROM playbooks WHERE project_id IS NULL AND stage_key = ?",
            (stage_key,),
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO playbooks (id, project_id, stage_key, title, content_md, version, updated_at)
                VALUES (?, NULL, ?, ?, ?, 1, ?)
                """,
                (f"pb_{stage_key}", stage_key, title, content_md.strip(), now),
            )
        elif existing["version"] == 1 and existing["content_md"] != content_md.strip():
            # Refresh untouched default v1 playbooks when built-in workflow instructions evolve
            conn.execute(
                "UPDATE playbooks SET title = ?, content_md = ?, updated_at = ? WHERE id = ?",
                (title, content_md.strip(), now, existing["id"]),
            )
