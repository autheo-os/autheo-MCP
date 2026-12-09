"""The MCP has no PQC code; resources must not claim it."""

from __future__ import annotations

from autheo_mcp.resources import documentation, network


def test_network_metadata_does_not_claim_pqc_identity() -> None:
    identity = network.get_network_metadata()["identity"]
    assert identity["pqc_identity"] is False
    assert identity["pqc_identity_status"].startswith("planned")
    assert network.get_capabilities()["pqc_identity"] is False
    assert "Post-quantum identity: False" in network._format_network(
        network.get_network_metadata()
    )


def test_documentation_marks_pqc_as_planned() -> None:
    text = open(documentation.__file__, encoding="utf-8").read()
    assert "Post-quantum identity infrastructure" not in text
    assert "includes post-quantum identity" not in text
