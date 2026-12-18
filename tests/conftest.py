"""Shared pytest fixtures for the-ticket."""

from __future__ import annotations

from pathlib import Path

import pytest

from the_ticket.core.db import Database
from the_ticket.core.service import TicketHubService


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test-ticket.db"


@pytest.fixture()
def service(db_path: Path) -> TicketHubService:
    return TicketHubService(Database(db_path))


@pytest.fixture()
def sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "demo-app"
    repo.mkdir()
    return repo


@pytest.fixture()
def project(service: TicketHubService, sample_repo: Path) -> dict:
    return service.create_project(name="Demo App", repo_path=str(sample_repo), description="Test project")
