"""Tests for (model, thinking_effort) capability tier resolution."""

from __future__ import annotations

import pytest

from the_ticket.core.models import AgentIdentityInput
from the_ticket.core.resolver import normalize_effort, resolve_identity
from the_ticket.core.service import TicketHubService


def test_effort_normalization_handles_variants() -> None:
    assert normalize_effort("Extra High") == "xhigh"
    assert normalize_effort("extra-high") == "xhigh"
    assert normalize_effort("HIGH") == "high"
    assert normalize_effort("med") == "medium"
    assert normalize_effort("maximum") == "max"
    assert normalize_effort("   ") is None


def test_same_model_effort_jump_triggers_class_jump(service: TicketHubService) -> None:
    with service.db.transaction() as conn:
        low = resolve_identity(
            conn,
            AgentIdentityInput(model="gpt-6.3-sol", effort="low"),
            use_env_fallback=False,
        )
        med = resolve_identity(
            conn,
            AgentIdentityInput(model="gpt-6.3-sol", effort="medium"),
            use_env_fallback=False,
        )
        high = resolve_identity(
            conn,
            AgentIdentityInput(model="gpt-6.3-sol", effort="high"),
            use_env_fallback=False,
        )
        xhigh = resolve_identity(
            conn,
            AgentIdentityInput(model="gpt-6.3-sol", effort="extra high"),
            use_env_fallback=False,
        )

    # Small shift low -> medium stays T2; larger jumps promote to T3 and T4
    assert low.resolved and low.tier_code == "T2"
    assert med.resolved and med.tier_code == "T2"
    assert high.resolved and high.tier_code == "T3"
    assert xhigh.resolved and xhigh.tier_code == "T4"


def test_version_agnostic_model_classes_resolve_current_and_future_versions(
    service: TicketHubService,
) -> None:
    cases = [
        # Proprietary model classes — current (late 2026) AND future versions
        ("gemini-4-carbon", "medium", "T4"),
        ("gemini-5-carbon", "medium", "T4"),
        ("gemini-4-neon", "high", "T4"),
        ("gemini-5.1-neon", "low", "T2"),
        ("gemini-4-helium", "low", "T1"),
        ("gemini-4-helium", "medium", "T2"),
        ("google/gemini-4-helium", "high", "T3"),
        ("gemini-4-helium", "xhigh", "T3"),
        ("gemini-5-helium", "max", "T3"),
        ("gemini-3.8-flash", "medium", "T2"),
        ("gemini-4-flash", "xhigh", "T3"),
        ("gemini-3.5-flash-lite", "low", "T1"),
        ("gemini-3.5-flash-lite", "xhigh", "T2"),  # Must not leak into gemini-*-flash* T3
        ("claude-fable-5-2", "medium", "T4"),
        ("claude-fable-6", "low", "T3"),
        ("anthropic/claude-opus-5-5", "high", "T4"),
        ("anthropic.claude-opus-6-0", "medium", "T3"),
        ("claude-sonnet-5-5", "medium", "T2"),
        ("claude-sonnet-6", "high", "T3"),
        ("claude-haiku-5-5", "low", "T1"),
        ("openai/gpt-6.3-astra", "high", "T4"),
        ("gpt-7.0-astra", "low", "T3"),
        ("gpt-6.3-sol", "xhigh", "T4"),
        ("gpt-6.1-terra", "low", "T1"),
        ("gpt-6.1-terra", "medium", "T2"),
        ("gpt-6.1-terra", "xhigh", "T3"),
        ("gpt-6-luna", "low", "T1"),
        ("gpt-7-luna", "high", "T2"),
        # Open-weights model classes — current AND future versions + subclass precedence
        ("deepseek/deepseek-v4-pro-0813", "xhigh", "T4"),
        ("deepseek-v5-pro", "medium", "T3"),
        ("deepseek/deepseek-v4.1-flash-1214", "low", "T1"),
        ("deepseek-v4.1-flash", "high", "T3"),
        ("deepseek-v4.1-flash", "max", "T3"),  # Must not leak into deepseek-v* T4
        ("moonshotai/kimi-k3.1-pro", "xhigh", "T4"),
        ("kimi-k4", "medium", "T3"),
        ("z-ai/glm-5.3", "high", "T3"),
        ("glm-6", "max", "T4"),
        ("glm-5.3-flash", "medium", "T2"),
        ("glm-5.3-flash", "max", "T3"),  # Must not leak into glm-* T4
        ("qwen/qwen3.8-max-0902", "xhigh", "T4"),
        ("qwen4-max", "medium", "T3"),
        ("qwen3.8:27b", "medium", "T2"),
        ("qwen3-coder:30b", "low", "T1"),
        ("qwen4-coder:32b", "high", "T2"),
        ("minimax/minimax-m4", "high", "T3"),
        ("minimax-m3.1-flash", "low", "T1"),
        ("minimax-m3.1-flash", "xhigh", "T2"),  # Must not leak into minimax-m* T3
        ("mistralai/devstral-2512", "high", "T3"),
        ("devstral-3", "medium", "T2"),
        ("devstral-small-2:24b", "low", "T1"),
        ("devstral-small-2:24b", "xhigh", "T2"),  # Must not leak into devstral* T3
        ("meta/muse-spark-1.3", "xhigh", "T4"),
        ("muse-glimmer-30b", "medium", "T2"),
    ]
    with service.db.transaction() as conn:
        for model, effort, expected_tier in cases:
            res = resolve_identity(
                conn,
                AgentIdentityInput(model=model, effort=effort),
                use_env_fallback=False,
            )
            assert res.resolved, f"Expected ({model}, {effort}) to resolve"
            assert res.tier_code == expected_tier, f"Expected ({model}, {effort}) -> {expected_tier}, got {res.tier_code}"


def test_hydrogen_defaults_upgrade_to_helium_without_overwriting_custom_rows(service: TicketHubService) -> None:
    with service.db.transaction() as conn:
        conn.execute(
            """
            UPDATE model_mappings SET model_pattern = 'gemini-*-hydrogen*', display_name = 'Gemini Hydrogen'
            WHERE model_pattern = 'gemini-*-helium*'
            """
        )
        conn.execute("UPDATE model_mappings SET priority = 200 WHERE model_pattern = 'gemini-*-hydrogen*' AND effort_level = 'max'")
    override = service.upsert_model_mapping(
        model_pattern="gemini-*-helium*", display_name="My Helium", effort_level="high", tier_code="T4"
    )

    mappings = TicketHubService(service.db).list_model_mappings()
    helium = {m["effort_level"]: m for m in mappings if m["model_pattern"] == "gemini-*-helium*"}
    assert helium["high"] == override
    assert {effort: m["tier_code"] for effort, m in helium.items()} == {
        "low": "T1", "medium": "T2", "high": "T4", "xhigh": "T3",
    }
    assert helium["low"]["display_name"] == "Gemini Helium"
    hydrogen = [m for m in mappings if m["model_pattern"] == "gemini-*-hydrogen*"]
    assert [(m["effort_level"], m["priority"]) for m in hydrogen] == [("max", 200)]
    assert TicketHubService(service.db).list_model_mappings() == mappings


def test_legacy_untouched_matrix_auto_upgrades_while_customized_matrix_is_preserved(tmp_path) -> None:
    from the_ticket.core.db import Database, utc_now_iso
    from the_ticket.core.seed import _LEGACY_DEFAULT_SIGNATURES

    # 1. Untouched legacy DB auto-upgrades to 2026 defaults
    legacy_db_path = tmp_path / "legacy.db"
    db1 = Database(legacy_db_path)
    svc1 = TicketHubService(db1)
    # Replace rows with exact legacy default signatures
    now = utc_now_iso()
    with db1.transaction() as conn:
        tiers = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM capability_tiers").fetchall()}
        conn.execute("DELETE FROM model_mappings")
        for idx, (pattern, effort, tier_code, notes) in enumerate(_LEGACY_DEFAULT_SIGNATURES):
            conn.execute(
                """
                INSERT INTO model_mappings
                    (id, model_pattern, display_name, effort_level, tier_id, category, notes, priority, updated_at)
                VALUES (?, ?, ?, ?, ?, 'custom', ?, 100, ?)
                """,
                (f"legacy_{idx}", pattern, pattern, effort, tiers[tier_code], notes, now),
            )

    # Re-initializing service triggers ensure_seed_data -> auto-upgrades!
    svc1_reloaded = TicketHubService(Database(legacy_db_path))
    patterns = {m["model_pattern"] for m in svc1_reloaded.list_model_mappings()}
    assert "gpt-5*" not in patterns
    assert "claude-sonnet-4-6*" not in patterns
    assert "gpt-*-astra*" in patterns
    assert "gpt-*-terra*" in patterns
    assert "claude-sonnet*" in patterns
    assert "deepseek-v*" in patterns

    # 2. Customized DB with a legacy row + user custom row is NOT overwritten automatically
    custom_db_path = tmp_path / "custom.db"
    db2 = Database(custom_db_path)
    TicketHubService(db2)
    with db2.transaction() as conn:
        tiers = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM capability_tiers").fetchall()}
        conn.execute("DELETE FROM model_mappings")
        conn.execute(
            """
            INSERT INTO model_mappings
                (id, model_pattern, display_name, effort_level, tier_id, category, notes, priority, updated_at)
            VALUES ('leg1', 'gpt-5*', 'GPT-5', 'high', ?, 'custom', 'Standard tasks', 90, ?)
            """,
            (tiers["T4"], now),
        )
        conn.execute(
            """
            INSERT INTO model_mappings
                (id, model_pattern, display_name, effort_level, tier_id, category, notes, priority, updated_at)
            VALUES ('usr1', 'my-internal-llm*', 'Internal LLM', 'medium', ?, 'custom', 'Custom', 120, ?)
            """,
            (tiers["T3"], now),
        )

    svc2 = TicketHubService(Database(custom_db_path))
    patterns2 = {m["model_pattern"] for m in svc2.list_model_mappings()}
    assert "my-internal-llm*" in patterns2
    assert "gpt-5*" in patterns2

    # Explicit reset with replace_all=False merges defaults while keeping custom rows
    merged = svc2.reset_model_mappings(replace_all=False)
    merged_patterns = {m["model_pattern"] for m in merged}
    assert "my-internal-llm*" in merged_patterns
    assert "gpt-*-astra*" in merged_patterns

    # Explicit reset with replace_all=True restores clean built-in defaults
    replaced = svc2.reset_model_mappings(replace_all=True)
    replaced_patterns = {m["model_pattern"] for m in replaced}
    assert "my-internal-llm*" not in replaced_patterns
    assert "gpt-5*" not in replaced_patterns
    assert "deepseek-v*" in replaced_patterns


def test_missing_effort_never_guesses(service: TicketHubService) -> None:
    with service.db.transaction() as conn:
        res = resolve_identity(
            conn,
            AgentIdentityInput(model="gemini-4-neon", effort=None),
            use_env_fallback=False,
        )
    assert not res.resolved
    assert res.reason == "missing_effort"
    assert "thinking effort" in (res.hint or "").lower()


def test_unmapped_model_records_sighting_and_resolves_after_assignment(service: TicketHubService) -> None:
    with service.db.transaction() as conn:
        res = resolve_identity(
            conn,
            AgentIdentityInput(model="deepseek-r2-local", effort="xhigh", harness="opencode"),
            use_env_fallback=False,
        )
    assert not res.resolved
    assert res.reason == "unmapped_model_effort"

    sightings = service.list_unmapped_sightings()
    assert len(sightings) == 1
    assert sightings[0]["reported_model"] == "deepseek-r2-local"
    assert sightings[0]["reported_effort"] == "xhigh"
    assert sightings[0]["harness"] == "opencode"

    # Resolve sighting via 1-click Matrix assignment
    service.resolve_unmapped_sighting(sightings[0]["id"], tier_code="T3", display_name="DeepSeek R2 Local")
    assert service.list_unmapped_sightings() == []

    with service.db.transaction() as conn:
        res2 = resolve_identity(
            conn,
            AgentIdentityInput(model="deepseek-r2-local", effort="extra-high"),
            use_env_fallback=False,
        )
    assert res2.resolved
    assert res2.tier_code == "T3"


def test_env_tier_override_takes_priority(service: TicketHubService, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TICKET_TIER", "T4")
    with service.db.transaction() as conn:
        res = resolve_identity(conn, AgentIdentityInput(model="unknown-model"))
    assert res.resolved
    assert res.tier_code == "T4"
    assert res.identity_source == "env_tier_override"
