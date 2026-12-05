"""New DevHub read tools: logs, domains, functions and bounded build waiting."""
from __future__ import annotations

import httpx
import pytest
import respx

from autheo_mcp.services.config import AutheoConfig
from autheo_mcp.services.devhub import DevHubClient

BASE = "https://couchflare.com/cloud"


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTHEO_PROFILE", "dev")
    monkeypatch.setenv("AUTHEO_HIVE_API_KEY", "hive_fixture")


@respx.mock
async def test_logs_domains_functions() -> None:
    respx.get(f"{BASE}/v1/logs").respond(200, json=[{"n": i} for i in range(10)])
    respx.get(f"{BASE}/v1/domains").respond(200, json=[{"domain": "a.example.com"}])
    respx.get(f"{BASE}/v1/functions").respond(200, json=[])
    client = DevHubClient(AutheoConfig())
    logs = await client.list_logs(3)
    assert [e["n"] for e in logs["events"]] == [7, 8, 9] and logs["count"] == 10
    assert (await client.list_domains())["domains"][0]["domain"] == "a.example.com"
    assert (await client.list_functions()) == {"functions": []}
    with pytest.raises(ValueError):
        await client.list_logs(0)


@respx.mock
async def test_wait_for_build_returns_when_final() -> None:
    respx.get(f"{BASE}/v1/builds/b1").mock(side_effect=[
        httpx.Response(200, json={"state": "building"}),
        httpx.Response(200, json={"state": "ready", "project": "p", "alias": "p.example", "deployment_id": "d"})])
    out = await DevHubClient(AutheoConfig()).wait_for_build("b1", 30, 0.01)
    assert out["finished"] is True and out["state"] == "ready" and out["project"] == "p"


@respx.mock
async def test_wait_for_build_is_bounded() -> None:
    respx.get(f"{BASE}/v1/builds/b1").respond(200, json={"state": "building"})
    out = await DevHubClient(AutheoConfig()).wait_for_build("b1", 1, 0.2)
    assert out["finished"] is False and out["state"] == "building"
    with pytest.raises(ValueError):
        await DevHubClient(AutheoConfig()).wait_for_build("b1", 999)
