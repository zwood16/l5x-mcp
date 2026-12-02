"""Tests for lazy root resolution when the configured root is missing."""

import json
import logging
from types import SimpleNamespace

import pytest
from mcp import Client

from l5x_mcp.registry import L5XError, ProjectRegistry
from l5x_mcp.server import create_server

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeSession:
    """Stands in for ``ctx.session``; returns file URIs or raises."""

    def __init__(self, uris=(), error=None):
        self.uris = list(uris)
        self.error = error
        self.calls = 0

    async def list_roots(self):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(roots=[SimpleNamespace(uri=u) for u in self.uris])


def _ctx(session):
    return SimpleNamespace(session=session)


@pytest.fixture
def missing(tmp_path):
    return tmp_path / "gone"


def test_existing_root_unchanged(tmp_path):
    registry = ProjectRegistry(tmp_path)
    assert registry.root == tmp_path.resolve()
    assert registry.output_dir == tmp_path.resolve() / "l5x-mcp-output"


async def test_existing_root_ignores_client_roots(tmp_path):
    session = FakeSession()
    registry = ProjectRegistry(tmp_path)
    assert await registry.ensure_root(_ctx(session)) == tmp_path.resolve()
    assert session.calls == 0


def test_missing_root_constructs_and_warns(missing, caplog):
    with caplog.at_level(logging.WARNING):
        registry = ProjectRegistry(missing)
    assert "does not exist" in caplog.text
    assert registry.configured_root == missing.resolve()
    with pytest.raises(L5XError, match="Root directory does not exist"):
        _ = registry.root
    with pytest.raises(L5XError):
        _ = registry.output_dir


def test_missing_root_server_constructs(missing):
    assert create_server(ProjectRegistry(missing)) is not None


async def test_resolves_from_client_roots(tmp_path, missing):
    other = tmp_path / "project"
    other.mkdir()
    session = FakeSession(["file:///nonexistent-dir-xyz", other.as_uri()])
    registry = ProjectRegistry(missing)
    assert await registry.ensure_root(_ctx(session)) == other.resolve()
    assert registry.root == other.resolve()
    assert registry.output_dir == other.resolve() / "l5x-mcp-output"
    await registry.ensure_root(_ctx(session))
    assert session.calls == 1  # cached


async def test_falls_back_to_cwd(tmp_path, missing, monkeypatch):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    session = FakeSession(error=RuntimeError("roots not supported"))
    registry = ProjectRegistry(missing)
    assert await registry.ensure_root(_ctx(session)) == cwd.resolve()


async def test_non_file_roots_fall_back_to_cwd(tmp_path, missing, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = ProjectRegistry(missing)
    root = await registry.ensure_root(_ctx(FakeSession(["https://example.com/x"])))
    assert root == tmp_path.resolve()


async def test_error_when_nothing_usable(tmp_path, missing, monkeypatch):
    gone = tmp_path / "cwd-gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    registry = ProjectRegistry(missing)
    with pytest.raises(L5XError) as exc:
        await registry.ensure_root(_ctx(FakeSession(error=RuntimeError("nope"))))
    message = str(exc.value)
    assert str(missing.resolve()) in message
    assert "client roots unavailable" in message
    assert "current directory unavailable" in message


async def test_failure_not_cached_then_retry_succeeds(tmp_path, missing, monkeypatch):
    gone = tmp_path / "cwd-gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    project = tmp_path / "project"
    project.mkdir()
    registry = ProjectRegistry(missing)
    with pytest.raises(L5XError):
        await registry.ensure_root(_ctx(FakeSession(error=RuntimeError("nope"))))
    ok = FakeSession([project.as_uri()])
    assert await registry.ensure_root(_ctx(ok)) == project.resolve()


async def test_root_created_later_is_used(missing):
    registry = ProjectRegistry(missing)
    with pytest.raises(L5XError):
        _ = registry.root
    missing.mkdir()
    assert await registry.ensure_root(None) == missing.resolve()


async def test_output_dir_validated_after_resolution(tmp_path, missing):
    other = tmp_path / "project"
    other.mkdir()
    registry = ProjectRegistry(missing, output_dir=tmp_path / "elsewhere")
    with pytest.raises(L5XError, match="inside the server root"):
        await registry.ensure_root(_ctx(FakeSession([other.as_uri()])))
    with pytest.raises(L5XError):
        _ = registry.root


async def test_tool_call_through_client_uses_cwd_fallback(
    fixtures_dir, missing, monkeypatch
):
    """Via a real MCP client (no roots support): sync tools resolve to cwd."""
    monkeypatch.chdir(fixtures_dir)
    server = create_server(ProjectRegistry(missing))
    async with Client(server) as client:
        result = await client.call_tool("list_l5x_files", {})
    assert not result.is_error
    assert "example.L5X" in json.dumps(json.loads(result.content[0].text))


async def test_tool_error_names_missing_root(tmp_path, missing, monkeypatch):
    gone = tmp_path / "cwd-gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    server = create_server(ProjectRegistry(missing))
    async with Client(server) as client:
        result = await client.call_tool("list_l5x_files", {})
    assert result.is_error
    assert str(missing.resolve()) in result.content[0].text
