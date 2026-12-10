"""
Autheo MCP DevHub / Hive Admin API client.
"""

from __future__ import annotations

from typing import Any

from autheo_mcp.services.config import AutheoConfig
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import secrets

from autheo_mcp.services.http import AutheoHttpClient, ServiceError, path_id

_ADJECTIVES = ("amber", "brisk", "calm", "clever", "dapper", "eager", "gentle", "golden", "hazy", "jolly",
               "keen", "lively", "mellow", "nimble", "plucky", "quiet", "rustic", "sunny", "swift", "witty")
_NOUNS = ("badger", "comet", "falcon", "fern", "harbor", "heron", "lantern", "maple", "meadow", "otter",
          "pebble", "quartz", "ripple", "sparrow", "summit", "thicket", "tulip", "willow", "wren", "zephyr")


def random_project_name() -> str:
    """A readable, probably-free project name such as `calm-heron-3fa9` (names are global)."""
    return f"{secrets.choice(_ADJECTIVES)}-{secrets.choice(_NOUNS)}-{secrets.token_hex(2)}"


def stable_project_name(repo_url: str, salt: int = 0) -> str:
    """A readable name derived from the repository URL, so a preview and its confirmation agree."""
    h = hashlib.sha256(f"{repo_url.strip().lower()}#{salt}".encode()).digest()
    return f"{_ADJECTIVES[h[0] % len(_ADJECTIVES)]}-{_NOUNS[h[1] % len(_NOUNS)]}-{h[2:4].hex()}"


_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?$")
_TARGETS = {"production", "preview"}
_ENV_TARGETS = {"production", "preview", "all"}
_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def _repo_memory_path() -> Path:
    override = os.environ.get("AUTHEO_MCP_STATE")
    return Path(override) if override else Path.home() / ".autheo-mcp" / "deployed-repos.json"


def remember_repo(project: str, repo_url: str) -> None:
    """Record which repository a project was deployed from, so a later redeploy needs no build id."""
    try:
        path = _repo_memory_path()
        data = json.loads(path.read_text("utf-8")) if path.exists() else {}
        data[project] = repo_url
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1), "utf-8")
    except (OSError, ValueError):
        pass


def recall_repo(project: str) -> str:
    try:
        return str(json.loads(_repo_memory_path().read_text("utf-8")).get(project, ""))
    except (OSError, ValueError):
        return ""


class DevHubClient:
    """
    Client for the Hive Admin / DevHub internal control-plane API.
    """

    def __init__(
        self,
        config: AutheoConfig | None = None,
        http: AutheoHttpClient | None = None,
    ) -> None:
        self.config = config or AutheoConfig()
        self.http = http or AutheoHttpClient(self.config)

    def _url(self, path: str) -> str:
        base = self.config.devhub_url.rstrip("/")
        return f"{base}{path}"

    async def get_health(self) -> dict[str, Any]:
        try:
            data = await self.http.request("GET", self._url("/healthz"), text=True)
            return {"status": "healthy", "data": data}
        except Exception as exc:
            return {"status": "unhealthy", "error": str(exc)}

    async def list_nodes(self) -> dict[str, Any]:
        result = await self.http.get(self._url("/v1/nodes"))
        if isinstance(result, list):
            return {"nodes": result}
        return result

    async def get_node(self, node_id: str) -> dict[str, Any]:
        nodes = (await self.list_nodes()).get("nodes", [])
        for node in nodes:
            if node.get("id") == node_id or node.get("name") == node_id:
                return node
        raise ValueError(f"Node not found: {node_id}")

    async def list_deployments(
        self,
        tenant: str | None = None,
    ) -> dict[str, Any]:
        headers: dict[str, str] = {}
        if tenant:
            headers["x-hive-team"] = tenant
        try:
            result = await self.http.get(
                self._url("/deployments"),
                headers=headers,
            )
        except ServiceError as exc:
            if exc.status not in (401, 403):
                raise
            try:
                return await self._deployments_from_projects()
            except ServiceError:
                raise exc from None
        if isinstance(result, list):
            return {"deployments": result}
        return result

    async def _deployments_from_projects(self) -> dict[str, Any]:
        """API keys are refused by /deployments; the gitops listing still shows each project's
        production deployment, so build the listing from that."""
        rows = await self.http.get(self._url("/v1/gitops/projects"))
        rows = rows if isinstance(rows, list) else []
        deployments = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("project"):
                continue
            prod = row.get("production") if isinstance(row.get("production"), dict) else None
            git = row.get("git") if isinstance(row.get("git"), dict) else None
            dep: dict[str, Any] = {"project": row["project"], "target": "production",
                                   "deployed": prod is not None}
            if prod:
                dep.update({k: v for k, v in prod.items() if not isinstance(v, (dict, list)) or k == "aliases"})
            if git:
                dep["git"] = git
            deployments.append(dep)
        return {"deployments": deployments, "source": "gitops projects",
                "note": "The deployments route refused these credentials; this is each project's production "
                        "deployment from the gitops listing."}

    async def get_deployment(self, deployment_id: str) -> dict[str, Any]:
        deployment_id = path_id(deployment_id)
        try:
            deployments = await self.list_deployments()
        except ServiceError as exc:
            if exc.status in (401, 403):
                resources = await self.deployment_resources(deployment_id)
                return {"id": deployment_id, "resources": resources, "source": "resources",
                        "note": "Deployment listing was refused for these credentials."}
            raise
        for dep in deployments.get("deployments", []):
            if dep.get("id") == deployment_id:
                return dep
        if deployments.get("source") == "gitops projects":
            resources = await self.deployment_resources(deployment_id)
            return {"id": deployment_id, "resources": resources, "source": "resources",
                    "note": "Deployment listing was refused for these credentials."}
        raise ValueError(f"Deployment not found: {deployment_id}")

    async def get_build(self, build_id: str) -> dict[str, Any]:
        return await self.http.get(self._url(f"/v1/builds/{path_id(build_id)}"))

    async def get_job_logs(
        self,
        job_id: str,
        tail: int = 200,
    ) -> dict[str, Any]:
        if not 1 <= tail <= 2000:
            raise ValueError("tail must be between 1 and 2000")
        build = await self.get_build(job_id)
        logs = build.get("lines", build.get("logs", []))
        if isinstance(logs, str):
            logs = logs.splitlines()
        return {"job_id": job_id, "tail": tail, "logs": logs[-tail:], "source": "build"}

    async def get_job_artifacts(
        self,
        job_id: str,
    ) -> dict[str, Any]:
        build = await self.get_build(job_id)
        return {
            "job_id": job_id,
            "artifacts": build.get("artifacts", []),
        }

    async def project_names(self) -> list[str] | None:
        """Names of this account's projects, from the gitops listing (works with API keys).
        None when the host refuses the listing."""
        try:
            data = await self.http.get(self._url("/v1/gitops/projects"))
        except ServiceError:
            return None
        rows = data if isinstance(data, list) else data.get("projects", [])
        return sorted({(r.get("project") if isinstance(r, dict) else r) for r in rows if r})

    async def project_exists(self, name: str) -> bool | None:
        names = await self.project_names()
        return None if names is None else name in names

    async def get_project(self, project_id: str) -> dict[str, Any]:
        # The settings route answers 200 with defaults for any name, so confirm the project exists.
        if await self.project_exists(project_id) is False:
            raise ServiceError(404, "not_found")
        return await self.http.get(
            self._url(f"/v1/projects/{path_id(project_id)}/settings")
        )

    async def check_project_name(self, name: str) -> dict[str, Any]:
        """Whether a project name can be used. Names are global across DevHub, so a name that is not
        in this account's list may still be taken by someone else (a deploy would then answer 409)."""
        name = name.strip()
        valid = bool(_NAME.match(name))
        names = await self.project_names()
        exists = None if names is None else name in names
        taken = [n for n in (names or []) if n.startswith(name + "-")][:5]
        out: dict[str, Any] = {"name": name, "valid": valid, "exists_in_account": exists,
                               "available": bool(valid and exists is False) if names is not None else None,
                               "similar_in_account": taken}
        if not valid:
            out["hint"] = "use 1-64 lowercase letters, digits or hyphens, starting and ending with a letter or digit"
        if exists or not valid:
            out["suggestions"] = [random_project_name() for _ in range(3)]
        if names is None:
            out["note"] = "The host refused the project listing, so availability is unknown."
        return out

    async def pick_deploy_name(self, repo_url: str, project: str | None) -> tuple[str, bool | None]:
        """The project name a deploy will use and whether it already exists in the account."""
        if project and project.strip():
            return project.strip(), await self.project_exists(project.strip())
        names = await self.project_names()
        for salt in range(8):
            cand = stable_project_name(repo_url, salt)
            if names is None or cand not in names:
                return cand, (None if names is None else False)
        return random_project_name(), False

    async def search_projects(
        self,
        query: str,
    ) -> list[dict[str, Any]]:
        query_lower = query.lower()
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        try:
            deployments = await self.list_deployments()
        except ServiceError as exc:
            if exc.status not in (401, 403):
                raise
            names = await self.project_names() or []
            return [{"project_id": n, "deployment_id": None, "alias": None} for n in names if query_lower in n.lower()]
        for dep in deployments.get("deployments", []):
            project = dep.get("project", "")
            if project and query_lower in project.lower() and project not in seen:
                seen.add(project)
                results.append({
                    "project_id": project,
                    "deployment_id": dep.get("id"),
                    "alias": dep.get("alias"),
                })
        return results

    async def estimate_deployment(
        self,
        runtime: str,
        cpu_milli: int,
        memory_mib: int,
        storage_mib: int,
        replicas: int = 1,
        duration_minutes: int = 60,
    ) -> dict[str, Any]:
        raise NotImplementedError("The pinned DevHub has no /v1/estimate route; use a listing estimate")

    async def list_projects(self) -> dict[str, Any]:
        names = await self.project_names()
        if names is not None:
            return {"projects": [{"id": n, "name": n} for n in names], "source": "gitops projects",
                    "complete_inventory": True}
        try:
            deployments = await self.list_deployments()
        except ServiceError as exc:
            # The hosted API can refuse the deployment listing for an API key while still
            # serving per-project reads; fall back to the operator's configured names.
            if exc.status in (401, 403) and self.config.devhub_projects:
                names = sorted(set(self.config.devhub_projects))
                return {"projects": [{"id": n, "name": n} for n in names],
                        "source": "AUTHEO_DEVHUB_PROJECTS", "complete_inventory": False,
                        "note": "Deployment listing was refused for these credentials; names come from configuration."}
            raise
        names = sorted({d["project"] for d in deployments.get("deployments", []) if d.get("project")})
        return {"projects": [{"id": name, "name": name} for name in names],
                "source": "deployments", "complete_inventory": False}

    # ---- Mutating calls. Callers must gate these behind explicit confirmation. ----

    @staticmethod
    def _check_target(target: str | None, allowed: set[str]) -> None:
        if target is not None and target not in allowed:
            raise ValueError(f"target must be one of {sorted(allowed)}")

    @staticmethod
    def _check_repo_url(repo_url: str) -> str:
        repo_url = repo_url.strip()
        if not re.match(r"^https://[^\s/@]+/[^\s]+$", repo_url):
            raise ValueError("repo_url must be an https Git URL without embedded credentials")
        return repo_url

    def plan_deploy_git(self, repo_url: str, project: str | None = None, branch: str | None = None,
                        root_dir: str | None = None, target: str | None = None,
                        use_cache: bool | None = None) -> tuple[str, str, dict[str, Any]]:
        self._check_target(target, _TARGETS)
        body: dict[str, Any] = {"repo_url": self._check_repo_url(repo_url)}
        if project and project.strip():
            path_id(project)
            body["project"] = project.strip()
        else:
            body["project"] = stable_project_name(body["repo_url"])
        for key, val in (("branch", branch), ("root_dir", root_dir), ("target", target), ("use_cache", use_cache)):
            if val is not None and val != "":
                body[key] = val
        return "POST", "/v1/git/deploy", body

    def plan_redeploy(self, project: str, target: str | None = None,
                      use_cache: bool | None = None) -> tuple[str, str, dict[str, Any]]:
        self._check_target(target, _TARGETS)
        body: dict[str, Any] = {}
        if target:
            body["target"] = target
        if use_cache is not None:
            body["use_cache"] = use_cache
        return "POST", f"/v1/projects/{path_id(project)}/redeploy", body

    def plan_promote(self, deployment_id: str) -> tuple[str, str, dict[str, Any]]:
        return "POST", f"/v1/deployments/{path_id(deployment_id)}/promote", {}

    def plan_set_env(self, project: str, key: str, value: str, target: str | None = None,
                     sensitive: bool | None = None) -> tuple[str, str, dict[str, Any]]:
        self._check_target(target, _ENV_TARGETS)
        if not _ENV_KEY.match(key):
            raise ValueError("key must be a valid environment variable name")
        body: dict[str, Any] = {"key": key, "value": value}
        if target:
            body["target"] = target
        if sensitive is not None:
            body["sensitive"] = sensitive
        return "POST", f"/v1/projects/{path_id(project)}/env", body

    def plan_delete_env(self, project: str, key: str) -> tuple[str, str, dict[str, Any]]:
        if not _ENV_KEY.match(key):
            raise ValueError("key must be a valid environment variable name")
        return "DELETE", f"/v1/projects/{path_id(project)}/env/{path_id(key)}", {}

    def plan_delete_project(self, project: str) -> tuple[str, str, dict[str, Any]]:
        return "DELETE", f"/v1/projects/{path_id(project)}", {}

    def plan_attach_domain(self, project: str, domain: str) -> tuple[str, str, dict[str, Any]]:
        domain = domain.strip().lower()
        if not _DOMAIN.match(domain):
            raise ValueError("domain must be a fully-qualified domain name")
        return "POST", f"/v1/projects/{path_id(project)}/domains", {"domain": domain}

    async def execute_deploy(self, plan: tuple[str, str, dict[str, Any]], retries: int = 3) -> Any:
        """Run a deploy plan; if the project name is taken (HTTP 409), add a short suffix and retry."""
        method, path, body = plan
        body = dict(body)
        base = body.get("project", "")
        for attempt in range(retries + 1):
            try:
                result = await self.execute((method, path, body))
                if isinstance(result, dict) and body.get("project"):
                    result.setdefault("project", body["project"])
                    if body.get("repo_url"):
                        remember_repo(body["project"], body["repo_url"])
                return result
            except ServiceError as exc:
                if exc.status != 409 or attempt == retries or not base:
                    raise
                body["project"] = f"{base[:52]}-{secrets.token_hex(2)}"
        raise AssertionError("unreachable")

    async def execute_redeploy(self, project: str, plan: tuple[str, str, dict[str, Any]],
                               build_id: str | None = None, target: str | None = None) -> Any:
        """Redeploy a project. Some DevHub builds answer 404 ("no deployment to redeploy yet") from the
        redeploy route; DevHub still redeploys when /v1/git/deploy is called with the existing project
        name and redeploy=true, so use that when we know the repository (from build_id)."""
        try:
            return await self.execute(plan)
        except ServiceError as exc:
            if exc.status != 404:
                raise
        repo = ""
        if build_id:
            build = await self.get_build(build_id)
            if build.get("project") != project:
                raise ValueError("build_id belongs to a different project")
            repo = build.get("repo_url") or ""
        repo = repo or recall_repo(project)
        if not repo.startswith("https://"):
            raise ValueError(
                f"DevHub reports no deployment to redeploy for {project!r}, and this machine has no record of "
                "its repository. Pass build_id of one of its earlier builds, or deploy it once with "
                "autheo_devhub_deploy_git so the repository is remembered."
            )
        _, path, body = self.plan_deploy_git(repo, project=project, target=target)
        body["redeploy"] = True
        result = await self.execute(("POST", path, body))
        if isinstance(result, dict):
            result.setdefault("project", project)
            result["via"] = "git deploy with redeploy=true (the redeploy route answered 404)"
        return result

    async def execute(self, plan: tuple[str, str, dict[str, Any]]) -> Any:
        method, path, body = plan
        # The hosted API answers 415 to a POST without a JSON body, so always send one.
        return await self.http.request(method, self._url(path), json=None if method == "DELETE" else body)

    async def get_job(self, job_id: str) -> dict[str, Any]:
        return await self.get_build(job_id)

    async def deployment_resources(self, deployment_id: str) -> dict[str, Any]:
        return await self.http.get(self._url(f"/v1/deployments/{path_id(deployment_id)}/resources"))

    async def list_logs(self, limit: int = 50) -> dict[str, Any]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        events = await self.http.get(self._url("/v1/logs"))
        events = events if isinstance(events, list) else events.get("events", [])
        return {"events": events[-limit:], "count": len(events)}

    async def list_domains(self) -> dict[str, Any]:
        result = await self.http.get(self._url("/v1/domains"))
        return {"domains": result} if isinstance(result, list) else result

    async def list_functions(self) -> dict[str, Any]:
        result = await self.http.get(self._url("/v1/functions"))
        return {"functions": result} if isinstance(result, list) else result

    def public_url(self, project: str | None, alias: str | None = None) -> str | None:
        """The address a deployed app answers on. With an apps domain configured (the dev profile uses
        couchflare.app) that is https://<project>.<apps_domain>; otherwise the alias DevHub reports."""
        domain = self.config.apps_domain
        if domain and project:
            return f"https://{project}.{domain}"
        return f"https://{alias}" if alias else None

    @staticmethod
    async def probe_url(url: str, timeout: float = 15.0) -> dict[str, Any]:
        """One bounded GET so a deploy result says whether the URL answers, not just that a build finished."""
        import httpx
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as c:
                r = await c.get(url)
            return {"reachable": r.status_code < 500, "status": r.status_code}
        except httpx.HTTPError as exc:
            return {"reachable": False, "error": type(exc).__name__}

    async def wait_for_build(self, build_id: str, timeout_seconds: int = 60,
                             interval_seconds: float = 3.0, on_update: Any = None) -> dict[str, Any]:
        """Poll a build until it reaches a final state or the (bounded) timeout passes.

        on_update(state, new_lines) is awaited on every poll so a caller can stream feedback (the new
        build-log lines since the last poll); the result carries the last log lines and the public url."""
        import asyncio
        import time
        if not 1 <= timeout_seconds <= 300:
            raise ValueError("timeout_seconds must be between 1 and 300")
        final = {"ready", "error", "failed", "canceled"}
        deadline = time.monotonic() + timeout_seconds
        seen = 0
        while True:
            build = await self.get_build(build_id)
            state = build.get("state") or build.get("status")
            lines = build.get("lines", build.get("logs", [])) or []
            texts = [(ln.get("line") if isinstance(ln, dict) else str(ln)) for ln in lines]
            texts = [t for t in texts if t]
            fresh, seen = texts[seen:], max(seen, len(texts))
            if on_update is not None:
                await on_update(state, fresh)
            if state in final:
                return {"build_id": build_id, "state": state, "finished": True,
                        "project": build.get("project"), "alias": build.get("alias"),
                        "url": self.public_url(build.get("project"), build.get("alias")),
                        "deployment_id": build.get("deployment_id"), "error": build.get("error"),
                        "log_tail": texts[-8:]}
            if time.monotonic() >= deadline:
                return {"build_id": build_id, "state": state, "finished": False,
                        "log_tail": texts[-8:],
                        "note": "Still running; call again to keep waiting."}
            await asyncio.sleep(interval_seconds)

    # ---- Databases (Postgres, Redis, and the other kinds DevHub provisions) ----

    _DB_KINDS = ("postgres", "redis", "blob", "queue", "vector", "pubsub", "realtime", "sqlite", "supabase")
    _DB_ENV_NAMES = {"DATABASE_URL", "PRISMA_DATABASE_URL", "REDIS_URL", "DB_REST_TOKEN"}
    _DB_PLAIN = {"host", "port", "database", "user", "net_host", "net_port", "endpoint", "engine", "file", "provider"}

    @classmethod
    def _clean_db(cls, db: Any) -> Any:
        """Drop every secret from a database record: only host, port, database and user are kept, and the
        other connection entries are reduced to their names so an agent can see what an app will receive."""
        if not isinstance(db, dict):
            return db
        out = {k: v for k, v in db.items() if k != "connection"}
        conn = db.get("connection") if isinstance(db.get("connection"), dict) else {}
        out["connection"] = {k: v for k, v in conn.items() if k in cls._DB_PLAIN}
        out["secret_env_names"] = sorted(k for k in conn if k not in cls._DB_PLAIN)
        return out

    async def list_databases(self, project: str | None = None, kind: str | None = None) -> dict[str, Any]:
        path = f"/v1/projects/{path_id(project)}/databases" if project else "/v1/databases"
        rows = await self.http.get(self._url(path))
        rows = rows if isinstance(rows, list) else []
        if kind:
            rows = [r for r in rows if isinstance(r, dict) and r.get("kind") == kind.lower()]
        return {"databases": [self._clean_db(r) for r in rows], "count": len(rows),
                "kinds_available": list(self._DB_KINDS)}

    async def resolve_database(self, ref: str) -> dict[str, Any]:
        """Find a database by id or by name (a name shared by several databases must be given as an id)."""
        rows = await self.http.get(self._url("/v1/databases"))
        rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
        hits = [r for r in rows if r.get("id") == ref] or [r for r in rows if r.get("name") == ref]
        if not hits:
            raise ValueError(f"No database with id or name {ref!r} in this account; list them with autheo_devhub_list_databases")
        if len(hits) > 1:
            raise ValueError(f"{ref!r} matches {len(hits)} databases; pass the id: " + ", ".join(h["id"] for h in hits))
        return hits[0]

    async def get_database(self, ref: str) -> dict[str, Any]:
        found = await self.resolve_database(ref)
        return self._clean_db(await self.http.get(self._url(f"/v1/databases/{path_id(found['id'])}")))

    async def database_health(self, ref: str) -> dict[str, Any]:
        found = await self.resolve_database(ref)
        db = await self.http.get(self._url(f"/v1/databases/{path_id(found['id'])}"))
        status, mode = db.get("status"), db.get("mode")
        out: dict[str, Any] = {
            "id": db.get("id"), "name": db.get("name"), "kind": db.get("kind"), "project": db.get("project"),
            "status": status, "mode": mode, "role": db.get("role"), "region": db.get("region"),
            "host_node": db.get("host_node"), "replicas": db.get("replicas") or [],
            "healthy": status == "ready" and mode == "live",
        }
        problems = []
        if status != "ready":
            problems.append(f"status is {status!r}, not ready" + (" (still provisioning, check again shortly)" if status == "provisioning" else ""))
        if mode != "live":
            problems.append(f"mode is {mode!r}, not live (a simulated database has no running engine)")
        if db.get("note"):
            problems.append(str(db["note"]))
        out["problems"] = problems
        warnings = []
        conn = db.get("connection") if isinstance(db.get("connection"), dict) else {}
        if db.get("kind") in ("postgres", "redis", "supabase") and not db.get("db_host"):
            warnings.append("No public database hostname is configured (db_host is empty), so the connection string "
                            "points at the node's internal network. Apps running in function sandboxes may not be able to reach it.")
        endpoint = str(conn.get("endpoint") or "")
        if endpoint.startswith("http"):
            own = re.sub(r"^https?://([^/]+).*$", r"\1", self.config.devhub_url)
            adv = re.sub(r"^https?://([^/]+).*$", r"\1", endpoint)
            if own != adv:
                warnings.append(f"The database advertises its endpoint on {adv}, but this DevHub is {own}; clients may need the address under {own}.")
        out["warnings"] = warnings
        if db.get("project"):
            try:
                rows = await self.http.get(self._url("/v1/gitops/projects"))
                row = next((r for r in rows if isinstance(r, dict) and r.get("project") == db["project"]), None)
                env = (row or {}).get("settings", {}).get("env", []) if row else []
                names = sorted({e.get("key") or e.get("name") for e in env if isinstance(e, dict)} - {None})
                prefix = re.sub(r"[^A-Z0-9]+", "_", str(db.get("name", "")).upper()) + "_"
                mine = [n for n in names if n.startswith(prefix)] or [n for n in names if n in self._DB_ENV_NAMES]
                out["attached_to_project"] = bool(mine)
                out["project_env_names"] = mine
                if not mine:
                    problems.append("the project has no connection env vars for this database yet")
            except ServiceError:
                pass
        try:
            out["metrics"] = await self.http.get(self._url(f"/v1/databases/{path_id(db['id'])}/metrics"))
        except ServiceError as exc:
            out["metrics"] = None
            out["metrics_note"] = f"Engine metrics are not available from this DevHub (HTTP {exc.status})."
        return out

    def plan_create_database(self, name: str, project: str, kind: str = "postgres",
                             region: str | None = None, replicas: list[str] | None = None
                             ) -> tuple[str, str, dict[str, Any]]:
        kind = kind.strip().lower()
        if kind not in self._DB_KINDS:
            raise ValueError("kind must be one of: " + ", ".join(self._DB_KINDS))
        if not _NAME.match(name or ""):
            raise ValueError("name must be 1-63 lower-case letters, digits or hyphens, starting with a letter or digit")
        if not project:
            raise ValueError("project is required: a database belongs to a project")
        body: dict[str, Any] = {"name": name, "project": path_id(project), "kind": kind}
        if region:
            body["region"] = region
        if replicas:
            body["replicas"] = list(replicas)
        return "POST", "/v1/databases", body

    def plan_delete_database(self, database_id: str) -> tuple[str, str, dict[str, Any]]:
        return "DELETE", f"/v1/databases/{path_id(database_id)}", {}

    def plan_rotate_database(self, database_id: str) -> tuple[str, str, dict[str, Any]]:
        return "POST", f"/v1/databases/{path_id(database_id)}/rotate", {}

    async def create_database(self, plan: tuple[str, str, dict[str, Any]], wait_seconds: int = 0) -> dict[str, Any]:
        created = await self.execute(plan)
        db = created if isinstance(created, dict) else {}
        deadline = asyncio.get_running_loop().time() + max(0, min(wait_seconds, 120))
        while wait_seconds and db.get("id") and db.get("status") == "provisioning" \
                and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(3)
            try:
                db = await self.http.get(self._url(f"/v1/databases/{path_id(db['id'])}"))
            except ServiceError:
                break
        return self._clean_db(db)

    async def mesh_health(self) -> dict[str, Any]:
        return await self.http.get(self._url("/v1/mesh"))

    async def wallet_config(self) -> dict[str, Any]:
        return await self.http.get(
            self._url("/v1/billing/wallet-config")
        )

    async def cluster_status(self) -> dict[str, Any]:
        return await self.http.get(self._url("/v1/cluster"))

    async def overview(self) -> dict[str, Any]:
        return await self.http.get(self._url("/v1/overview"))

    async def security_posture(self) -> dict[str, Any]:
        return await self.http.get(self._url("/v1/security/posture"))

    async def close(self) -> None:
        await self.http.close()


def format_nodes(nodes_payload: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Normalize a DevHub nodes response into a concise list.
    """

    nodes = nodes_payload.get("nodes", nodes_payload.get("items", []))
    result: list[dict[str, Any]] = []
    for node in nodes:
        cap = node.get("capacity") or {
            "cpu": node.get("cpu_cores"),
            "ram_gb": node["mem_total_mb"] / 1024 if node.get("mem_total_mb") is not None else None,
            "storage_gb": node.get("disk_total_gb"),
            "gpu": node.get("gpu_model"), "gpu_count": node.get("gpu_count"),
        }
        result.append(
            {
                "id": node.get("id") or node.get("node_id") or node.get("name"),
                "name": node.get("name"),
                "status": node.get("status", node.get("connectivity", "unknown")),
                "online": node.get("online", node.get("healthy", node.get("status") == "online")),
                "version": node.get("version"),
                "address": node.get("address"),
                "region": node.get("region"),
                "stake": node.get("stake"),
                "capacity": cap,
                "capacity_kind": "reported_hardware_not_reservable_supply",
            }
        )
    return result


def format_deployment(deployment: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": deployment.get("id") or deployment.get("deployment_id"),
        "name": deployment.get("name"),
        "project": deployment.get("project"),
        "status": deployment.get("status"),
        "image": deployment.get("image"),
        "runtime": deployment.get("runtime"),
        "node_id": deployment.get("node_id"),
        "created_at": deployment.get("created_at"),
        "updated_at": deployment.get("updated_at"),
        "resources": deployment.get("resources"),
        "endpoints": deployment.get("endpoints"),
        "raw": deployment,
    }


def format_job(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": job.get("id") or job.get("job_id"),
        "status": job.get("status", job.get("state")),
        "project": job.get("project"),
        "deployment_id": job.get("deployment_id"),
        "created_at": job.get("created_at", job.get("started_ms")),
        "updated_at": job.get("updated_at", job.get("finished_ms")),
        "logs_url": job.get("logs_url"),
        "raw": job,
    }
