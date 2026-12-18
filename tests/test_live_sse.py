"""Live SSE stream, Last-Event-ID resume, and stale lease expiry tests."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from the_ticket.api.app import create_app
from the_ticket.core.models import AgentIdentityInput, DevSubmissionInput, TicketDraftInput


def _parse_sse_block(raw_block: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in raw_block.splitlines():
        if not line or line.startswith(":"):
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            parsed[k.strip()] = v.strip()
    return parsed


def test_project_events_and_expire_stale_leases_if_due(tmp_path: Path) -> None:
    db = tmp_path / "sse-leases.db"
    repo = tmp_path / "sse-repo"
    repo.mkdir()
    app = create_app(db_path=db)
    service = app.state.service
    client = TestClient(app)

    proj_res = client.post("/api/projects", json={"name": "SSE Repo", "repo_path": str(repo)})
    assert proj_res.status_code == 201
    slug = proj_res.json()["slug"]

    # Creating & updating a project should emit events so empty-hub watchers update live
    initial_events = service.list_events_since(0, project_ref=slug)
    assert any(ev["event_type"] == "project_created" for ev in initial_events)

    patch_res = client.patch(f"/api/projects/{slug}", json={"name": "SSE Repo Renamed"})
    assert patch_res.status_code == 200
    after_patch = service.list_events_since(initial_events[-1]["seq"], project_ref=slug)
    assert any(ev["event_type"] == "project_updated" for ev in after_patch)

    # Create a plan & ticket, claim it, and verify expire_stale_leases_if_due
    plan_key = client.post(
        f"/api/projects/{slug}/plans",
        json={"title": "Live Sync Plan", "raw_request": "Test live lease expiry"},
    ).json()["key"]

    tkt = client.post(
        f"/api/projects/{slug}/tickets",
        json={
            "plan_ref": plan_key,
            "draft": {
                "title": "SSE Lease Test Ticket",
                "acceptance_criteria": ["Stream reflects lease expiry"],
                "tier_code": "T2",
            },
        },
    ).json()

    claimed = service.claim_ticket(
        ticket_ref=tkt["key"],
        stage="dev",
        project_ref=slug,
        identity=AgentIdentityInput(tier_override="T2", session_id="sse-worker-1", harness="http"),
    )
    assert claimed["ticket"]["status"] == "in_dev"
    lease_id = claimed["lease"]["id"]

    # No expired leases yet -> returns 0 without emitting lease_expired
    assert service.expire_stale_leases_if_due(slug) == 0

    # Backdate the lease expiration to simulate a crashed worker
    past_iso = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    with service.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = ? WHERE id = ?", (past_iso, lease_id))

    before_seq = service.get_latest_event_seq(slug)
    expired_count = service.expire_stale_leases_if_due(slug)
    assert expired_count == 1

    expiry_events = service.list_events_since(before_seq, project_ref=slug)
    assert any(ev["event_type"] == "lease_expired" for ev in expiry_events)
    refreshed_board = client.get(f"/api/projects/{slug}/board").json()
    assert refreshed_board["tickets"][0]["status"] == "ready"
    assert refreshed_board["tickets"][0]["active_lease"] is None


def test_sse_stream_ready_board_update_and_last_event_id_resume(tmp_path: Path) -> None:
    db = tmp_path / "sse-stream.db"
    repo = tmp_path / "stream-repo"
    repo.mkdir()
    app = create_app(db_path=db)
    service = app.state.service

    proj = service.create_project(name="Stream Repo", repo_path=str(repo))
    slug = proj["slug"]
    plan = service.create_plan(project_ref=slug, title="Stream Plan", raw_request="Live board")
    t1 = service.create_ticket(
        project_ref=slug,
        plan_ref=plan["key"],
        draft=TicketDraftInput(
            title="Stream Ticket",
            acceptance_criteria=["Works live"],
            tier_code="T2",
        ),
    )

    async def _collect_sse_blocks(
        path: str,
        *,
        headers: list[tuple[bytes, bytes]] | None = None,
        query_string: bytes = b"",
        on_ready=None,
        expected_blocks: int = 2,
    ) -> tuple[int, list[tuple[str, str]], list[dict[str, str]]]:
        recv_queue: asyncio.Queue[dict[str, object]] = asyncio.Queue()
        resp_status = 0
        resp_headers: list[tuple[str, str]] = []
        blocks: list[dict[str, str]] = []
        buffer = ""
        done_event = asyncio.Event()

        async def receive():
            return await recv_queue.get()

        async def send(message: dict[str, object]):
            nonlocal resp_status, resp_headers, buffer
            mtype = message["type"]
            if mtype == "http.response.start":
                resp_status = int(message["status"])  # type: ignore[arg-type]
                resp_headers = [
                    (k.decode("latin1").lower(), v.decode("latin1"))
                    for k, v in message.get("headers", [])  # type: ignore[attr-defined]
                ]
            elif mtype == "http.response.body":
                chunk = bytes(message.get("body", b"")).decode("utf-8")
                buffer += chunk
                while "\n\n" in buffer:
                    raw, buffer = buffer.split("\n\n", 1)
                    if raw.strip():
                        parsed = _parse_sse_block(raw)
                        if parsed:
                            blocks.append(parsed)
                            if len(blocks) == 1 and on_ready is not None:
                                on_ready()
                            if len(blocks) >= expected_blocks:
                                done_event.set()
                                await recv_queue.put({"type": "http.disconnect"})

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": query_string,
            "headers": headers or [],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }

        task = asyncio.create_task(app(scope, receive, send))
        await asyncio.wait_for(done_event.wait(), timeout=5.0)
        await asyncio.wait_for(task, timeout=3.0)
        return resp_status, resp_headers, blocks

    async def _run() -> None:
        # 1) Open project SSE stream and receive initial ready frame + live mutation
        def _trigger_claim() -> None:
            service.claim_ticket(
                ticket_ref=t1["key"],
                stage="dev",
                project_ref=slug,
                identity=AgentIdentityInput(tier_override="T2", session_id="live-dev-1", harness="http"),
            )

        status1, hdrs1, blocks1 = await _collect_sse_blocks(
            f"/api/projects/{slug}/events/stream",
            on_ready=_trigger_claim,
            expected_blocks=2,
        )
        assert status1 == 200
        assert any(k == "content-type" and "text/event-stream" in v for k, v in hdrs1)
        ready, update = blocks1[0], blocks1[1]
        assert ready["event"] == "ready"
        assert int(ready["id"]) == json.loads(ready["data"])["seq"]
        assert update["event"] == "board_update"
        update_payload = json.loads(update["data"])
        assert update_payload["seq"] == int(update["id"])
        assert any(ev["event_type"] == "dev_claimed" for ev in update_payload["events"])
        resume_seq = update_payload["seq"]

        # 2) Mutate while disconnected, then reconnect with Last-Event-ID to verify zero missed events
        service.submit_dev(
            ticket_ref=t1["key"],
            project_ref=slug,
            identity=AgentIdentityInput(tier_override="T2", session_id="live-dev-1", harness="http"),
            submission=DevSubmissionInput(
                summary="Implemented live feature",
                tests_run=["pytest"],
                checked_criteria=[1],
            ),
        )

        status2, _hdrs2, blocks2 = await _collect_sse_blocks(
            f"/api/projects/{slug}/events/stream",
            headers=[(b"last-event-id", str(resume_seq).encode("ascii"))],
            expected_blocks=2,
        )
        assert status2 == 200
        ready2, catchup = blocks2[0], blocks2[1]
        assert ready2["event"] == "ready"
        assert int(ready2["id"]) == resume_seq
        assert catchup["event"] == "board_update"
        catchup_payload = json.loads(catchup["data"])
        assert any(ev["event_type"] == "dev_submitted" for ev in catchup_payload["events"])

        # 3) Global /api/events/stream also responds cleanly
        status_g, _hdrs_g, blocks_g = await _collect_sse_blocks(
            "/api/events/stream",
            expected_blocks=1,
        )
        assert status_g == 200
        assert blocks_g[0]["event"] == "ready"

    asyncio.run(_run())
