"""
Autheo testnet client.

Talks to the public Autheo testnet (chain id 21270, Cosmos chain id ``autheo_21270-1``) over its
EVM JSON-RPC, CometBFT RPC, Cosmos REST and Blockscout explorer. The endpoints are fixed to the
testnet and are independent of the mainnet-style defaults in ``AutheoConfig``, so a testnet tool
can never reach another network by accident. Override them with ``AUTHEO_TESTNET_*`` variables.

Nothing here holds a key. Writes are limited to relaying a transaction that was already signed.
"""

from __future__ import annotations

import os
import re
from typing import Any
from urllib.parse import quote

import httpx

TESTNET_CHAIN_ID = 21270
TESTNET_COSMOS_CHAIN_ID = "autheo_21270-1"
TESTNET_DENOM = "aauth"
TESTNET_BECH32_PREFIX = "tautheo"
DECIMALS = 18

DEFAULTS = {
    "evm_rpc": "https://rpc.testnet.autheo.com",
    "cosmos_rpc": "https://cosmos-rpc.testnet.autheo.com",
    "rest": "https://rest.testnet.autheo.com",
    "explorer": "https://evm-explorer.testnet.autheo.com",
    "cosmos_explorer": "https://cosmos.testnet.autheo.com",
    "faucet": "https://faucet.testnet.autheo.com",
}

# Read-only EVM methods an agent may call. Anything that signs or sends is deliberately absent.
EVM_READ_METHODS = frozenset({
    "eth_chainId", "eth_blockNumber", "eth_gasPrice", "eth_maxPriorityFeePerGas", "eth_feeHistory",
    "eth_getBalance", "eth_getCode", "eth_getStorageAt", "eth_getTransactionCount",
    "eth_getBlockByNumber", "eth_getBlockByHash", "eth_getBlockTransactionCountByNumber",
    "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_getLogs",
    "eth_call", "eth_estimateGas", "eth_syncing", "net_version", "net_listening", "web3_clientVersion",
})

_REST_PREFIXES = ("/cosmos/", "/ethermint/", "/ibc/", "/autheo/")
_HEX_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
_HEX_DATA = re.compile(r"^0x([0-9a-fA-F]{2})+$")
_BECH32_CHARS = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


class TestnetError(ValueError):
    """A request the testnet tools refuse before it reaches the network."""


def endpoints() -> dict[str, str]:
    """The testnet URLs, with any AUTHEO_TESTNET_<NAME> override applied."""
    out = {}
    for name, default in DEFAULTS.items():
        value = os.getenv(f"AUTHEO_TESTNET_{name.upper()}", "").strip() or default
        out[name] = value.rstrip("/")
    return out


def _bech32_decode(addr: str) -> tuple[str, bytes]:
    addr = addr.strip().lower()
    if "1" not in addr:
        raise TestnetError("Not a bech32 address.")
    hrp, data = addr.rsplit("1", 1)
    if len(data) < 7 or not hrp or any(c not in _BECH32_CHARS for c in data):
        raise TestnetError("Not a bech32 address.")
    values = [_BECH32_CHARS.index(c) for c in data]

    def polymod(vals: list[int]) -> int:
        gens = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
        chk = 1
        for v in vals:
            top = chk >> 25
            chk = (chk & 0x1FFFFFF) << 5 ^ v
            for i in range(5):
                chk ^= gens[i] if (top >> i) & 1 else 0
        return chk

    expand = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    if polymod(expand + values) != 1:
        raise TestnetError("Bad bech32 checksum.")
    acc = bits = 0
    out = bytearray()
    for v in values[:-6]:
        acc = (acc << 5) | v
        bits += 5
        while bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 0xFF)
    return hrp, bytes(out)


def to_hex_address(address: str) -> str:
    """Accept 0x... or tautheo1... and return the 0x form. Refuse any other network's prefix."""
    address = address.strip()
    if _HEX_ADDR.match(address):
        return address.lower()
    hrp, raw = _bech32_decode(address)
    if hrp != TESTNET_BECH32_PREFIX:
        raise TestnetError(f"Address prefix {hrp!r} is not the testnet prefix {TESTNET_BECH32_PREFIX!r}.")
    if len(raw) != 20:
        raise TestnetError("A testnet account address decodes to 20 bytes.")
    return "0x" + raw.hex()


def format_theo(wei: int) -> str:
    whole, frac = divmod(wei, 10**DECIMALS)
    return f"{whole}.{frac:018d}".rstrip("0").rstrip(".") if frac else str(whole)


def check_rest_path(path: str) -> str:
    path = path.strip()
    if not path.startswith("/"):
        path = "/" + path
    base = path.split("?", 1)[0]
    if ".." in base or "//" in base or not base.startswith(_REST_PREFIXES):
        raise TestnetError(f"REST path must start with one of {', '.join(_REST_PREFIXES)} and contain no '..'.")
    if base.startswith("/cosmos/tx/") and "/simulate" in base:
        raise TestnetError("Use the broadcast tool for transactions.")
    return path


def check_explorer_path(path: str) -> str:
    path = path.strip()
    if not path.startswith("/"):
        path = "/" + path
    base = path.split("?", 1)[0]
    if ".." in base or "//" in base or not (base.startswith("/api/v2/") or base == "/api"):
        raise TestnetError("Explorer path must start with /api/v2/ (Blockscout v2) or be /api.")
    return path


class TestnetClient:
    __test__ = False  # not a pytest class

    def __init__(self, urls: dict[str, str] | None = None, timeout: float = 20.0) -> None:
        self.urls = urls or endpoints()
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout),
                                             follow_redirects=False, trust_env=False)
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    async def evm(self, method: str, params: list[Any] | None = None) -> Any:
        if method not in EVM_READ_METHODS:
            raise TestnetError(f"{method} is not an allowed read method.")
        return await self._evm(method, params)

    async def _evm(self, method: str, params: list[Any] | None) -> Any:
        resp = await self.client.post(
            self.urls["evm_rpc"],
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []},
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            raise RuntimeError(f"EVM RPC error: {data['error']}")
        return data.get("result")

    async def cosmos_rpc(self, route: str) -> Any:
        resp = await self.client.get(f"{self.urls['cosmos_rpc']}/{route.lstrip('/')}")
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            raise RuntimeError(f"CometBFT RPC error: {data['error']}")
        return data.get("result")

    async def rest(self, path: str) -> Any:
        resp = await self.client.get(self.urls["rest"] + check_rest_path(path))
        resp.raise_for_status()
        return resp.json()

    async def explorer(self, path: str) -> Any:
        resp = await self.client.get(self.urls["explorer"] + check_explorer_path(path))
        resp.raise_for_status()
        return resp.json()

    async def balance(self, address: str) -> dict[str, Any]:
        hex_addr = to_hex_address(address)
        raw = await self.evm("eth_getBalance", [hex_addr, "latest"])
        wei = int(raw, 16)
        return {"address": hex_addr, "denom": TESTNET_DENOM, "balance_wei": str(wei),
                "balance_theo": format_theo(wei), "block": "latest"}

    async def status(self) -> dict[str, Any]:
        """One health report: every service checked on its own, so one outage does not hide the rest."""
        report: dict[str, Any] = {"network": "autheo-testnet", "expected_chain_id": TESTNET_CHAIN_ID,
                                  "endpoints": dict(self.urls)}

        async def probe(name: str, coro: Any) -> Any:
            try:
                return await coro
            except Exception as exc:  # report, never raise, so the other probes still run
                report.setdefault("errors", {})[name] = f"{type(exc).__name__}: {exc}"
                return None

        chain = await probe("evm_chain_id", self._evm("eth_chainId", []))
        if chain is not None:
            report["evm_chain_id"] = int(chain, 16)
            report["chain_id_matches"] = int(chain, 16) == TESTNET_CHAIN_ID
        block = await probe("evm_block_number", self._evm("eth_blockNumber", []))
        if block is not None:
            report["evm_block_number"] = int(block, 16)
        gas = await probe("evm_gas_price", self._evm("eth_gasPrice", []))
        if gas is not None:
            report["gas_price_wei"] = int(gas, 16)
        sync = await probe("evm_syncing", self._evm("eth_syncing", []))
        report["evm_syncing"] = sync

        st = await probe("cosmos_status", self.cosmos_rpc("status"))
        if isinstance(st, dict):
            ni, si = st.get("node_info", {}), st.get("sync_info", {})
            report["cosmos"] = {"network": ni.get("network"), "moniker": ni.get("moniker"),
                                "latest_block_height": int(si.get("latest_block_height", 0)),
                                "latest_block_time": si.get("latest_block_time"),
                                "catching_up": si.get("catching_up")}
            report["cosmos_chain_id_matches"] = ni.get("network") == TESTNET_COSMOS_CHAIN_ID
        info = await probe("rest_node_info", self.rest("/cosmos/base/tendermint/v1beta1/node_info"))
        if isinstance(info, dict):
            app = info.get("application_version", {})
            report["app"] = {"name": app.get("app_name"), "version": app.get("version"),
                             "git_commit": app.get("git_commit"), "cosmos_sdk": app.get("cosmos_sdk_version")}
        pool = await probe("staking_pool", self.rest("/cosmos/staking/v1beta1/pool"))
        if isinstance(pool, dict):
            report["bonded_tokens"] = pool.get("pool", {}).get("bonded_tokens")
        stats = await probe("explorer_stats", self.explorer("/api/v2/stats"))
        if isinstance(stats, dict):
            report["explorer"] = {k: stats.get(k) for k in
                                  ("total_blocks", "total_transactions", "total_addresses",
                                   "transactions_today", "average_block_time")}
        try:
            r = await self.client.head(self.urls["faucet"])
            report["faucet"] = {"url": self.urls["faucet"], "http_status": r.status_code}
        except Exception as exc:
            report.setdefault("errors", {})["faucet"] = f"{type(exc).__name__}: {exc}"
        report["healthy"] = bool(report.get("chain_id_matches") and report.get("cosmos_chain_id_matches")
                                 and report.get("evm_syncing") is False
                                 and report.get("cosmos", {}).get("catching_up") is False)
        return report

    # ---- writes: relay an already-signed transaction, nothing else -----------------------------

    @staticmethod
    def check_raw_evm_tx(raw_tx: str) -> str:
        raw_tx = raw_tx.strip()
        if not _HEX_DATA.match(raw_tx):
            raise TestnetError("raw_tx must be 0x-prefixed hex of a signed transaction.")
        if len(raw_tx) > 2 + 2 * 128 * 1024:
            raise TestnetError("raw_tx is larger than 128 KiB.")
        return raw_tx

    async def send_raw_evm_tx(self, raw_tx: str) -> str:
        raw_tx = self.check_raw_evm_tx(raw_tx)
        chain = int(await self._evm("eth_chainId", []), 16)
        if chain != TESTNET_CHAIN_ID:
            raise TestnetError(f"Endpoint reports chain id {chain}, not {TESTNET_CHAIN_ID}; refusing to send.")
        return await self._evm("eth_sendRawTransaction", [raw_tx])

    @staticmethod
    def check_cosmos_tx_bytes(tx_bytes_b64: str) -> str:
        tx_bytes_b64 = tx_bytes_b64.strip()
        if not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", tx_bytes_b64) or len(tx_bytes_b64) > 175_000:
            raise TestnetError("tx_bytes must be base64 of a signed, serialized Cosmos tx (at most 128 KiB).")
        return tx_bytes_b64

    async def broadcast_cosmos_tx(self, tx_bytes_b64: str) -> Any:
        tx_bytes_b64 = self.check_cosmos_tx_bytes(tx_bytes_b64)
        st = await self.cosmos_rpc("status")
        if st.get("node_info", {}).get("network") != TESTNET_COSMOS_CHAIN_ID:
            raise TestnetError("Endpoint is not the Autheo testnet; refusing to broadcast.")
        resp = await self.client.post(
            self.urls["rest"] + "/cosmos/tx/v1beta1/txs",
            json={"tx_bytes": tx_bytes_b64, "mode": "BROADCAST_MODE_SYNC"},
        )
        resp.raise_for_status()
        return resp.json()

    def tx_url(self, tx_hash: str) -> str:
        return f"{self.urls['explorer']}/tx/{quote(tx_hash)}"
