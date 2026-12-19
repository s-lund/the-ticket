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

# Version-agnostic (provider, model class) capability defaults.
# Because model versions evolve rapidly (e.g. gpt-6.3-astra -> gpt-7-astra, claude-opus-5-5 -> claude-opus-6),
# defaults target durable model classes across both proprietary and open-weights ecosystems.
# Users can still add higher-priority version-pinned overrides anytime if a specific version diverges.
# Tuple format: (model_pattern, display_name, effort_level, tier_code, priority, notes, category)
DEFAULT_MODEL_MAPPINGS: list[tuple[str, str, str, str, int, str, str]] = [
    # ------------------------------------------------------------------
    # Proprietary Model Classes (Version-Agnostic)
    # ------------------------------------------------------------------
    # Google Gemini (Carbon / Neon / Helium / Flash / Flash Lite)
    ("gemini-*-carbon*", "Gemini Carbon", "low", "T3", 120, "Deep reasoning even at low effort", "proprietary"),
    ("gemini-*-carbon*", "Gemini Carbon", "medium", "T4", 120, "Frontier planning, architecture & hard dev (default)", "proprietary"),
    ("gemini-*-carbon*", "Gemini Carbon", "high", "T4", 120, "Maximum frontier reasoning & alignment", "proprietary"),
    ("gemini-*-carbon*", "Gemini Carbon", "xhigh", "T4", 120, "Maximum frontier reasoning alias", "proprietary"),
    ("gemini-*-carbon*", "Gemini Carbon", "max", "T4", 120, "Maximum frontier reasoning alias", "proprietary"),
    ("gemini-*-neon*", "Gemini Neon", "low", "T2", 120, "Fast mode for standard tickets", "proprietary"),
    ("gemini-*-neon*", "Gemini Neon", "medium", "T3", 120, "Deep implementation & QA", "proprietary"),
    ("gemini-*-neon*", "Gemini Neon", "high", "T4", 120, "Frontier planning, alignment & hard dev (default)", "proprietary"),
    ("gemini-*-neon*", "Gemini Neon", "xhigh", "T4", 120, "Maximum reasoning for planning & alignment", "proprietary"),
    ("gemini-*-neon*", "Gemini Neon", "max", "T4", 120, "Maximum reasoning alias", "proprietary"),
    ("gemini-*-helium*", "Gemini Helium", "low", "T1", 120, "Fast mechanical edits & subtasks", "proprietary"),
    ("gemini-*-helium*", "Gemini Helium", "medium", "T2", 120, "Standard single-module dev & QA", "proprietary"),
    ("gemini-*-helium*", "Gemini Helium", "high", "T3", 120, "Deep implementation & debugging jump (default)", "proprietary"),
    ("gemini-*-helium*", "Gemini Helium", "xhigh", "T3", 120, "Deep reasoning & thorough QA", "proprietary"),
    ("gemini-*-helium*", "Gemini Helium", "max", "T3", 120, "Deep reasoning alias", "proprietary"),
    ("gemini-*-flash*", "Gemini Flash", "low", "T1", 110, "Fast mechanical edits & agent loops", "proprietary"),
    ("gemini-*-flash*", "Gemini Flash", "medium", "T2", 110, "Standard implementation", "proprietary"),
    ("gemini-*-flash*", "Gemini Flash", "high", "T2", 110, "Standard dev & QA", "proprietary"),
    ("gemini-*-flash*", "Gemini Flash", "xhigh", "T3", 110, "Deep reasoning jump", "proprietary"),
    ("gemini-*-flash-lite*", "Gemini Flash Lite", "low", "T1", 120, "Ultra-fast mechanical chores & extraction", "proprietary"),
    ("gemini-*-flash-lite*", "Gemini Flash Lite", "medium", "T1", 120, "Fast mechanical chores & docs", "proprietary"),
    ("gemini-*-flash-lite*", "Gemini Flash Lite", "high", "T2", 120, "Standard localized tasks", "proprietary"),
    ("gemini-*-flash-lite*", "Gemini Flash Lite", "xhigh", "T2", 120, "Standard localized tasks", "proprietary"),
    # Anthropic Claude (Fable / Opus / Sonnet / Haiku)
    ("claude-fable*", "Claude Fable", "low", "T3", 120, "Deep reasoning even at low effort", "proprietary"),
    ("claude-fable*", "Claude Fable", "medium", "T4", 120, "Frontier planning & long-horizon architecture", "proprietary"),
    ("claude-fable*", "Claude Fable", "high", "T4", 120, "Frontier planning, alignment & hard dev", "proprietary"),
    ("claude-fable*", "Claude Fable", "xhigh", "T4", 120, "Maximum long-horizon reasoning", "proprietary"),
    ("claude-fable*", "Claude Fable", "max", "T4", 120, "Maximum long-horizon reasoning", "proprietary"),
    ("claude-opus*", "Claude Opus", "low", "T3", 120, "Deep dev even at low effort", "proprietary"),
    ("claude-opus*", "Claude Opus", "medium", "T3", 120, "Deep dev & QA (default)", "proprietary"),
    ("claude-opus*", "Claude Opus", "high", "T4", 120, "Frontier planning & alignment", "proprietary"),
    ("claude-opus*", "Claude Opus", "xhigh", "T4", 120, "Frontier planning & alignment", "proprietary"),
    ("claude-opus*", "Claude Opus", "max", "T4", 120, "Frontier planning & alignment", "proprietary"),
    ("claude-sonnet*", "Claude Sonnet", "low", "T2", 120, "Standard implementation", "proprietary"),
    ("claude-sonnet*", "Claude Sonnet", "medium", "T2", 120, "Standard implementation & QA", "proprietary"),
    ("claude-sonnet*", "Claude Sonnet", "high", "T3", 120, "Deep dev & thorough QA", "proprietary"),
    ("claude-sonnet*", "Claude Sonnet", "xhigh", "T3", 120, "Deep dev & cross-module work", "proprietary"),
    ("claude-sonnet*", "Claude Sonnet", "max", "T4", 120, "Frontier reasoning jump at max effort", "proprietary"),
    ("claude-haiku*", "Claude Haiku", "low", "T1", 120, "Fast chores & mechanical edits", "proprietary"),
    ("claude-haiku*", "Claude Haiku", "medium", "T1", 120, "Fast chores & localized edits (default)", "proprietary"),
    ("claude-haiku*", "Claude Haiku", "high", "T2", 120, "Standard single-module tasks", "proprietary"),
    ("claude-haiku*", "Claude Haiku", "xhigh", "T2", 120, "Standard implementation & QA", "proprietary"),
    # OpenAI GPT (Astra / Sol / Terra / Luna)
    ("gpt-*-astra*", "GPT Astra", "low", "T3", 120, "Deep coding even at low effort", "proprietary"),
    ("gpt-*-astra*", "GPT Astra", "medium", "T3", 120, "Deep dev & QA", "proprietary"),
    ("gpt-*-astra*", "GPT Astra", "high", "T4", 120, "Frontier planning, alignment & architecture", "proprietary"),
    ("gpt-*-astra*", "GPT Astra", "xhigh", "T4", 120, "Frontier planning & hard systems work", "proprietary"),
    ("gpt-*-astra*", "GPT Astra", "max", "T4", 120, "Maximum frontier reasoning", "proprietary"),
    ("gpt-*-sol*", "GPT Sol", "low", "T2", 120, "Fast standard coding tasks", "proprietary"),
    ("gpt-*-sol*", "GPT Sol", "medium", "T2", 120, "Standard implementation & QA", "proprietary"),
    ("gpt-*-sol*", "GPT Sol", "high", "T3", 120, "Deep coding & debugging jump", "proprietary"),
    ("gpt-*-sol*", "GPT Sol", "xhigh", "T4", 120, "Frontier planning & alignment jump", "proprietary"),
    ("gpt-*-sol*", "GPT Sol", "max", "T4", 120, "Frontier reasoning", "proprietary"),
    ("gpt-*-terra*", "GPT Terra", "low", "T1", 120, "Fast structured edits & routine tasks", "proprietary"),
    ("gpt-*-terra*", "GPT Terra", "medium", "T2", 120, "Balanced general-purpose dev & QA", "proprietary"),
    ("gpt-*-terra*", "GPT Terra", "high", "T2", 120, "Standard multi-step implementation", "proprietary"),
    ("gpt-*-terra*", "GPT Terra", "xhigh", "T3", 120, "Deep debugging & verification jump", "proprietary"),
    ("gpt-*-terra*", "GPT Terra", "max", "T3", 120, "Deep reasoning cap", "proprietary"),
    ("gpt-*-luna*", "GPT Luna", "low", "T1", 120, "Fast mechanical edits & chores", "proprietary"),
    ("gpt-*-luna*", "GPT Luna", "medium", "T1", 120, "Fast mechanical edits & simple tests", "proprietary"),
    ("gpt-*-luna*", "GPT Luna", "high", "T2", 120, "Standard single-module tasks", "proprietary"),
    ("gpt-*-luna*", "GPT Luna", "xhigh", "T2", 120, "Standard dev & QA", "proprietary"),
    # ------------------------------------------------------------------
    # Open-Weights Model Classes (Version-Agnostic Family + Class)
    # ------------------------------------------------------------------
    # DeepSeek (Flagship V-series / Flash — MIT)
    ("deepseek-v*", "DeepSeek Flagship", "low", "T2", 105, "Open-weights standard coding & refactors (MIT)", "open_source"),
    ("deepseek-v*", "DeepSeek Flagship", "medium", "T3", 105, "Deep algorithmic dev & QA (MIT)", "open_source"),
    ("deepseek-v*", "DeepSeek Flagship", "high", "T3", 105, "Deep cross-module debugging (MIT)", "open_source"),
    ("deepseek-v*", "DeepSeek Flagship", "xhigh", "T4", 105, "Frontier reasoning & alignment jump (MIT)", "open_source"),
    ("deepseek-v*", "DeepSeek Flagship", "max", "T4", 105, "Frontier reasoning (MIT)", "open_source"),
    ("deepseek-*-flash*", "DeepSeek Flash", "low", "T1", 120, "Fast MoE mechanical edits (MIT)", "open_source"),
    ("deepseek-*-flash*", "DeepSeek Flash", "medium", "T2", 120, "Standard implementation & QA (MIT)", "open_source"),
    ("deepseek-*-flash*", "DeepSeek Flash", "high", "T3", 120, "Deep coding & debugging jump (MIT)", "open_source"),
    ("deepseek-*-flash*", "DeepSeek Flash", "xhigh", "T3", 120, "Deep implementation & QA (MIT)", "open_source"),
    ("deepseek-*-flash*", "DeepSeek Flash", "max", "T3", 120, "Deep reasoning cap (MIT)", "open_source"),
    # Moonshot Kimi (K-series Flagship)
    ("kimi-k*", "Kimi Flagship", "low", "T2", 110, "Open-weights standard repo tasks", "open_source"),
    ("kimi-k*", "Kimi Flagship", "medium", "T3", 110, "Deep multi-file implementation", "open_source"),
    ("kimi-k*", "Kimi Flagship", "high", "T3", 110, "Deep agentic debugging & QA", "open_source"),
    ("kimi-k*", "Kimi Flagship", "xhigh", "T4", 110, "Frontier long-horizon planning & alignment", "open_source"),
    ("kimi-k*", "Kimi Flagship", "max", "T4", 110, "Frontier reasoning", "open_source"),
    # Z.ai / Zhipu GLM (Flagship / Flash)
    ("glm-*", "GLM Flagship", "low", "T2", 105, "Long-context open-weights standard coding", "open_source"),
    ("glm-*", "GLM Flagship", "medium", "T2", 105, "Standard multi-file dev & QA", "open_source"),
    ("glm-*", "GLM Flagship", "high", "T3", 105, "Deep debugging & tool-use jump", "open_source"),
    ("glm-*", "GLM Flagship", "xhigh", "T3", 105, "Deep cross-module work", "open_source"),
    ("glm-*", "GLM Flagship", "max", "T4", 105, "Frontier jump at max effort", "open_source"),
    ("glm-*-flash*", "GLM Flash", "low", "T1", 120, "Fast MIT-licensed mechanical edits", "open_source"),
    ("glm-*-flash*", "GLM Flash", "medium", "T2", 120, "Standard single-module dev (MIT)", "open_source"),
    ("glm-*-flash*", "GLM Flash", "high", "T2", 120, "Standard implementation & QA (MIT)", "open_source"),
    ("glm-*-flash*", "GLM Flash", "xhigh", "T3", 120, "Deep reasoning jump (MIT)", "open_source"),
    ("glm-*-flash*", "GLM Flash", "max", "T3", 120, "Deep reasoning cap (MIT)", "open_source"),
    # Alibaba Qwen (Max / Coder / Standard & Flash — Apache 2.0)
    ("qwen*-max*", "Qwen Max", "low", "T2", 125, "Flagship open-weights standard coding", "open_source"),
    ("qwen*-max*", "Qwen Max", "medium", "T3", 125, "Deep implementation & QA", "open_source"),
    ("qwen*-max*", "Qwen Max", "high", "T3", 125, "Deep cross-module engineering", "open_source"),
    ("qwen*-max*", "Qwen Max", "xhigh", "T4", 125, "Frontier reasoning jump", "open_source"),
    ("qwen*-max*", "Qwen Max", "max", "T4", 125, "Frontier reasoning", "open_source"),
    ("qwen*-coder*", "Qwen Coder", "low", "T1", 120, "Fast local boilerplate & chores (Apache 2.0)", "open_source"),
    ("qwen*-coder*", "Qwen Coder", "medium", "T2", 120, "Standard local coding (Apache 2.0)", "open_source"),
    ("qwen*-coder*", "Qwen Coder", "high", "T2", 120, "Standard dev & unit tests (Apache 2.0)", "open_source"),
    ("qwen*-coder*", "Qwen Coder", "xhigh", "T3", 120, "Deep local debugging jump (Apache 2.0)", "open_source"),
    ("qwen*", "Qwen Standard / Flash", "low", "T1", 100, "Fast single-GPU local edits (Apache 2.0)", "open_source"),
    ("qwen*", "Qwen Standard / Flash", "medium", "T2", 100, "Standard local single-module dev (Apache 2.0)", "open_source"),
    ("qwen*", "Qwen Standard / Flash", "high", "T2", 100, "Standard implementation & QA (Apache 2.0)", "open_source"),
    ("qwen*", "Qwen Standard / Flash", "xhigh", "T3", 100, "Deep local debugging jump (Apache 2.0)", "open_source"),
    # MiniMax (Flagship M-series / Flash)
    ("minimax-m*", "MiniMax Flagship", "low", "T2", 105, "Open-weights standard implementation", "open_source"),
    ("minimax-m*", "MiniMax Flagship", "medium", "T2", 105, "Standard dev & QA", "open_source"),
    ("minimax-m*", "MiniMax Flagship", "high", "T3", 105, "Deep coding & debugging", "open_source"),
    ("minimax-m*", "MiniMax Flagship", "xhigh", "T3", 105, "Deep reasoning", "open_source"),
    ("minimax-*-flash*", "MiniMax Flash", "low", "T1", 120, "Fast mechanical tasks", "open_source"),
    ("minimax-*-flash*", "MiniMax Flash", "medium", "T2", 120, "Standard single-module tasks", "open_source"),
    ("minimax-*-flash*", "MiniMax Flash", "high", "T2", 120, "Standard implementation & QA", "open_source"),
    ("minimax-*-flash*", "MiniMax Flash", "xhigh", "T2", 120, "Standard dev cap", "open_source"),
    # Mistral Devstral (Flagship / Small)
    ("devstral*", "Devstral", "low", "T2", 105, "Open-weights tool-use & standard coding", "open_source"),
    ("devstral*", "Devstral", "medium", "T2", 105, "Standard agentic dev & QA", "open_source"),
    ("devstral*", "Devstral", "high", "T3", 105, "Deep agentic debugging & refactors", "open_source"),
    ("devstral*", "Devstral", "xhigh", "T3", 105, "Deep reasoning", "open_source"),
    ("devstral-small*", "Devstral Small", "low", "T1", 120, "Fast local edits & chores", "open_source"),
    ("devstral-small*", "Devstral Small", "medium", "T1", 120, "Fast localized edits", "open_source"),
    ("devstral-small*", "Devstral Small", "high", "T2", 120, "Standard single-module local coding", "open_source"),
    ("devstral-small*", "Devstral Small", "xhigh", "T2", 120, "Standard local dev cap", "open_source"),
    # Meta Muse Open-Weights (Spark / Glimmer)
    ("muse-spark*", "Muse Spark", "low", "T2", 115, "Open-weights standard agentic coding", "open_source"),
    ("muse-spark*", "Muse Spark", "medium", "T3", 115, "Deep multi-file implementation", "open_source"),
    ("muse-spark*", "Muse Spark", "high", "T3", 115, "Deep agentic debugging & QA", "open_source"),
    ("muse-spark*", "Muse Spark", "xhigh", "T4", 115, "Frontier reasoning & alignment jump", "open_source"),
    ("muse-spark*", "Muse Spark", "max", "T4", 115, "Frontier reasoning", "open_source"),
    ("muse-glimmer*", "Muse Glimmer", "low", "T1", 115, "Fast single-GPU local agent tasks (Apache 2.0)", "open_source"),
    ("muse-glimmer*", "Muse Glimmer", "medium", "T2", 115, "Standard local dev & QA (Apache 2.0)", "open_source"),
    ("muse-glimmer*", "Muse Glimmer", "high", "T2", 115, "Standard implementation (Apache 2.0)", "open_source"),
]

# Previous built-in default rows (early 2026) used solely to detect untouched legacy seed tables
# and upgrade them cleanly without overwriting user-customized matrices.
_LEGACY_DEFAULT_SIGNATURES: set[tuple[str, str, str, str]] = {
    ("gemini-4-neon*", "low", "T2", "Fast mode for standard tickets"),
    ("gemini-4-neon*", "medium", "T3", "Deep implementation & QA"),
    ("gemini-4-neon*", "high", "T4", "Frontier planning, alignment & hard dev"),
    ("gemini-4-neon*", "xhigh", "T4", "Maximum reasoning for planning & alignment"),
    ("gemini-4-neon*", "max", "T4", "Maximum reasoning alias"),
    ("gemini-*-pro*", "low", "T2", "Standard tasks"),
    ("gemini-*-pro*", "medium", "T2", "Standard tasks"),
    ("gemini-*-pro*", "high", "T3", "Deep reasoning jump"),
    ("gemini-*-pro*", "xhigh", "T4", "Frontier reasoning jump"),
    ("gemini-*-flash*", "low", "T1", "Fast mechanical edits"),
    ("gemini-*-flash*", "medium", "T1", "Fast mechanical edits"),
    ("gemini-*-flash*", "high", "T2", "Standard implementation jump"),
    ("gemini-*-flash*", "xhigh", "T2", "Standard implementation"),
    ("claude-opus-4-6*", "low", "T3", "Deep dev even at low effort"),
    ("claude-opus-4-6*", "medium", "T3", "Deep dev & QA"),
    ("claude-opus-4-6*", "high", "T4", "Frontier planning & alignment"),
    ("claude-opus-4-6*", "xhigh", "T4", "Frontier planning & alignment"),
    ("claude-opus-4-6*", "max", "T4", "Frontier planning & alignment"),
    ("claude-sonnet-4-6*", "low", "T2", "Standard implementation"),
    ("claude-sonnet-4-6*", "medium", "T2", "Standard implementation"),
    ("claude-sonnet-4-6*", "high", "T3", "Deep dev & thorough QA"),
    ("claude-sonnet-4-6*", "xhigh", "T3", "Deep dev & thorough QA"),
    ("claude-sonnet-4-6*", "max", "T3", "Deep dev & thorough QA"),
    ("claude-haiku*", "low", "T1", "Fast chores & edits"),
    ("claude-haiku*", "medium", "T1", "Fast chores & edits"),
    ("claude-haiku*", "high", "T2", "Standard single-module tasks"),
    ("gpt-5.3-codex*", "low", "T2", "Standard coding tasks"),
    ("gpt-5.3-codex*", "medium", "T2", "Standard coding tasks"),
    ("gpt-5.3-codex*", "high", "T3", "Deep coding & debugging"),
    ("gpt-5.3-codex*", "xhigh", "T4", "Frontier planning & alignment jump"),
    ("gpt-5.3-codex*", "max", "T4", "Frontier planning & alignment"),
    ("gpt-5*", "low", "T2", "Standard tasks"),
    ("gpt-5*", "medium", "T3", "Deep tasks"),
    ("gpt-5*", "high", "T4", "Frontier tasks"),
    ("gpt-5*", "xhigh", "T4", "Frontier tasks"),
}

_LEGACY_DEPRECATED_PATTERNS: set[str] = {
    "gpt-5*",
    "gpt-5.3-codex*",
    "claude-opus-4-6*",
    "claude-sonnet-4-6*",
    "gemini-*-pro*",
    "gemini-*-flash*",
    "claude-haiku*",
}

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
6. **If blocked by something outside your control** (a missing product decision or other serious human input, an exhausted image-generation or API budget, an unavailable tool, credential or third party): do not guess or work around it. Call `ticket_block` (MCP), `ticket block` (CLI) or `POST .../tickets/{key}/block` with a `category` and a `reason` that says what must change. This releases your lease and moves the ticket to **Blocked**, where workers and dispatchers recheck it on schedule.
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
4. **Cannot verify for reasons outside your control** (missing credentials, exhausted budget, an unavailable service or a needed human decision): block the ticket with `ticket_block` and a clear `reason` instead of passing or failing it. It returns to QA once the blocker is resolved.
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


def _insert_default_model_mappings(conn: sqlite3.Connection, now: str) -> int:
    tiers_by_code = {
        row["code"]: row["id"]
        for row in conn.execute("SELECT id, code FROM capability_tiers").fetchall()
    }
    inserted = 0
    for pattern, display_name, effort, tier_code, priority, notes, category in DEFAULT_MODEL_MAPPINGS:
        tier_id = tiers_by_code.get(tier_code)
        if not tier_id:
            continue
        conn.execute(
            """
            INSERT INTO model_mappings
                (id, model_pattern, display_name, effort_level, tier_id, category, notes, priority, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(model_pattern, effort_level) DO UPDATE SET
                display_name = excluded.display_name,
                tier_id = excluded.tier_id,
                category = excluded.category,
                notes = excluded.notes,
                priority = excluded.priority,
                updated_at = excluded.updated_at
            """,
            (
                f"map_{uuid.uuid4().hex[:12]}",
                pattern,
                display_name,
                effort,
                tier_id,
                category,
                notes,
                priority,
                now,
            ),
        )
        inserted += 1
    return inserted


def reset_default_model_mappings(conn: sqlite3.Connection, *, replace_all: bool = True) -> int:
    """Reset or merge built-in default (model, effort) capability mappings."""
    now = utc_now_iso()
    if replace_all:
        conn.execute("DELETE FROM model_mappings")
    return _insert_default_model_mappings(conn, now)


def _is_untouched_legacy_matrix(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        """
        SELECT m.model_pattern, m.effort_level, t.code AS tier_code, m.notes
        FROM model_mappings m
        JOIN capability_tiers t ON t.id = m.tier_id
        """
    ).fetchall()
    if not rows:
        return False
    has_deprecated = False
    for r in rows:
        sig = (r["model_pattern"], r["effort_level"], r["tier_code"], r["notes"])
        if sig not in _LEGACY_DEFAULT_SIGNATURES:
            return False
        if r["model_pattern"] in _LEGACY_DEPRECATED_PATTERNS:
            has_deprecated = True
    return has_deprecated


def _upgrade_gemini_hydrogen(conn: sqlite3.Connection, now: str) -> None:
    """Rename unchanged Hydrogen defaults in place, keeping any existing Helium overrides."""
    rows = conn.execute(
        """
        SELECT m.id, m.effort_level, t.code, m.priority, m.notes, m.category, h.id AS helium_id
        FROM model_mappings m
        JOIN capability_tiers t ON t.id = m.tier_id
        LEFT JOIN model_mappings h ON h.model_pattern = 'gemini-*-helium*' AND h.effort_level = m.effort_level
        WHERE m.model_pattern = 'gemini-*-hydrogen*' AND m.display_name = 'Gemini Hydrogen'
        """
    ).fetchall()
    for mapping_id, effort, tier, priority, notes, category, helium_id in rows:
        replacement = ("gemini-*-helium*", "Gemini Helium", effort, tier, priority, notes, category)
        if replacement not in DEFAULT_MODEL_MAPPINGS:
            continue
        if helium_id is not None:
            conn.execute("DELETE FROM model_mappings WHERE id = ?", (mapping_id,))
        else:
            conn.execute(
                "UPDATE model_mappings SET model_pattern = ?, display_name = ?, updated_at = ? WHERE id = ?",
                (replacement[0], replacement[1], now, mapping_id),
            )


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
        _insert_default_model_mappings(conn, now)
    elif _is_untouched_legacy_matrix(conn):
        # Seamlessly upgrade untouched early-2026 default mappings to the current lineup
        reset_default_model_mappings(conn, replace_all=True)
    else:
        _upgrade_gemini_hydrogen(conn, now)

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
