"""
Autheo MCP Server

AI-native interface to the Autheo network, marketplace, DevHub,
oracle services, and infrastructure.

V1 focuses on READ and SIMULATE operations.
State-changing blockchain / marketplace operations should be added
only after authentication, authorization, policy, and approval
controls are implemented.

Run:
    python server.py

MCP client configuration will depend on the MCP client being used.
"""

from __future__ import annotations

import math
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations

from autheo_mcp.services.agent_trust import AgentTrustReader, guide
from autheo_mcp.services.config import AutheoConfig
from autheo_mcp.services import devhub_format as _fmt
from autheo_mcp.services.devhub import DevHubClient, format_deployment, format_job, format_nodes
from autheo_mcp.services.marketplace import MarketplaceClient
from autheo_mcp.services.marketplace_api import MarketplaceAPIClient
from autheo_mcp.services.oracle import OracleClient
from autheo_mcp.services.rpc import RpcClient
from autheo_mcp.services import testnet as _tn

# ============================================================================
# Configuration
# ============================================================================

_cfg = AutheoConfig()

AUTHEO_RPC_URL = _cfg.rpc_url
AUTHEO_EVM_RPC_URL = _cfg.evm_rpc_url
AUTHEO_MARKETPLACE_URL = _cfg.marketplace_url
AUTHEO_ORACLE_URL = _cfg.oracle_url
AUTHEO_NETWORK = _cfg.network

# Shared service clients. They are lazy about opening connections.
_devhub = DevHubClient(_cfg)
_oracle = OracleClient(_cfg, _devhub)
_marketplace = MarketplaceClient(_cfg)
_rpc = RpcClient(_cfg)
_market = MarketplaceAPIClient(_cfg)
_testnet = _tn.TestnetClient()


# ============================================================================
# MCP Server
# ============================================================================

@asynccontextmanager
async def lifespan(app: FastMCP):
    try:
        yield {}
    finally:
        await _devhub.close()
        await _oracle.close()
        await _marketplace.http.close()
        await _market.close()
        await _rpc.close()
        await _testnet.close()


mcp = FastMCP("Autheo", lifespan=lifespan)
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)



# ============================================================================
# Health / Server Information
# ============================================================================

@mcp.tool(annotations=READ_ONLY)
def autheo_devhub_format_template(project: str, site_dir: str = "site") -> dict[str, Any]:
    """Return every file of a DevHub-format-compatible static project (template).

    Use this to start a new site that deploys on DevHub as is: root vercel.json, fluid.json,
    root index.html redirect, .vercelignore, and a site folder with index.html,
    styles.css and favicon.svg. Pure and read-only: it returns {path: text} and writes nothing;
    write the files yourself, then call autheo_devhub_format_check. Apps are served at
    https://<project>.couchflare.app.

    Args:
        project: Lower-case name (letters, digits, hyphens). Becomes fluid.json "project".
        site_dir: Folder served as is (default "site"; "dist" for generated output).
    """
    return _fmt.scaffold(project, site_dir)


@mcp.tool(annotations=READ_ONLY)
def autheo_devhub_format_check(files: dict[str, str]) -> dict[str, Any]:
    """Check a set of files against the DevHub static format before deploying.

    Pass {relative path: file text} for the repository (at least the config files and the site
    pages). Returns compatible true/false and one result per rule (ok, warn, fail) with the fix
    in the detail. Pure and read-only; nothing is uploaded.
    """
    return _fmt.check(files)


@mcp.tool(annotations=READ_ONLY)
async def autheo_get_server_info() -> dict[str, Any]:
    """
    Return information about the Autheo MCP server.

    This is a local MCP capability check and does not query the blockchain.
    """

    from autheo_mcp import __version__

    return {
        "name": "Autheo MCP Server",
        "version": __version__,
        "network": AUTHEO_NETWORK,
        "rpc_configured": bool(AUTHEO_RPC_URL),
        "evm_rpc_configured": bool(AUTHEO_EVM_RPC_URL),
        "marketplace_configured": bool(_cfg.marketplace_api_url),
        "oracle_configured": bool(AUTHEO_ORACLE_URL),
        "config": _cfg.as_dict(),
        "mode": "read_and_local_simulate",
        "live_connectivity_verified": False,
        "capabilities": {
            "blockchain_read": True,
            "account_read": True,
            "marketplace_read": True,
            "oracle_read": True,
            "devhub_read": True,
            "simulation": True,
            "transactions": False,
        },
    }


# ============================================================================
# Blockchain
# ============================================================================

@mcp.tool(annotations=READ_ONLY)
async def autheo_get_network_status() -> dict[str, Any]:
    """
    Get the current status of the Autheo network.

    Queries the configured CometBFT RPC endpoint and DevHub health endpoint.
    """

    rpc_status = "unconfigured"
    block_height: int | None = None
    if AUTHEO_RPC_URL:
        try:
            block = await _rpc.get_latest_block()
            block_height = block.get("header", {}).get("height")
            rpc_status = "reachable"
        except Exception as exc:
            rpc_status = f"unreachable: {exc}"

    devhub_status = await _devhub.get_health()

    return {
        "network": AUTHEO_NETWORK,
        "rpc_url": _cfg.safe_url(AUTHEO_RPC_URL),
        "rpc_status": rpc_status,
        "latest_block_height": block_height,
        "devhub": devhub_status,
    }


@mcp.tool(annotations=READ_ONLY)
async def autheo_get_latest_block() -> dict[str, Any]:
    """
    Get the latest Autheo blockchain block.
    """

    try:
        block = await _rpc.get_latest_block()
        return {
            "network": AUTHEO_NETWORK,
            "block": block,
        }
    except Exception as exc:
        return {
            "network": AUTHEO_NETWORK,
            "error": str(exc),
            "rpc_url": _cfg.safe_url(AUTHEO_RPC_URL),
        }


@mcp.tool(annotations=READ_ONLY)
async def autheo_get_block(
    height: int,
) -> dict[str, Any]:
    """
    Retrieve an Autheo block by height.
    """

    if height < 0:
        raise ValueError("Block height cannot be negative.")

    try:
        block = await _rpc.get_block(height)
        return {
            "network": AUTHEO_NETWORK,
            "height": height,
            "block": block,
        }
    except Exception as exc:
        return {
            "network": AUTHEO_NETWORK,
            "height": height,
            "error": str(exc),
            "rpc_url": _cfg.safe_url(AUTHEO_RPC_URL),
        }


@mcp.tool(annotations=READ_ONLY)
async def autheo_get_transaction(
    tx_hash: str,
) -> dict[str, Any]:
    """
    Retrieve an Autheo transaction by transaction hash.
    """

    tx_hash = tx_hash.strip()
    if not tx_hash:
        raise ValueError("Transaction hash is required.")

    try:
        tx = await _rpc.get_transaction(tx_hash)
        return {
            "network": AUTHEO_NETWORK,
            "tx_hash": tx_hash,
            "transaction": tx,
        }
    except Exception as exc:
        return {
            "network": AUTHEO_NETWORK,
            "tx_hash": tx_hash,
            "error": str(exc),
            "rpc_url": _cfg.safe_url(AUTHEO_RPC_URL),
        }


# ============================================================================
# Accounts
# ============================================================================

@mcp.tool(annotations=READ_ONLY)
async def autheo_get_account(
    address: str,
) -> dict[str, Any]:
    """
    Retrieve basic information about an Autheo account.
    """

    address = address.strip()
    if not address:
        raise ValueError("Address is required.")

    try:
        account = await _rpc.get_account(address)
        return {
            "network": AUTHEO_NETWORK,
            "address": address,
            "account": account,
        }
    except Exception as exc:
        return {
            "network": AUTHEO_NETWORK,
            "address": address,
            "error": str(exc),
            "rpc_url": _cfg.safe_url(AUTHEO_RPC_URL),
        }


@mcp.tool(annotations=READ_ONLY)
async def autheo_get_balance(
    address: str,
) -> dict[str, Any]:
    """
    Retrieve the native THEO balance for an Autheo address.
    """

    address = address.strip()
    if not address:
        raise ValueError("Address is required.")

    try:
        return await _rpc.get_balance(address)
    except Exception as exc:
        return {
            "network": AUTHEO_NETWORK,
            "address": address,
            "asset": "THEO",
            "error": str(exc),
            "rpc_url": _cfg.safe_url(AUTHEO_RPC_URL),
        }


# ============================================================================
# THEO Oracle
# ============================================================================

async def _theo_price_usd() -> float | None:
    """
    Try to resolve a THEO/USD reference price.

    The DevHub wallet-config endpoint does not expose a USD price, so this
    returns None unless the operator has configured a price feed. Future
    iterations can query a configured price oracle. Marketplace display feed is supported.
    """

    try:
        return (await _oracle.get_theo_price()).get("price_usd")
    except Exception:
        return None


@mcp.tool(annotations=READ_ONLY)
async def autheo_get_theo_price() -> dict[str, Any]:
    """
    Return display-only THEO/USD data with freshness status; not settlement authority.

    This tool is intentionally separated from marketplace pricing.
    Marketplace prices should be denominated in THEO while this oracle
    provides the external USD reference value.
    """

    try:
        oracle = await _oracle.get_theo_price()
        return oracle
    except Exception as exc:
        return {
            "asset": "THEO",
            "quote_asset": "USD",
            "price_usd": None,
            "source": _cfg.safe_url(_cfg.price_feed_url or (_cfg.marketplace_api_url.rstrip("/") + "/api/market/theo" if _cfg.marketplace_api_url else _cfg.oracle_url)) or None,
            "error": str(exc),
        }


@mcp.tool(annotations=READ_ONLY)
async def autheo_convert_theo_to_usd(
    amount_theo: float,
) -> dict[str, Any]:
    """
    Convert a THEO amount into its USD reference value using the
    Autheo oracle.

    This does not execute a trade.
    """

    if not math.isfinite(amount_theo) or amount_theo < 0:
        raise ValueError("THEO amount cannot be negative.")

    price = await _theo_price_usd()
    estimated_usd = None
    if price is not None:
        estimated_usd = round(amount_theo * price, 6)

    return {
        "asset": "THEO",
        "amount_theo": amount_theo,
        "oracle_price_usd": price,
        "estimated_usd": estimated_usd,
        "source": _cfg.safe_url(_cfg.price_feed_url or (_cfg.marketplace_api_url.rstrip("/") + "/api/market/theo" if _cfg.marketplace_api_url else _cfg.oracle_url)) or None,
    }


@mcp.tool(annotations=READ_ONLY)
async def autheo_convert_usd_to_theo(
    amount_usd: float,
) -> dict[str, Any]:
    """
    Convert a USD reference amount into THEO using the Autheo oracle.

    This is an informational conversion and does not execute a trade.
    """

    if not math.isfinite(amount_usd) or amount_usd < 0:
        raise ValueError("USD amount cannot be negative.")

    price = await _theo_price_usd()
    estimated_theo = None
    if price is not None and price > 0:
        estimated_theo = round(amount_usd / price, 6)

    return {
        "asset": "THEO",
        "amount_usd": amount_usd,
        "oracle_price_usd": price,
        "estimated_theo": estimated_theo,
        "source": _cfg.safe_url(_cfg.price_feed_url or (_cfg.marketplace_api_url.rstrip("/") + "/api/market/theo" if _cfg.marketplace_api_url else _cfg.oracle_url)) or None,
    }


# ============================================================================
# Marketplace
# ============================================================================

@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_categories() -> dict[str, Any]:
    """
    Return the major Autheo marketplace resource categories.
    """

    return {"categories": ["compute", "gpu", "storage", "game_hosting"],
            "source": "marketplace_contract_2026-08-28.v1"}


def _node_matches_compute(
    node: dict[str, Any],
    cpu: int,
    ram_gb: int,
    storage_gb: int,
    gpu: str | None,
    gpu_count: int,
    max_price_theo_hour: float | None,
    min_reputation: float | None,
) -> bool:
    cap = node.get("capacity", {})
    if not isinstance(cap, dict):
        cap = {}

    node_cpu = cap.get("cpu", cap.get("cpu_cores"))
    node_ram = cap.get("ram_gb", cap.get("memory_gb"))
    node_storage = cap.get("storage_gb", cap.get("disk_gb"))
    node_gpu = cap.get("gpu")
    node_gpu_count = cap.get("gpu_count", 0)
    node_price = cap.get("price_theo_hour")
    node_reputation = cap.get("reputation")

    if node.get("online") is not True or node_cpu is None or node_cpu < cpu:
        return False
    if node_ram is None or node_ram < ram_gb:
        return False
    if storage_gb and (node_storage is None or node_storage < storage_gb):
        return False
    if gpu and node_gpu != gpu:
        return False
    if gpu_count and (node_gpu_count or 0) < gpu_count:
        return False
    if max_price_theo_hour is not None:
        if node_price is None or node_price > max_price_theo_hour:
            return False
    if min_reputation is not None:
        if node_reputation is None or node_reputation < min_reputation:
            return False

    return True


@mcp.tool(annotations=READ_ONLY)
async def autheo_compute_search(
    cpu: int,
    ram_gb: int,
    storage_gb: int = 0,
    gpu: str | None = None,
    gpu_count: int = 0,
    max_price_theo_hour: float | None = None,
    min_reputation: float | None = None,
) -> dict[str, Any]:
    """
    Search reported DevHub hardware, NOT reservable marketplace listings. Use autheo_marketplace_list_listings for purchasable inventory.

    Prices are expressed in THEO. USD conversion should be performed
    separately through the Autheo oracle.
    """

    if cpu <= 0:
        raise ValueError("CPU requirement must be greater than zero.")

    if ram_gb <= 0:
        raise ValueError("RAM requirement must be greater than zero.")

    if storage_gb < 0:
        raise ValueError("Storage cannot be negative.")

    if gpu_count < 0:
        raise ValueError("GPU count cannot be negative.")

    if max_price_theo_hour is not None and (not math.isfinite(max_price_theo_hour) or max_price_theo_hour < 0):
        raise ValueError("Maximum THEO price cannot be negative.")

    if min_reputation is not None and not 0 <= min_reputation <= 1:
        raise ValueError("Minimum reputation must be between 0 and 1.")

    requirements = {
        "cpu": cpu,
        "ram_gb": ram_gb,
        "storage_gb": storage_gb,
        "gpu": gpu,
        "gpu_count": gpu_count,
        "max_price_theo_hour": max_price_theo_hour,
        "min_reputation": min_reputation,
    }

    try:
        nodes = format_nodes(await _devhub.list_nodes())
        results = [
            node
            for node in nodes
            if _node_matches_compute(
                node,
                cpu,
                ram_gb,
                storage_gb,
                gpu,
                gpu_count,
                max_price_theo_hour,
                min_reputation,
            )
        ]
        return {
            "query": requirements,
            "source": "devhub_hardware",
            "purchasability_verified": False,
            "results": results,
            "count": len(results),
        }
    except Exception as exc:
        return {
            "query": requirements,
            "results": [],
            "count": 0,
            "error": str(exc),
        }


@mcp.tool(annotations=READ_ONLY)
async def autheo_storage_search(
    storage_gb: int,
    duration_days: int,
    replication_factor: int = 1,
    max_price_theo_month: float | None = None,
    min_reputation: float | None = None,
) -> dict[str, Any]:
    """
    Search reported DevHub storage hardware, NOT reservable marketplace listings.
    """

    if storage_gb <= 0:
        raise ValueError("Storage requirement must be greater than zero.")

    if duration_days <= 0:
        raise ValueError("Duration must be greater than zero.")

    if replication_factor <= 0:
        raise ValueError("Replication factor must be greater than zero.")

    if max_price_theo_month is not None and (not math.isfinite(max_price_theo_month) or max_price_theo_month < 0):
        raise ValueError("Maximum THEO price must be finite and nonnegative.")
    if min_reputation is not None and not 0 <= min_reputation <= 1:
        raise ValueError("Minimum reputation must be between 0 and 1.")
    query = {
        "storage_gb": storage_gb,
        "duration_days": duration_days,
        "replication_factor": replication_factor,
        "max_price_theo_month": max_price_theo_month,
        "min_reputation": min_reputation,
    }

    try:
        nodes = format_nodes(await _devhub.list_nodes())
        results: list[dict[str, Any]] = []
        for node in nodes:
            cap = node.get("capacity", {}) or {}
            node_storage = cap.get("storage_gb", cap.get("disk_gb"))
            node_price = cap.get("price_theo_month")
            node_reputation = cap.get("reputation")
            if node.get("online") is not True or node_storage is None or node_storage < storage_gb:
                continue
            if max_price_theo_month is not None:
                if node_price is None or node_price > max_price_theo_month:
                    continue
            if min_reputation is not None:
                if node_reputation is None or node_reputation < min_reputation:
                    continue
            results.append(node)

        return {
            "query": query,
            "source": "devhub_hardware",
            "purchasability_verified": False,
            "results": results,
            "count": len(results),
        }
    except Exception as exc:
        return {
            "query": query,
            "results": [],
            "count": 0,
            "error": str(exc),
        }


# ============================================================================
# Providers
# ============================================================================

@mcp.tool(annotations=READ_ONLY)
async def autheo_get_provider(
    provider_id: str,
) -> dict[str, Any]:
    """
    Retrieve information about an Autheo marketplace provider.

    Providers are represented by DevHub nodes in the L0 deployment.
    """

    provider_id = provider_id.strip()
    if not provider_id:
        raise ValueError("Provider ID is required.")

    try:
        node = await _devhub.get_node(provider_id)
        if "error" in node:
            return {
                "provider_id": provider_id,
                "error": node["error"],
            }
        return {
            "provider_id": provider_id,
            "node": node,
        }
    except Exception as exc:
        return {
            "provider_id": provider_id,
            "error": str(exc),
        }


@mcp.tool(annotations=READ_ONLY)
async def autheo_get_provider_reputation(
    provider_id: str,
) -> dict[str, Any]:
    """
    Retrieve the reputation information for an Autheo provider.

    Currently sourced from DevHub node capacity metadata.
    """

    provider_id = provider_id.strip()
    if not provider_id:
        raise ValueError("Provider ID is required.")

    try:
        node = await _devhub.get_node(provider_id)
        if "error" in node:
            return {
                "provider_id": provider_id,
                "error": node["error"],
            }
        cap = node.get("capacity", {}) or {}
        return {
            "provider_id": provider_id,
            "trust_score": cap.get("reputation"),
            "uptime": cap.get("uptime"),
            "completed_jobs": cap.get("completed_jobs"),
            "failed_jobs": cap.get("failed_jobs"),
            "disputes": cap.get("disputes"),
            "node": node,
        }
    except Exception as exc:
        return {
            "provider_id": provider_id,
            "error": str(exc),
        }


# ============================================================================
# Marketplace Orders
# ============================================================================

@mcp.tool(annotations=READ_ONLY)
async def autheo_get_order(
    order_id: str,
) -> dict[str, Any]:
    """
    Retrieve an Autheo marketplace order.

    Reads the authenticated Marketplace order. A marketplace order is not a DevHub deployment.
    """

    order_id = order_id.strip()
    if not order_id:
        raise ValueError("Order ID is required.")

    return await _market.order(order_id)


# ============================================================================
# Marketplace Quotes / Simulation
# ============================================================================

async def _estimate_price(
    runtime: str,
    cpu_milli: int,
    memory_mib: int,
    storage_mib: int,
    replicas: int,
    duration_minutes: int,
) -> dict[str, Any]:
    return {"estimated_cost_theo": None, "currency": "THEO", "status": "unavailable",
            "reason": "Pinned DevHub has no pricing estimator. Use autheo_marketplace_estimate_listing.",
            "authoritative": False}


@mcp.tool(annotations=READ_ONLY)
async def autheo_compute_quote(
    cpu: int,
    ram_gb: int,
    duration_hours: float,
    storage_gb: int = 0,
    gpu: str | None = None,
    gpu_count: int = 0,
) -> dict[str, Any]:
    """
    Generate a simulated compute quote.

    This function MUST NOT create an order or move THEO.
    """

    if cpu <= 0:
        raise ValueError("CPU must be greater than zero.")

    if ram_gb <= 0:
        raise ValueError("RAM must be greater than zero.")

    if not math.isfinite(duration_hours) or duration_hours <= 0:
        raise ValueError("Duration must be greater than zero.")

    if storage_gb < 0:
        raise ValueError("Storage cannot be negative.")

    if gpu_count < 0:
        raise ValueError("GPU count cannot be negative.")
    duration_minutes = math.ceil(duration_hours * 60)
    estimate = await _estimate_price(
        runtime="compute",
        cpu_milli=cpu * 1000,
        memory_mib=ram_gb * 1024,
        storage_mib=storage_gb * 1024,
        replicas=1,
        duration_minutes=duration_minutes,
    )

    price_theo = estimate.get("estimated_cost_theo")
    estimated_usd = None
    theo_price = await _theo_price_usd()
    if price_theo is not None and theo_price is not None:
        estimated_usd = round(price_theo * theo_price, 6)

    return {
        "simulation": True,
        "resources": {
            "cpu": cpu,
            "ram_gb": ram_gb,
            "storage_gb": storage_gb,
            "gpu": gpu,
            "gpu_count": gpu_count,
            "duration_hours": duration_hours,
        },
        "price_theo": price_theo,
        "estimated_usd": estimated_usd,
        "estimate": estimate,
    }


@mcp.tool(annotations=READ_ONLY)
async def autheo_storage_quote(
    storage_gb: int,
    duration_days: int,
    replication_factor: int = 1,
) -> dict[str, Any]:
    """
    Generate a simulated storage quote.

    This function MUST NOT create a storage contract or transfer THEO.
    """

    if storage_gb <= 0:
        raise ValueError("Storage must be greater than zero.")

    if duration_days <= 0:
        raise ValueError("Duration must be greater than zero.")

    if replication_factor <= 0:
        raise ValueError("Replication factor must be greater than zero.")

    duration_minutes = duration_days * 24 * 60
    estimate = await _estimate_price(
        runtime="storage",
        cpu_milli=0,
        memory_mib=0,
        storage_mib=storage_gb * 1024,
        replicas=replication_factor,
        duration_minutes=duration_minutes,
    )

    price_theo = estimate.get("estimated_cost_theo")
    estimated_usd = None
    theo_price = await _theo_price_usd()
    if price_theo is not None and theo_price is not None:
        estimated_usd = round(price_theo * theo_price, 6)

    return {
        "simulation": True,
        "storage": {
            "storage_gb": storage_gb,
            "duration_days": duration_days,
            "replication_factor": replication_factor,
        },
        "price_theo": price_theo,
        "estimated_usd": estimated_usd,
        "estimate": estimate,
    }


# ============================================================================
# DevHub
# ============================================================================

@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_search(
    query: str,
) -> dict[str, Any]:
    """
    Search deployment-backed DevHub projects and deployments (not a complete project inventory).
    """

    query = query.strip()
    if not query:
        raise ValueError("Search query is required.")

    try:
        projects = await _devhub.list_projects()
        try:
            deployments = await _devhub.list_deployments()
        except Exception:
            deployments = {"deployments": []}
        query_lower = query.lower()
        project_results: list[dict[str, Any]] = []
        deployment_results: list[dict[str, Any]] = []

        for project in projects.get("projects", projects.get("items", [])):
            name = project.get("id") or project.get("name") or ""
            if query_lower in name.lower():
                project_results.append(project)

        for deployment in deployments.get("deployments", deployments.get("items", [])):
            project = deployment.get("project", "")
            name = deployment.get("name", "")
            if query_lower in project.lower() or query_lower in name.lower():
                deployment_results.append(format_deployment(deployment))

        return {
            "query": query,
            "project_inventory_complete": False,
            "projects": project_results,
            "deployments": deployment_results,
            "count": len(project_results) + len(deployment_results),
        }
    except Exception as exc:
        return {
            "query": query,
            "projects": [],
            "deployments": [],
            "count": 0,
            "error": str(exc),
        }


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_get_project(
    project_id: str,
) -> dict[str, Any]:
    """
    Retrieve an Autheo DevHub project.
    """

    project_id = project_id.strip()
    if not project_id:
        raise ValueError("Project ID is required.")

    try:
        project = await _devhub.get_project(project_id)
        return {
            "project_id": project_id,
            "project": project,
        }
    except Exception as exc:
        return {
            "project_id": project_id,
            "error": str(exc),
        }


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_check_project_name(name: str) -> dict[str, Any]:
    """
    Check whether a DevHub project name is valid and unused in this account, with suggestions when it is not. Names are global across DevHub, so a name that is free here can still be taken by someone else.
    """
    return await _devhub.check_project_name(name)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_get_job(
    job_id: str,
) -> dict[str, Any]:
    """
    Retrieve an Autheo DevHub workload/job.
    """

    job_id = job_id.strip()
    if not job_id:
        raise ValueError("Job ID is required.")

    try:
        job = format_job(await _devhub.get_job(job_id))
        return {
            "job_id": job_id,
            "job": job,
        }
    except Exception as exc:
        return {
            "job_id": job_id,
            "error": str(exc),
        }


# Read-only integration tools backed by the pinned upstream handlers.

@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_list_listings(resource_type: str | None = None,
                                         region: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Browse purchasable Marketplace listings; preserves exact THEO strings and upstream page metadata."""
    return await _market.listings(resource_type, region, limit)


@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_get_listing(listing_id: str) -> dict[str, Any]:
    """Get live listing detail, constraints and canonical decimal-string price."""
    return await _market.listing(listing_id)


@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_get_capacity() -> dict[str, Any]:
    """Read public capacity projection; does not expose the private mesh advertisement API."""
    return await _market.capacity()


@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_list_orders() -> dict[str, Any]:
    """List orders for the configured Clerk session's buyer tenant (upstream limit 100)."""
    return await _market.orders()


@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_get_placement_policy(order_id: str) -> dict[str, Any]:
    """Read an order's placement constraints; never schedule or mutate the policy."""
    return await _market.order(order_id, "placement_policy")


@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_get_settlement_status(order_id: str) -> dict[str, Any]:
    """Read recorded settlement status. Does NOT verify payments or trigger allocation."""
    return await _market.order(order_id, "settlement_status")


@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_provider_view(view: str = "profile") -> dict[str, Any]:
    """Read own provider profile, listings, node_bindings, orders, or infrastructure_rewards; Clerk role/tenant enforced upstream."""
    return await _market.provider(view)


@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_estimate_listing(listing_id: str, quantity: int = 1,
                                             duration: int = 1, duration_unit: str = "hour") -> dict[str, Any]:
    """Local exact-decimal estimate from current listing price; NOT an authoritative checkout quote/reservation."""
    return await _market.estimate(listing_id, quantity, duration, duration_unit)


@mcp.tool(annotations=READ_ONLY)
async def autheo_marketplace_list_l0_deployments() -> dict[str, Any]:
    """Private HMAC/mTLS service read of short-lived L0 advertisements. Not public listing inventory."""
    return await _marketplace.list_deployments()


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_list_nodes() -> dict[str, Any]:
    """Read and normalize DevHub nodes; hardware totals do not imply available marketplace capacity."""
    return {"nodes": format_nodes(await _devhub.list_nodes())}


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_list_deployments() -> dict[str, Any]:
    """Read deployments visible to the configured DevHub team."""
    return await _devhub.list_deployments()


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_get_deployment(deployment_id: str) -> dict[str, Any]:
    """Find a deployment in the team-scoped /deployments response."""
    return await _devhub.get_deployment(deployment_id)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_list_projects() -> dict[str, Any]:
    """List project names derived from visible deployments; undeployed projects are not included."""
    return await _devhub.list_projects()


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_get_build(build_id: str) -> dict[str, Any]:
    """Read DevHub build state and evidence from the real /v1/builds/{id} route."""
    return await _devhub.get_build(build_id)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_get_build_logs(build_id: str, tail: int = 200) -> dict[str, Any]:
    """Read the last 1–2000 build log lines; never executes a build."""
    return await _devhub.get_job_logs(build_id, tail)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_get_logs(limit: int = 50) -> dict[str, Any]:
    """Read the most recent request and control-plane events for the configured DevHub team (1-500)."""
    return await _devhub.list_logs(limit)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_list_databases(project: str | None = None, kind: str | None = None) -> dict[str, Any]:
    """List the account's databases (postgres, redis, blob, queue, vector, pubsub, realtime, sqlite, supabase), optionally for one project or kind. Secrets are never returned: only host, port, database and user, plus the names of the env vars an app receives."""
    return await _devhub.list_databases(project, kind)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_get_database(database: str) -> dict[str, Any]:
    """Read one database by id or name: kind, project, status, region, replicas and connection facts. Credentials are never returned."""
    return await _devhub.get_database(database)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_database_health(database: str) -> dict[str, Any]:
    """Check a database's health by id or name: healthy only when status is ready and mode is live, with the problems found and engine metrics when this DevHub serves them."""
    return await _devhub.database_health(database)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_list_domains() -> dict[str, Any]:
    """List custom domains attached to the configured DevHub team."""
    return await _devhub.list_domains()


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_list_functions() -> dict[str, Any]:
    """List serverless functions registered for the configured DevHub team."""
    return await _devhub.list_functions()


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_wait_for_build(build_id: str, timeout_seconds: int = 60) -> dict[str, Any]:
    """Wait up to timeout_seconds (1-300) for a build to reach ready, error, failed or canceled; read-only polling that never starts a build."""
    return await _devhub.wait_for_build(build_id, timeout_seconds)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_get_deployment_resources(deployment_id: str) -> dict[str, Any]:
    """Read actual deployment resources from DevHub."""
    return await _devhub.deployment_resources(deployment_id)


@mcp.tool(annotations=READ_ONLY)
async def autheo_devhub_status(view: str = "overview") -> dict[str, Any]:
    """Read health, overview, cluster, mesh, security, or wallet metadata. `health` needs no credentials and only proves the process is up, not that the mesh is healthy."""
    readers = {"health": _devhub.get_health, "overview": _devhub.overview, "cluster": _devhub.cluster_status,
               "mesh": _devhub.mesh_health, "security": _devhub.security_posture,
               "wallet": _devhub.wallet_config}
    if view not in readers:
        raise ValueError("view must be health, overview, cluster, mesh, security, or wallet")
    return await readers[view]()


@mcp.tool(annotations=READ_ONLY)
async def autheo_get_integration_guide() -> dict[str, Any]:
    """Local integration map and prerequisites; does not claim a live backend connection."""
    return {"mode": "read_and_local_simulate", "writes_enabled": False,
            "devhub": {"repository": "https://github.com/ThothDivision/L0_devhub_deploy",
                       "revision": "a79661405925ab6fbca8ab42463b5d6ff52ab36e",
                       "url_setting": "AUTHEO_DEVHUB_URL", "auth": "Hive JWT/API key"},
            "marketplace": {"repository": "https://github.com/ThothDivision/autheo_marketplace_deploy",
                            "revision": "8cda17f6a908371f5045a560fd2a9d6a39f5af67",
                            "url_setting": "AUTHEO_MARKETPLACE_API_URL", "contract": "2026-08-28.v1",
                            "public": "listings/capacity", "private_reads": "Clerk session and server-enforced roles"},
            "private_bridge": {"url_setting": "AUTHEO_MARKETPLACE_URL", "auth": "HMAC plus mTLS on private gateway"},
            "limits": ["No orders, payments, allocations or deployments are created",
                       "Legacy hardware search is not commercial inventory",
                       "USD feed is display-only; stale/unavailable data cannot price conversions",
                       "No backend connection has been established by this local guide"]}


@mcp.resource("autheo://integrations")
async def autheo_integrations_resource() -> str:
    """Pinned integration contracts and setup boundaries."""
    import json
    return json.dumps(await autheo_get_integration_guide(), indent=2)


# ============================================================================
# MCP Resources
# ============================================================================

@mcp.resource("autheo://network")
async def autheo_network_resource() -> str:
    """
    Basic Autheo network information.
    """

    return (
        f"Autheo network: {AUTHEO_NETWORK}\n"
        f"RPC endpoint: {_cfg.safe_url(AUTHEO_RPC_URL)}\n"
    )


@mcp.resource("autheo://marketplace")
async def autheo_marketplace_resource() -> str:
    """
    Description of the Autheo marketplace.
    """

    return """
Autheo Marketplace

Primary resource categories:

- Compute
- GPU
- Storage
- Game hosting

Marketplace prices are denominated in THEO.
USD values are display-only. Settlement prices remain exact THEO strings.
""".strip()


@mcp.resource("autheo://capabilities")
async def autheo_capabilities_resource() -> str:
    """
    Describe the capabilities exposed by this MCP server.
    """

    return """
Autheo MCP capabilities

READ:
- Network
- Blocks
- Transactions
- Accounts
- THEO balances
- Oracle prices
- Authenticated provider views
- Public listings and capacity
- Placement policies and settlement status
- Compute
- Storage
- Orders
- DevHub

SIMULATE:
- Exact-decimal listing estimates (not checkout quotes)
- Legacy resource quotes report unavailable pricing
- USD/THEO conversions

EXECUTE:
- Disabled in V1
""".strip()


@mcp.tool(annotations=READ_ONLY)
async def autheo_agent_trust_guide() -> dict[str, Any]:
    """Explain agent trust setup and boundaries. Does not issue identity, authority, or wallet access."""
    return guide()


@mcp.tool(annotations=READ_ONLY)
async def autheo_agent_trust_status() -> dict[str, Any]:
    """Inspect a pinned-issuer signed snapshot and audit summary. Never grants execution authority."""
    return AgentTrustReader(_cfg).section("audit")


@mcp.tool(annotations=READ_ONLY)
async def autheo_agent_get_passport() -> dict[str, Any]:
    """Read the configured agent's issuer-asserted identity, not a proof of legal ownership."""
    return AgentTrustReader(_cfg).section("passport")


@mcp.tool(annotations=READ_ONLY)
async def autheo_agent_get_mandate() -> dict[str, Any]:
    """Inspect scoped mandate and DEMO budget summary; no real wallet funds or approvals."""
    return AgentTrustReader(_cfg).section("mandate")


@mcp.tool(annotations=READ_ONLY)
async def autheo_agent_list_receipts(limit: int = 20) -> dict[str, Any]:
    """Read up to 20 signed-snapshot receipt summaries; not an independent action/chain proof."""
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Receipt limit must be between 1 and 20.")
    return AgentTrustReader(_cfg).section("receipts", limit)


@mcp.resource("autheo://agent-trust")
async def autheo_agent_trust_resource() -> str:
    """Local documentation of the external agent environment's trust boundary."""
    import json
    return json.dumps(guide(), indent=2)


# ============================================================================
# DevHub write tools (opt-in)
# ============================================================================
# Registered only when AUTHEO_ENABLE_WRITES=1. Every tool previews by default and acts only
# when called with confirm=true, so an agent has to ask for the real change explicitly.

def _register_write_tools(app: FastMCP, devhub: DevHubClient | None = None) -> None:
    client = devhub or _devhub
    CHANGE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                             openWorldHint=True)
    DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                                  openWorldHint=True)

    async def run(plan: tuple[str, str, dict[str, Any]], confirm: bool, shown: dict[str, Any] | None = None,
                  deploy: bool = False, runner: Any = None) -> dict[str, Any]:
        method, path, body = plan
        preview = {"method": method, "path": path, "body": shown if shown is not None else body}
        if not confirm:
            return {"dry_run": True, "would_send": preview,
                    "next": "Call again with confirm=true to make this change."}
        if runner is not None:
            result = await runner()
        else:
            result = await (client.execute_deploy(plan) if deploy else client.execute(plan))
        return {"dry_run": False, "sent": {"method": method, "path": path}, "result": result}

    @app.tool(annotations=CHANGE)
    async def autheo_devhub_deploy_git(repo_url: str, project: str | None = None,
                                       branch: str | None = None, root_dir: str | None = None,
                                       target: str | None = None, use_cache: bool | None = None,
                                       wait: bool = False, confirm: bool = False,
                                       ctx: Context | None = None) -> dict[str, Any]:
        """Clone, build and deploy a public https Git repository to DevHub. Leave project empty for a readable name derived from the repository (the same name in the preview and the confirmed call, skipping names already in your account); if a name is taken a short suffix is added and the deploy retried. The preview says whether the name already exists. With wait=true the confirmed call waits (up to 4 minutes) for the build and returns its state and url, streaming progress and build-log lines while it runs and probing the url when ready (the url is https://<project>.<apps domain>, which is <project>.couchflare.app on the dev profile). Previews unless confirm=true. target is production or preview; omit it to classify by branch."""
        plan = client.plan_deploy_git(repo_url, project, branch, root_dir, target, use_cache)
        name, exists = await client.pick_deploy_name(repo_url, project)
        plan[2]["project"] = name
        if not confirm:
            out = await run(plan, False)
            out["project_exists"] = exists
            if exists:
                out["warning"] = ("This project already exists; deploying under this name will add a short suffix. "
                                  "Use autheo_devhub_redeploy_project to rebuild it instead.")
            return out

        async def say(message: str, progress: float | None = None) -> None:
            """Feedback while deploying: an MCP log message plus a progress tick the client may show."""
            if ctx is None:
                return
            try:
                await ctx.info(message)
                if progress is not None:
                    await ctx.report_progress(progress, 100, message)
            except Exception:  # feedback must never fail a deploy
                pass

        async def go() -> Any:
            await say(f"Deploying {repo_url} as {name} ...", 5)
            result = await client.execute_deploy(plan)
            await say(f"Build {result.get('build_id') if isinstance(result, dict) else '?'} started", 15)
            if wait and isinstance(result, dict) and result.get("build_id"):
                ticks = {"n": 0}

                async def on_update(state: Any, fresh: list[str]) -> None:
                    ticks["n"] += 1
                    for line in fresh:
                        await say(line)
                    await say(f"Build state: {state}", min(90, 15 + ticks["n"] * 5))

                built = await client.wait_for_build(result["build_id"], timeout_seconds=240, on_update=on_update)
                result = {**result, **{k: built.get(k) for k in ("state", "finished", "alias", "deployment_id",
                                                                 "error", "log_tail", "url")}}
                if built.get("url"):
                    result["alias_reported_by_devhub"] = built.get("alias")
                    if built.get("state") == "ready":
                        await say(f"Build ready; checking {built['url']} ...", 95)
                        result["live_check"] = await client.probe_url(built["url"])
                        ok = result["live_check"].get("reachable")
                        await say(f"{built['url']} is live" if ok else
                                  f"{built['url']} not answering yet (TLS or DNS may still be settling)", 100)
                    else:
                        await say(f"Build {built.get('state')}: {built.get('error')}", 100)
            return result
        return await run(plan, True, runner=go)

    @app.tool(annotations=CHANGE)
    async def autheo_devhub_redeploy_project(project: str, target: str | None = None,
                                             use_cache: bool | None = None, build_id: str | None = None,
                                             confirm: bool = False) -> dict[str, Any]:
        """Rebuild a project's latest source with its current settings. If DevHub answers 404 (seen on the hosted DevHub), the repository remembered from an earlier deploy through this MCP (or the one behind build_id) is deployed again with redeploy=true. Previews unless confirm=true."""
        plan = client.plan_redeploy(project, target, use_cache)
        return await run(plan, confirm,
                         runner=lambda: client.execute_redeploy(project, plan, build_id, target))

    @app.tool(annotations=DESTRUCTIVE)
    async def autheo_devhub_promote_deployment(deployment_id: str, confirm: bool = False) -> dict[str, Any]:
        """Promote a deployment, or roll production back to an earlier one, by re-pointing the production alias. No rebuild. Previews unless confirm=true."""
        return await run(client.plan_promote(deployment_id), confirm)

    @app.tool(annotations=CHANGE)
    async def autheo_devhub_set_env_var(project: str, key: str, value: str, target: str | None = None,
                                        sensitive: bool | None = None,
                                        confirm: bool = False) -> dict[str, Any]:
        """Add or update a project environment variable (target production, preview or all). The value is never echoed in a preview. Previews unless confirm=true."""
        plan = client.plan_set_env(project, key, value, target, sensitive)
        shown = {**plan[2], "value": "<hidden>"}
        return await run(plan, confirm, shown)

    @app.tool(annotations=DESTRUCTIVE)
    async def autheo_devhub_delete_env_var(project: str, key: str, confirm: bool = False) -> dict[str, Any]:
        """Remove an environment variable from a project. Previews unless confirm=true."""
        return await run(client.plan_delete_env(project, key), confirm)

    @app.tool(annotations=DESTRUCTIVE)
    async def autheo_devhub_delete_project(project: str, confirm_name: str | None = None,
                                           confirm: bool = False) -> dict[str, Any]:
        """Permanently delete a project with its deployments and settings, across the mesh. This cannot be undone and the name is not reusable. Previews unless confirm=true, and confirm=true also needs confirm_name to equal project exactly."""
        plan = client.plan_delete_project(project)
        if confirm and confirm_name != project:
            raise ValueError("confirm_name must equal project to delete it")
        exists = await client.project_exists(project)
        if exists is False:
            raise ValueError(f"No project named {project!r} in this account; nothing to delete")
        out = await run(plan, confirm)
        out["project_exists"] = exists
        return out

    @app.tool(annotations=CHANGE)
    async def autheo_devhub_create_database(name: str, project: str, kind: str = "postgres",
                                            region: str | None = None, wait: bool = True,
                                            confirm: bool = False) -> dict[str, Any]:
        """Provision a database (postgres, redis, blob, queue, vector, pubsub, realtime, sqlite or supabase) for a project. Creating is idempotent per project, name and kind. With wait=true the confirmed call waits up to 90 seconds for it to become ready. The connection string is injected into the project's environment by DevHub and is never returned here. Previews unless confirm=true."""
        plan = client.plan_create_database(name, project, kind, region)
        if await client.project_exists(project) is False:
            raise ValueError(f"No project named {project!r} in this account; deploy it first or pick an existing project")
        return await run(plan, confirm, runner=lambda: client.create_database(plan, 90 if wait else 0))

    @app.tool(annotations=DESTRUCTIVE)
    async def autheo_devhub_delete_database(database: str, confirm_name: str | None = None,
                                            confirm: bool = False) -> dict[str, Any]:
        """Permanently delete a database and its data, by id or name. This cannot be undone. Previews unless confirm=true, and confirm=true also needs confirm_name to equal the database's name exactly."""
        found = await client.resolve_database(database)
        plan = client.plan_delete_database(found["id"])
        if confirm and confirm_name != found.get("name"):
            raise ValueError(f"confirm_name must equal the database name {found.get('name')!r} to delete it")
        out = await run(plan, confirm)
        out["database"] = {k: found.get(k) for k in ("id", "name", "kind", "project", "status")}
        return out

    @app.tool(annotations=DESTRUCTIVE)
    async def autheo_devhub_rotate_database_credentials(database: str, confirm: bool = False) -> dict[str, Any]:
        """Rotate a database's credentials, by id or name. Running apps keep the old values until they are redeployed. New values are never returned. Previews unless confirm=true."""
        found = await client.resolve_database(database)
        plan = client.plan_rotate_database(found["id"])

        async def go() -> Any:
            result = await client.execute(plan)
            return {"rotated": True, "database": found.get("name"),
                    "next": "Redeploy the project so it picks up the new credentials."} if result is not None else {"rotated": True}
        return await run(plan, confirm, runner=go)

    @app.tool(annotations=CHANGE)
    async def autheo_devhub_attach_domain(project: str, domain: str, confirm: bool = False) -> dict[str, Any]:
        """Attach a custom domain to a project. Previews unless confirm=true."""
        return await run(client.plan_attach_domain(project, domain), confirm)


if _cfg.enable_writes:
    _register_write_tools(mcp)


# ============================================================================
# Autheo testnet (chain id 21270). Fixed to the testnet endpoints, whatever AUTHEO_PROFILE says.
# ============================================================================

async def _tn_guard(fn: Any) -> dict[str, Any]:
    try:
        return {"network": "autheo-testnet", "result": await fn()}
    except (_tn.TestnetError, ValueError) as exc:
        return {"network": "autheo-testnet", "error": str(exc)}
    except Exception as exc:
        return {"network": "autheo-testnet", "error": f"{type(exc).__name__}: {exc}"}


@mcp.tool(annotations=READ_ONLY)
async def autheo_testnet_status() -> dict[str, Any]:
    """Live health check of the Autheo testnet: EVM chain id (21270), block heights, gas price, sync state, node app version, bonded stake, explorer totals and faucet reachability. Each service is probed separately, so one outage is named in `errors` and does not hide the rest."""
    return await _testnet.status()


@mcp.tool(annotations=READ_ONLY)
async def autheo_testnet_balance(address: str) -> dict[str, Any]:
    """THEO balance (18 decimals, denom aauth) of an Autheo testnet account. Accepts 0x... or tautheo1... addresses; other networks' prefixes are refused."""
    return await _tn_guard(lambda: _testnet.balance(address))


@mcp.tool(annotations=READ_ONLY)
async def autheo_testnet_evm_rpc(method: str, params: list[Any] | None = None) -> dict[str, Any]:
    """Call a read-only EVM JSON-RPC method on the testnet (eth_getBalance, eth_getBlockByNumber, eth_getTransactionReceipt, eth_getCode, eth_call, eth_estimateGas, eth_getLogs, eth_gasPrice, ...). Methods that sign or send are refused; use autheo_testnet_send_raw_transaction for a signed transaction."""
    return await _tn_guard(lambda: _testnet.evm(method, params))


@mcp.tool(annotations=READ_ONLY)
async def autheo_testnet_cosmos_query(path: str) -> dict[str, Any]:
    """GET a Cosmos REST query on the testnet, for example /cosmos/staking/v1beta1/validators?pagination.limit=5, /cosmos/bank/v1beta1/supply, /cosmos/gov/v1/proposals, /cosmos/base/tendermint/v1beta1/node_info. Paths must start with /cosmos/, /ethermint/, /ibc/ or /autheo/. Custom Autheo modules (theoq, e2ee, license) are in genesis but their REST routes answer 'Not Implemented' today."""
    return await _tn_guard(lambda: _testnet.rest(path))


@mcp.tool(annotations=READ_ONLY)
async def autheo_testnet_explorer(path: str) -> dict[str, Any]:
    """GET the Blockscout explorer API (v2) of the testnet, for example /api/v2/stats, /api/v2/blocks, /api/v2/transactions, /api/v2/addresses/<0x...>, /api/v2/smart-contracts/<0x...>."""
    return await _tn_guard(lambda: _testnet.explorer(path))


@mcp.tool(annotations=READ_ONLY)
def autheo_testnet_faucet_info(address: str | None = None) -> dict[str, Any]:
    """Where to get testnet THEO. The faucet is a web form that this server does not automate: open the URL, paste the address and submit it yourself. Pass an address to have it checked and normalised to 0x form first."""
    out: dict[str, Any] = {"faucet_url": _testnet.urls["faucet"], "automated": False,
                           "next": "Open the faucet in a browser, paste the address, then check it with autheo_testnet_balance."}
    if address:
        try:
            out["address"] = _tn.to_hex_address(address)
        except _tn.TestnetError as exc:
            out["error"] = str(exc)
    return out


def _register_testnet_write_tools(app: FastMCP) -> None:
    SEND = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)

    @app.tool(annotations=SEND)
    async def autheo_testnet_send_raw_transaction(raw_tx: str, confirm: bool = False) -> dict[str, Any]:
        """Relay an already-signed EVM transaction (0x hex) to the Autheo testnet. The server holds no key and signs nothing: sign elsewhere, pass the result. Checks the endpoint really is chain 21270 before sending. Previews unless confirm=true."""
        try:
            raw = _testnet.check_raw_evm_tx(raw_tx)
        except _tn.TestnetError as exc:
            return {"error": str(exc)}
        if not confirm:
            return {"dry_run": True, "would_send": {"bytes": (len(raw) - 2) // 2, "chain_id": _tn.TESTNET_CHAIN_ID},
                    "next": "Call again with confirm=true to broadcast."}
        res = await _tn_guard(lambda: _testnet.send_raw_evm_tx(raw))
        if "result" in res:
            res["explorer_url"] = _testnet.tx_url(res["result"])
        return {"dry_run": False, **res}

    @app.tool(annotations=SEND)
    async def autheo_testnet_broadcast_cosmos_tx(tx_bytes_b64: str, confirm: bool = False) -> dict[str, Any]:
        """Relay an already-signed, serialized Cosmos transaction (base64 TxRaw bytes) to the Autheo testnet in sync mode. Signs nothing. Checks the endpoint is chain autheo_21270-1 first. Previews unless confirm=true."""
        try:
            b = _testnet.check_cosmos_tx_bytes(tx_bytes_b64)
        except _tn.TestnetError as exc:
            return {"error": str(exc)}
        if not confirm:
            return {"dry_run": True, "would_send": {"base64_chars": len(b), "chain": _tn.TESTNET_COSMOS_CHAIN_ID},
                    "next": "Call again with confirm=true to broadcast."}
        return {"dry_run": False, **await _tn_guard(lambda: _testnet.broadcast_cosmos_tx(b))}


if _cfg.enable_writes:
    _register_testnet_write_tools(mcp)


# ============================================================================
# Entry Point
# ============================================================================

def main() -> None:
    """Entry point shared by the installed command and module invocation."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
