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
    monkeypatch.setenv("AUTHEO_APPS_DOMAIN", "")  # trust DevHub's alias unless a test sets a domain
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
        "autheo_devhub_delete_project", "autheo_devhub_create_database",
        "autheo_devhub_delete_database", "autheo_devhub_rotate_database_credentials",
    }
    assert all(not t.annotations.readOnlyHint for t in tools)


@respx.mock
async def test_preview_sends_nothing(app: FastMCP) -> None:
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "existing"}])
    route = respx.post(f"{BASE}/v1/git/deploy").respond(200, json={"build_id": "b1"})
    out = await call(app, "autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r", "project": "p"})
    assert out["dry_run"] is True and not route.called
    assert out["would_send"]["body"] == {"repo_url": "https://github.com/o/r", "project": "p"}


@respx.mock
async def test_confirmed_deploy_posts_with_credentials(app: FastMCP) -> None:
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "existing"}])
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
    respx.get(f"{BASE}/v1/gitops/projects").respond(403)
    monkeypatch.setenv("AUTHEO_DEVHUB_PROJECTS", "beta, alpha")
    respx.get(f"{BASE}/deployments").respond(401, text="missing or invalid bearer token")
    out = await DevHubClient(AutheoConfig()).list_projects()
    assert [p["id"] for p in out["projects"]] == ["alpha", "beta"]
    assert out["source"] == "AUTHEO_DEVHUB_PROJECTS" and out["complete_inventory"] is False


@respx.mock
async def test_list_projects_without_config_still_errors_clearly() -> None:
    respx.get(f"{BASE}/v1/gitops/projects").respond(403)
    respx.get(f"{BASE}/deployments").respond(401, text="no")
    with pytest.raises(Exception, match="AUTHEO_DEVHUB_PROJECTS"):
        await DevHubClient(AutheoConfig()).list_projects()


@respx.mock
async def test_get_deployment_falls_back_to_resources() -> None:
    respx.get(f"{BASE}/deployments").respond(401, text="no")
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[])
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
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "existing"}])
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
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "existing"}])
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
async def test_redeploy_404_without_build_id_explains(app: FastMCP, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AUTHEO_MCP_STATE", str(tmp_path / "none.json"))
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
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "p"}])
    route = respx.delete(f"{BASE}/v1/projects/p").respond(200, json={"ok": True})
    preview = await call(app, "autheo_devhub_delete_project", {"project": "p"})
    assert preview["dry_run"] is True and not route.called
    with pytest.raises(Exception):
        await call(app, "autheo_devhub_delete_project", {"project": "p", "confirm": True, "confirm_name": "q"})
    assert not route.called
    out = await call(app, "autheo_devhub_delete_project", {"project": "p", "confirm": True, "confirm_name": "p"})
    assert out["dry_run"] is False and route.called


@respx.mock
async def test_get_project_unknown_name_is_not_found_and_listing_is_used() -> None:
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "real"}])
    respx.get(f"{BASE}/v1/projects/real/settings").respond(200, json={"ok": True})
    respx.get(f"{BASE}/v1/projects/ghost/settings").respond(200, json={"ok": True})
    client = DevHubClient(AutheoConfig())
    assert (await client.get_project("real"))["ok"] is True
    with pytest.raises(Exception, match="404"):
        await client.get_project("ghost")
    assert (await client.list_projects())["complete_inventory"] is True


@respx.mock
async def test_check_project_name_and_stable_preview_name(app: FastMCP) -> None:
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "taken"}, {"project": "taken-2"}])
    client = DevHubClient(AutheoConfig())
    free = await client.check_project_name("fresh")
    used = await client.check_project_name("taken")
    bad = await client.check_project_name("Bad Name")
    assert free["available"] is True and used["available"] is False and used["suggestions"]
    assert used["similar_in_account"] == ["taken-2"] and bad["valid"] is False
    a = await call(app, "autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r"})
    b = await call(app, "autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r"})
    assert a["would_send"]["body"]["project"] == b["would_send"]["body"]["project"]
    t = await call(app, "autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r", "project": "taken"})
    assert t["project_exists"] is True and "warning" in t


@respx.mock
async def test_deploy_wait_returns_state_and_url(app: FastMCP) -> None:
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[])
    respx.post(f"{BASE}/v1/git/deploy").respond(200, json={"build_id": "b1", "project": "p"})
    respx.get(f"{BASE}/v1/builds/b1").respond(200, json={"state": "ready", "project": "p", "alias": "p.apps.example.com", "deployment_id": "d1", "lines": [{"line": "Deployment ready."}]})
    respx.get("https://p.apps.example.com").respond(200, text="ok")
    out = await call(app, "autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r", "project": "p", "wait": True, "confirm": True})
    assert out["result"]["state"] == "ready" and out["result"]["url"] == "https://p.apps.example.com"
    assert out["result"]["log_tail"] == ["Deployment ready."]
    assert out["result"]["live_check"] == {"reachable": True, "status": 200}


@respx.mock
async def test_deploy_url_uses_apps_domain_not_reported_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTHEO_APPS_DOMAIN", "couchflare.com")
    app = FastMCP("test")
    server._register_write_tools(app, DevHubClient(AutheoConfig()))
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[])
    respx.post(f"{BASE}/v1/git/deploy").respond(200, json={"build_id": "b1", "project": "p"})
    respx.get(f"{BASE}/v1/builds/b1").respond(200, json={"state": "ready", "project": "p", "alias": "p.apps.autheo.com"})
    respx.get("https://p.couchflare.com").respond(200, text="ok")
    out = await call(app, "autheo_devhub_deploy_git", {"repo_url": "https://github.com/o/r", "project": "p", "wait": True, "confirm": True})
    assert out["result"]["url"] == "https://p.couchflare.com"
    assert out["result"]["alias_reported_by_devhub"] == "p.apps.autheo.com"


@respx.mock
async def test_list_deployments_for_api_keys_comes_from_gitops() -> None:
    respx.get(f"{BASE}/deployments").respond(401, text="no")
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[
        {"project": "a", "production": {"id": "d1", "state": "ready"}, "git": None}, {"project": "b", "production": None}])
    out = await DevHubClient(AutheoConfig()).list_deployments()
    assert out["source"] == "gitops projects"
    assert [d["project"] for d in out["deployments"]] == ["a", "b"]
    assert out["deployments"][0]["deployed"] is True and out["deployments"][1]["deployed"] is False


DB = {"id": "db_1", "name": "main", "kind": "postgres", "project": "p", "status": "ready", "mode": "live",
      "connection": {"host": "127.0.0.1", "port": "5", "user": "u", "password": "SECRET",
                     "DATABASE_URL": "postgres://u:SECRET@h/db"}}


@respx.mock
async def test_database_reads_never_return_secrets() -> None:
    respx.get(f"{BASE}/v1/databases").respond(200, json=[DB])
    respx.get(f"{BASE}/v1/databases/db_1").respond(200, json=DB)
    respx.get(f"{BASE}/v1/databases/db_1/metrics").respond(404)
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[
        {"project": "p", "settings": {"env": [{"key": "MAIN_DATABASE_URL"}, {"key": "OTHER"}]}}])
    c = DevHubClient(AutheoConfig())
    listing = await c.list_databases()
    got = await c.get_database("main")
    health = await c.database_health("db_1")
    assert "SECRET" not in json.dumps([listing, got, health])
    assert got["secret_env_names"] == ["DATABASE_URL", "password"]
    assert health["healthy"] is True and health["metrics"] is None
    assert health["attached_to_project"] is True and health["project_env_names"] == ["MAIN_DATABASE_URL"]


@respx.mock
async def test_database_health_flags_problems() -> None:
    sim = {**DB, "status": "provisioning", "mode": "simulated"}
    respx.get(f"{BASE}/v1/databases").respond(200, json=[sim])
    respx.get(f"{BASE}/v1/databases/db_1").respond(200, json=sim)
    respx.get(f"{BASE}/v1/databases/db_1/metrics").respond(200, json={"connections": 3})
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "p", "settings": {"env": []}}])
    out = await DevHubClient(AutheoConfig()).database_health("main")
    assert out["healthy"] is False and len(out["problems"]) == 3 and out["metrics"] == {"connections": 3}


@respx.mock
async def test_create_database_previews_then_posts(app: FastMCP) -> None:
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[{"project": "p"}])
    route = respx.post(f"{BASE}/v1/databases").respond(200, json={**DB, "status": "ready"})
    prev = await call(app, "autheo_devhub_create_database", {"name": "main", "project": "p", "kind": "redis"})
    assert prev["dry_run"] is True and not route.called
    assert prev["would_send"]["body"] == {"name": "main", "project": "p", "kind": "redis"}
    out = await call(app, "autheo_devhub_create_database", {"name": "main", "project": "p", "confirm": True})
    assert route.called and "SECRET" not in json.dumps(out)
    with pytest.raises(Exception, match="kind must be"):
        await call(app, "autheo_devhub_create_database", {"name": "x", "project": "p", "kind": "mysql"})


@respx.mock
async def test_delete_database_needs_matching_name(app: FastMCP) -> None:
    respx.get(f"{BASE}/v1/databases").respond(200, json=[DB])
    route = respx.delete(f"{BASE}/v1/databases/db_1").respond(200, json={"ok": True})
    with pytest.raises(Exception, match="confirm_name"):
        await call(app, "autheo_devhub_delete_database", {"database": "main", "confirm": True})
    assert not route.called
    out = await call(app, "autheo_devhub_delete_database", {"database": "main", "confirm_name": "main", "confirm": True})
    assert route.called and out["database"]["id"] == "db_1"


@respx.mock
async def test_redeploy_404_uses_remembered_repo(app: FastMCP, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AUTHEO_MCP_STATE", str(tmp_path / "repos.json"))
    from autheo_mcp.services.devhub import remember_repo
    remember_repo("p", "https://github.com/o/r")
    respx.post(f"{BASE}/v1/projects/p/redeploy").respond(404)
    route = respx.post(f"{BASE}/v1/git/deploy").respond(200, json={"build_id": "b2"})
    out = await call(app, "autheo_devhub_redeploy_project", {"project": "p", "confirm": True})
    assert json.loads(route.calls.last.request.content)["redeploy"] is True
    assert out["result"]["build_id"] == "b2"


@respx.mock
async def test_health_warns_when_apps_cannot_reach_the_database() -> None:
    db = {**DB, "db_host": "", "connection": {**DB["connection"], "endpoint": "https://api.other.cloud/v1/sqlite/x/"}}
    respx.get(f"{BASE}/v1/databases").respond(200, json=[db])
    respx.get(f"{BASE}/v1/databases/db_1").respond(200, json=db)
    respx.get(f"{BASE}/v1/databases/db_1/metrics").respond(404)
    respx.get(f"{BASE}/v1/gitops/projects").respond(200, json=[])
    out = await DevHubClient(AutheoConfig()).database_health("main")
    assert out["healthy"] is True and len(out["warnings"]) == 2
    assert "db_host is empty" in out["warnings"][0] and "api.other.cloud" in out["warnings"][1]
