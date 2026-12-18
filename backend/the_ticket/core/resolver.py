"""Capability tier resolver for (model, thinking_effort) pairs."""

from __future__ import annotations

import fnmatch
import os
import sqlite3
import uuid

from the_ticket.core.db import utc_now_iso
from the_ticket.core.models import AgentIdentityInput, ResolvedIdentity

EFFORT_LEVELS: tuple[str, ...] = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

EFFORT_ALIASES: dict[str, str] = {
    "none": "none",
    "off": "none",
    "0": "none",
    "minimal": "minimal",
    "min": "minimal",
    "low": "low",
    "l": "low",
    "fast": "low",
    "light": "low",
    "medium": "medium",
    "med": "medium",
    "m": "medium",
    "normal": "medium",
    "default": "medium",
    "standard": "medium",
    "balanced": "medium",
    "high": "high",
    "h": "high",
    "extended": "high",
    "deep": "high",
    "xhigh": "xhigh",
    "xh": "xhigh",
    "extra high": "xhigh",
    "extra-high": "xhigh",
    "extra_high": "xhigh",
    "extrahigh": "xhigh",
    "very high": "xhigh",
    "very-high": "xhigh",
    "max": "max",
    "maximum": "max",
    "ultra": "max",
    "highest": "max",
}


def normalize_effort(effort: str | None) -> str | None:
    if effort is None:
        return None
    cleaned = " ".join(effort.strip().lower().split())
    if not cleaned:
        return None
    return EFFORT_ALIASES.get(cleaned, cleaned)


def _normalize_model_token(text: str) -> str:
    return text.strip().lower().replace(" ", "-").replace("_", "-")


_PROVIDER_DOT_PREFIXES: tuple[str, ...] = (
    "anthropic.",
    "google.",
    "openai.",
    "meta.",
    "mistral.",
    "deepseek.",
    "qwen.",
)


def _pattern_matches(model_name: str, pattern: str) -> bool:
    raw_model = model_name.strip().lower()
    raw_pattern = pattern.strip().lower()
    candidates = [raw_model]
    # Support provider-prefixed IDs (OpenRouter, OpenCode, HuggingFace, Vertex), e.g.
    # "deepseek/deepseek-v4.1-flash-1214" or "anthropic/claude-opus-5-5"
    if "/" not in raw_pattern and "/" in raw_model:
        candidates.append(raw_model.rsplit("/", 1)[-1])
    # Support Bedrock-style dot-prefixed IDs, e.g. "anthropic.claude-opus-5-5"
    if "." not in raw_pattern and any(raw_model.startswith(p) for p in _PROVIDER_DOT_PREFIXES):
        candidates.append(raw_model.split(".", 1)[1])

    norm_pattern = _normalize_model_token(raw_pattern)
    for cand in candidates:
        if fnmatch.fnmatchcase(cand, raw_pattern):
            return True
        if fnmatch.fnmatchcase(_normalize_model_token(cand), norm_pattern):
            return True
    return False


def _lookup_tier_by_code(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM capability_tiers WHERE UPPER(code) = UPPER(?) OR LOWER(name) = LOWER(?)",
        (code.strip(), code.strip()),
    ).fetchone()


def record_unmapped_sighting(
    conn: sqlite3.Connection,
    reported_model: str,
    reported_effort: str,
    harness: str | None,
) -> None:
    now = utc_now_iso()
    existing = conn.execute(
        """
        SELECT id, hit_count FROM unmapped_sightings
        WHERE LOWER(reported_model) = LOWER(?) AND LOWER(reported_effort) = LOWER(?)
        """,
        (reported_model, reported_effort),
    ).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE unmapped_sightings
            SET hit_count = ?, last_seen_at = ?, harness = COALESCE(?, harness), resolved = 0
            WHERE id = ?
            """,
            (existing["hit_count"] + 1, now, harness, existing["id"]),
        )
    else:
        conn.execute(
            """
            INSERT INTO unmapped_sightings
                (id, reported_model, reported_effort, harness, hit_count, first_seen_at, last_seen_at, resolved)
            VALUES (?, ?, ?, ?, 1, ?, ?, 0)
            """,
            (f"sight_{uuid.uuid4().hex[:12]}", reported_model, reported_effort, harness, now, now),
        )


def resolve_identity(
    conn: sqlite3.Connection,
    identity: AgentIdentityInput,
    *,
    use_env_fallback: bool = True,
    record_sightings: bool = True,
) -> ResolvedIdentity:
    """Resolve an agent's (model, thinking_effort) or explicit tier override into a capability tier."""
    effective_env = use_env_fallback and identity.allow_env_fallback
    session_id = (
        identity.session_id
        or (os.environ.get("TICKET_SESSION_ID") if effective_env else None)
        or f"sess_{uuid.uuid4().hex[:10]}"
    )
    harness = identity.harness or (os.environ.get("TICKET_HARNESS") if effective_env else None)
    branch = identity.branch_or_worktree

    tier_override = identity.tier_override
    model = identity.model
    effort = identity.effort
    identity_source = "agent_declared"

    if effective_env:
        if not tier_override and os.environ.get("TICKET_TIER"):
            tier_override = os.environ["TICKET_TIER"]
            identity_source = "env_tier_override"
        if not model and os.environ.get("TICKET_MODEL"):
            model = os.environ["TICKET_MODEL"]
            identity_source = "env_model_effort"
        if not effort and os.environ.get("TICKET_EFFORT"):
            effort = os.environ["TICKET_EFFORT"]
            if identity_source == "agent_declared":
                identity_source = "env_model_effort"

    if identity.tier_override:
        identity_source = "explicit_tier_override"

    norm_effort = normalize_effort(effort)

    # Priority 1: Explicit tier override
    if tier_override:
        tier_row = _lookup_tier_by_code(conn, tier_override)
        if tier_row is None:
            valid = [
                f"{r['code']} ({r['name']})"
                for r in conn.execute("SELECT code, name FROM capability_tiers ORDER BY rank ASC").fetchall()
            ]
            return ResolvedIdentity(
                resolved=False,
                reported_model=model,
                reported_effort=effort,
                normalized_effort=norm_effort,
                identity_source=identity_source,
                reason="unknown_tier_override",
                hint=f"Unknown tier '{tier_override}'. Valid tiers: {', '.join(valid)}.",
                session_id=session_id,
                harness=harness,
                branch_or_worktree=branch,
            )
        return ResolvedIdentity(
            resolved=True,
            tier_id=tier_row["id"],
            tier_code=tier_row["code"],
            tier_name=tier_row["name"],
            tier_rank=tier_row["rank"],
            tier_color=tier_row["color"],
            reported_model=model,
            reported_effort=effort,
            normalized_effort=norm_effort,
            identity_source=identity_source,
            session_id=session_id,
            harness=harness,
            branch_or_worktree=branch,
        )

    # Priority 2: Require both model and thinking effort (never guess silently)
    if not model:
        return ResolvedIdentity(
            resolved=False,
            reported_model=model,
            reported_effort=effort,
            normalized_effort=norm_effort,
            identity_source=identity_source,
            reason="missing_model",
            hint=(
                "Provide your model name and thinking effort (e.g. model='gemini-4-neon', effort='high'), "
                "or set TICKET_MODEL / TICKET_EFFORT / TICKET_TIER. If your harness does not expose "
                "your exact model or thinking effort, ask the user once rather than guessing."
            ),
            session_id=session_id,
            harness=harness,
            branch_or_worktree=branch,
        )

    if not norm_effort:
        return ResolvedIdentity(
            resolved=False,
            reported_model=model,
            reported_effort=effort,
            normalized_effort=None,
            identity_source=identity_source,
            reason="missing_effort",
            hint=(
                f"Model '{model}' was provided without a thinking effort level. Capability depends on "
                "the (model, thinking_effort) pair (e.g. low, medium, high, xhigh, max). Pass effort, "
                "set TICKET_EFFORT, or ask the user for the active thinking effort."
            ),
            session_id=session_id,
            harness=harness,
            branch_or_worktree=branch,
        )

    # Match against model_mappings sorted by priority DESC, exact effort before '*', specificity DESC
    rows = conn.execute(
        """
        SELECT m.*, t.code AS tier_code, t.name AS tier_name, t.rank AS tier_rank, t.color AS tier_color
        FROM model_mappings m
        JOIN capability_tiers t ON t.id = m.tier_id
        ORDER BY m.priority DESC, LENGTH(m.model_pattern) DESC, m.model_pattern ASC
        """
    ).fetchall()

    exact_effort_match: sqlite3.Row | None = None
    wildcard_effort_match: sqlite3.Row | None = None

    for row in rows:
        if not _pattern_matches(model, row["model_pattern"]):
            continue
        row_effort = normalize_effort(row["effort_level"])
        if row_effort == norm_effort:
            exact_effort_match = row
            break
        if row["effort_level"] == "*" and wildcard_effort_match is None:
            wildcard_effort_match = row

    matched = exact_effort_match or wildcard_effort_match
    if matched:
        return ResolvedIdentity(
            resolved=True,
            tier_id=matched["tier_id"],
            tier_code=matched["tier_code"],
            tier_name=matched["tier_name"],
            tier_rank=matched["tier_rank"],
            tier_color=matched["tier_color"],
            reported_model=model,
            reported_effort=effort,
            normalized_effort=norm_effort,
            matched_pattern=matched["model_pattern"],
            identity_source=identity_source,
            session_id=session_id,
            harness=harness,
            branch_or_worktree=branch,
        )

    # Priority 3: Unmapped pair -> record sighting so the UI can offer 1-click assignment
    if record_sightings:
        record_unmapped_sighting(conn, model.strip(), norm_effort, harness)

    return ResolvedIdentity(
        resolved=False,
        reported_model=model,
        reported_effort=effort,
        normalized_effort=norm_effort,
        identity_source=identity_source,
        reason="unmapped_model_effort",
        hint=(
            f"The pair (model='{model}', effort='{norm_effort}') is not yet in the capability lookup table. "
            "It has been recorded in the Model Matrix UI for 1-click assignment. Ask the user to assign it "
            "(or pass --tier / TICKET_TIER explicitly for this session)."
        ),
        session_id=session_id,
        harness=harness,
        branch_or_worktree=branch,
    )
