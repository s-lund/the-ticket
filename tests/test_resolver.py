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
            AgentIdentityInput(model="gpt-5.3-codex", effort="low"),
            use_env_fallback=False,
        )
        med = resolve_identity(
            conn,
            AgentIdentityInput(model="gpt-5.3-codex", effort="medium"),
            use_env_fallback=False,
        )
        high = resolve_identity(
            conn,
            AgentIdentityInput(model="gpt-5.3-codex", effort="high"),
            use_env_fallback=False,
        )
        xhigh = resolve_identity(
            conn,
            AgentIdentityInput(model="gpt-5.3-codex", effort="extra high"),
            use_env_fallback=False,
        )

    # Small shift low -> medium stays T2; larger jumps promote to T3 and T4
    assert low.resolved and low.tier_code == "T2"
    assert med.resolved and med.tier_code == "T2"
    assert high.resolved and high.tier_code == "T3"
    assert xhigh.resolved and xhigh.tier_code == "T4"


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
