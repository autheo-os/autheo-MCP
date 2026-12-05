"""Opt-in DevHub write tools: preview by default, act only on confirm, validate input."""
from __future__ import annotations

import json
import re

import httpx
import pytest
import respx
from mcp.server.fastmcp import FastMCP

from autheo_mcp import server
from autheo_mcp.services.config import AutheoConfig
from autheo_mcp.services.devhub import DevHubClient

BASE = "https://couchflare.com/cloud"


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("AUTHEO_ENABLE_WRITES", "AUTHEO_DEVHUB_PROJECTS", "AUTHEO_HIVE_JWT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AUTHEO_PROFILE", "dev")
    monkeypatch.setenv("AUTHEO_HIVE_API_KEY", "hive_fixture")
    monkeypatch.setenv("AUTHEO_HIVE_TEAM", "team-x")


@pytest.fixture
def app() -> FastMCP:
    devhub = DevHubClient(AutheoConfig())
    fresh = FastMCP("test")
    server._register_write_tools(fresh, devhub)
    return fresh


async def call(app: FastMCP, name: str, args: dict):
    _, structured = await app.call_tool(name, args)
    return structured


def test_writes_are_off_by_default() -> None:
    assert AutheoConfig().enable_writes is False


def test_default_surface_stays_read_only() -> None:
    assert not any("deploy_git" in t for t in server.mcp._tool_manager._tools)


async def test_write_surface_is_declared_not_read_only(app: FastMCP) -> None:
    tools = await app.list_tools()
    names = {t.name for t in tools}
    assert names == {
        "autheo_devhub_deploy_git", "autheo_devhub_redeploy_project",
        "autheo_devhub_promote_deployment", "autheo_devhub_set_env_var",
        "autheo_devhub_delete_env_var", "autheo_devhub_attach_domain",
        "autheo_devhub_delete_project",
    }
    assert all(not t.annotations.readOnlyHint for t in tools)


@respx.mock
async def test_preview_sends_nothing(app: FastMCP) -> None:
    route = respx.post(f"{BASE}/v1/git/deploy").respond(200, json={"build_id": "b1"})
    out = await call(app, "autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r", "project": "p"})
    assert out["dry_run"] is True and not route.called
    assert out["would_send"]["body"] == {"repo_url": "https://github.com/o/r", "project": "p"}


@respx.mock
async def test_confirmed_deploy_posts_with_credentials(app: FastMCP) -> None:
    route = respx.post(f"{BASE}/v1/git/deploy").respond(200, json={"build_id": "b1"})
    out = await call(app, "autheo_devhub_deploy_git",
                     {"repo_url": "https://github.com/o/r", "project": "p", "target": "preview", "confirm": True})
    assert out["dry_run"] is False and out["result"] == {"build_id": "b1", "project": "p"}
    req = route.calls.last.request
    assert req.headers["authorization"] == "Bearer hive_fixture" and req.headers["x-hive-team"] == "team-x"
    assert json.loads(req.content) == {"repo_url": "https://github.com/o/r", "project": "p", "target": "preview"}


@respx.mock
async def test_redeploy_promote_domain_and_env_routes(app: FastMCP) -> None:
    redeploy = respx.post(f"{BASE}/v1/projects/p/redeploy").respond(200, json={"ok": True})
    promote = respx.post(f"{BASE}/v1/deployments/d1/promote").respond(200, json={"ok": True})
    domain = respx.post(f"{BASE}/v1/projects/p/domains").respond(200, json={"ok": True})
    setenv = respx.post(f"{BASE}/v1/projects/p/env").respond(200, json={"ok": True})
    delenv = respx.delete(f"{BASE}/v1/projects/p/env/KEY").respond(200, json={"ok": True})
    await call(app, "autheo_devhub_redeploy_project", {"project": "p", "target": "production", "confirm": True})
    await call(app, "autheo_devhub_promote_deployment", {"deployment_id": "d1", "confirm": True})
    await call(app, "autheo_devhub_attach_domain", {"project": "p", "domain": "Example.com", "confirm": True})
    await call(app, "autheo_devhub_set_env_var", {"project": "p", "key": "KEY", "value": "v", "sensitive": True, "confirm": True})
    await call(app, "autheo_devhub_delete_env_var", {"project": "p", "key": "KEY", "confirm": True})
    assert all(r.called for r in (redeploy, promote, domain, setenv, delenv))
    assert json.loads(domain.calls.last.request.content) == {"domain": "example.com"}


async def test_env_value_is_hidden_in_preview(app: FastMCP) -> None:
    out = await call(app, "autheo_devhub_set_env_var", {"project": "p", "key": "SECRET", "value": "hunter2"})
    assert "hunter2" not in json.dumps(out) and out["would_send"]["body"]["value"] == "<hidden>"


@pytest.mark.parametrize("name,args", [
    ("autheo_devhub_deploy_git", {"repo_url": "http://github.com/o/r"}),
    ("autheo_devhub_deploy_git", {"repo_url": "https://user:pw@github.com/o/r"}),
    ("autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r", "target": "staging"}),
    ("autheo_devhub_redeploy_project", {"project": "../x"}),
    ("autheo_devhub_set_env_var", {"project": "p", "key": "bad key", "value": "v"}),
    ("autheo_devhub_attach_domain", {"project": "p", "domain": "not a domain"}),
])
async def test_invalid_input_is_rejected(app: FastMCP, name: str, args: dict) -> None:
    with pytest.raises(Exception):
        await app.call_tool(name, args)


@respx.mock
async def test_list_projects_falls_back_to_configured_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTHEO_DEVHUB_PROJECTS", "beta, alpha")
    respx.get(f"{BASE}/deployments").respond(401, text="missing or invalid bearer token")
    out = await DevHubClient(AutheoConfig()).list_projects()
    assert [p["id"] for p in out["projects"]] == ["alpha", "beta"]
    assert out["source"] == "AUTHEO_DEVHUB_PROJECTS" and out["complete_inventory"] is False


@respx.mock
async def test_list_projects_without_config_still_errors_clearly() -> None:
    respx.get(f"{BASE}/deployments").respond(401, text="no")
    with pytest.raises(Exception, match="AUTHEO_DEVHUB_PROJECTS"):
        await DevHubClient(AutheoConfig()).list_projects()


@respx.mock
async def test_get_deployment_falls_back_to_resources() -> None:
    respx.get(f"{BASE}/deployments").respond(401, text="no")
    respx.get(f"{BASE}/v1/deployments/d1/resources").respond(200, json={"cpu": 1})
    out = await DevHubClient(AutheoConfig()).get_deployment("d1")
    assert out["source"] == "resources" and out["resources"] == {"cpu": 1}


@respx.mock
async def test_empty_post_still_sends_a_json_body(app: FastMCP) -> None:
    route = respx.post(f"{BASE}/v1/deployments/d1/promote").respond(200, json={"ok": True})
    await call(app, "autheo_devhub_promote_deployment", {"deployment_id": "d1", "confirm": True})
    req = route.calls.last.request
    assert req.headers["content-type"].startswith("application/json") and json.loads(req.content) == {}


async def test_empty_project_gets_a_random_name(app: FastMCP) -> None:
    out = await call(app, "autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r"})
    name = out["would_send"]["body"]["project"]
    assert re.fullmatch(r"[a-z]+-[a-z]+-[0-9a-f]{4}", name)


@respx.mock
async def test_taken_name_is_retried_with_a_suffix(app: FastMCP) -> None:
    route = respx.post(f"{BASE}/v1/git/deploy").mock(side_effect=[
        httpx.Response(409, text="taken"), httpx.Response(409, text="taken"),
        httpx.Response(200, json={"build_id": "b9"})])
    out = await call(app, "autheo_devhub_deploy_git",
                     {"repo_url": "https://github.com/o/r", "project": "my-app", "confirm": True})
    names = [json.loads(c.request.content)["project"] for c in route.calls]
    assert names[0] == "my-app" and names[1].startswith("my-app-") and names[2].startswith("my-app-")
    assert len(set(names)) == 3 and out["result"]["build_id"] == "b9" and out["result"]["project"] == names[2]


@respx.mock
async def test_name_conflict_gives_up_after_retries_with_a_hint(app: FastMCP) -> None:
    respx.post(f"{BASE}/v1/git/deploy").respond(409, text="taken")
    with pytest.raises(Exception, match="already taken"):
        await app.call_tool("autheo_devhub_deploy_git",
                            {"repo_url": "https://github.com/o/r", "project": "x", "confirm": True})


@respx.mock
async def test_redeploy_404_falls_back_to_deploy_with_redeploy_flag(app: FastMCP) -> None:
    respx.post(f"{BASE}/v1/projects/p/redeploy").respond(404, text="no deployment")
    respx.get(f"{BASE}/v1/builds/b1").respond(200, json={"project": "p", "repo_url": "https://github.com/o/r"})
    deploy = respx.post(f"{BASE}/v1/git/deploy").respond(200, json={"build_id": "b2"})
    out = await call(app, "autheo_devhub_redeploy_project", {"project": "p", "build_id": "b1", "confirm": True})
    assert json.loads(deploy.calls.last.request.content) == {
        "repo_url": "https://github.com/o/r", "project": "p", "redeploy": True}
    assert out["result"]["build_id"] == "b2" and "redeploy=true" in out["result"]["via"]


@respx.mock
async def test_redeploy_404_without_build_id_explains(app: FastMCP) -> None:
    respx.post(f"{BASE}/v1/projects/p/redeploy").respond(404, text="no deployment")
    with pytest.raises(Exception, match="build_id"):
        await app.call_tool("autheo_devhub_redeploy_project", {"project": "p", "confirm": True})


@respx.mock
async def test_redeploy_rejects_a_build_from_another_project(app: FastMCP) -> None:
    respx.post(f"{BASE}/v1/projects/p/redeploy").respond(404, text="no deployment")
    respx.get(f"{BASE}/v1/builds/b1").respond(200, json={"project": "other", "repo_url": "https://github.com/o/r"})
    with pytest.raises(Exception, match="different project"):
        await app.call_tool("autheo_devhub_redeploy_project", {"project": "p", "build_id": "b1", "confirm": True})


@respx.mock
async def test_delete_project_needs_matching_name(app: FastMCP) -> None:
    route = respx.delete(f"{BASE}/v1/projects/p").respond(200, json={"ok": True})
    preview = await call(app, "autheo_devhub_delete_project", {"project": "p"})
    assert preview["dry_run"] is True and not route.called
    with pytest.raises(Exception):
        await call(app, "autheo_devhub_delete_project", {"project": "p", "confirm": True, "confirm_name": "q"})
    assert not route.called
    out = await call(app, "autheo_devhub_delete_project", {"project": "p", "confirm": True, "confirm_name": "p"})
    assert out["dry_run"] is False and route.called
