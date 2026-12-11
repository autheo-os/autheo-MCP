"""Autheo testnet client: guards, address handling, and mocked network behaviour."""
from __future__ import annotations

import httpx
import pytest
import respx

from autheo_mcp.services import testnet as tn


def make() -> tn.TestnetClient:
    return tn.TestnetClient(urls=dict(tn.DEFAULTS))


def test_hex_address_passthrough_and_lowercase() -> None:
    assert tn.to_hex_address("0xB692755BAB064d32efB10F6853039861A3225e43") == \
        "0xb692755bab064d32efb10f6853039861a3225e43"


def _bech32_encode(hrp: str, data: bytes) -> str:
    charset = tn._BECH32_CHARS
    acc = bits = 0
    vals = []
    for b in data:
        acc = (acc << 8) | b
        bits += 8
        while bits >= 5:
            bits -= 5
            vals.append((acc >> bits) & 31)
    if bits:
        vals.append((acc << (5 - bits)) & 31)
    gens = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)

    def polymod(v: list[int]) -> int:
        chk = 1
        for x in v:
            top = chk >> 25
            chk = (chk & 0x1FFFFFF) << 5 ^ x
            for i in range(5):
                chk ^= gens[i] if (top >> i) & 1 else 0
        return chk

    exp = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    mod = polymod(exp + vals + [0] * 6) ^ 1
    vals += [(mod >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(charset[v] for v in vals)


def test_bech32_roundtrip_and_prefix_check() -> None:
    raw = bytes(range(20))
    assert tn.to_hex_address(_bech32_encode("tautheo", raw)) == "0x" + raw.hex()
    with pytest.raises(tn.TestnetError, match="prefix"):
        tn.to_hex_address(_bech32_encode("cosmos", raw))
    bad = _bech32_encode("tautheo", raw)[:-1] + "q"
    with pytest.raises(tn.TestnetError):
        tn.to_hex_address(bad)
    with pytest.raises(tn.TestnetError):
        tn.to_hex_address("not an address")


def test_format_theo() -> None:
    assert tn.format_theo(0) == "0"
    assert tn.format_theo(10**18) == "1"
    assert tn.format_theo(1_500_000_000_000_000_000) == "1.5"
    assert tn.format_theo(1) == "0.000000000000000001"


@pytest.mark.parametrize("path", ["/cosmos/../x", "/etc/passwd", "/cosmos//x", "/cosmos/tx/v1beta1/simulate"])
def test_rest_path_rejected(path: str) -> None:
    with pytest.raises(tn.TestnetError):
        tn.check_rest_path(path)


def test_rest_path_accepted() -> None:
    assert tn.check_rest_path("cosmos/bank/v1beta1/supply") == "/cosmos/bank/v1beta1/supply"
    assert tn.check_explorer_path("/api/v2/stats") == "/api/v2/stats"
    with pytest.raises(tn.TestnetError):
        tn.check_explorer_path("/admin")


async def test_evm_refuses_write_methods() -> None:
    for m in ("eth_sendRawTransaction", "eth_sendTransaction", "eth_sign", "personal_unlockAccount"):
        with pytest.raises(tn.TestnetError):
            await make().evm(m, [])


@respx.mock
async def test_balance_uses_eth_get_balance() -> None:
    route = respx.post("https://rpc.testnet.autheo.com").mock(
        return_value=httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": hex(2 * 10**18)}))
    out = await make().balance("0x" + "11" * 20)
    assert out["balance_theo"] == "2" and out["denom"] == "aauth"
    assert route.called


@respx.mock
async def test_send_raw_refuses_wrong_chain_and_never_posts() -> None:
    respx.post("https://rpc.testnet.autheo.com").mock(
        return_value=httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": "0x1"}))
    with pytest.raises(tn.TestnetError, match="chain id"):
        await make().send_raw_evm_tx("0x" + "ab" * 10)
    sent = [c for c in respx.calls if b"eth_sendRawTransaction" in c.request.content]
    assert sent == []


@respx.mock
async def test_send_raw_sends_on_testnet() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        if b"eth_chainId" in body:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": hex(tn.TESTNET_CHAIN_ID)})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": "0x" + "cd" * 32})
    respx.post("https://rpc.testnet.autheo.com").mock(side_effect=handler)
    assert await make().send_raw_evm_tx("0x" + "ab" * 10) == "0x" + "cd" * 32


def test_raw_tx_validation() -> None:
    for bad in ("", "abcd", "0xzz", "0x123"):
        with pytest.raises(tn.TestnetError):
            tn.TestnetClient.check_raw_evm_tx(bad)
    with pytest.raises(tn.TestnetError):
        tn.TestnetClient.check_cosmos_tx_bytes("not base64!!")


@respx.mock
async def test_status_reports_partial_outage() -> None:
    respx.post("https://rpc.testnet.autheo.com").mock(side_effect=httpx.ConnectError("down"))
    respx.get(url__regex=r"https://cosmos-rpc\.testnet\.autheo\.com/status").mock(
        return_value=httpx.Response(200, json={"result": {
            "node_info": {"network": "autheo_21270-1", "moniker": "m"},
            "sync_info": {"latest_block_height": "5", "catching_up": False}}}))
    respx.get(url__regex=r"https://rest\.testnet\.autheo\.com/.*").mock(return_value=httpx.Response(501))
    respx.get(url__regex=r"https://evm-explorer\.testnet\.autheo\.com/.*").mock(return_value=httpx.Response(500))
    respx.head("https://faucet.testnet.autheo.com").mock(return_value=httpx.Response(200))
    out = await make().status()
    assert "evm_chain_id" in out["errors"] and out["cosmos"]["latest_block_height"] == 5
    assert out["healthy"] is False
