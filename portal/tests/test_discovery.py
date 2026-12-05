"""Tests for LAN discovery of the Seestar S50.

The scope's DHCP address has changed repeatedly (192.168.0.132 ->
192.168.1.136 -> 192.168.1.137) while three separate files pin it, so recovery
by scanning is the difference between a working app and a page of red
disconnected banners.
"""

import ipaddress
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest  # noqa: E402

from clients.discovery import (  # noqa: E402
    DiscoveredScope,
    _candidate_hosts,
    _verify_seestar,
    candidate_networks,
    find_seestar,
)


# --- network selection ---


def test_known_ip_supplies_its_slash_24():
    """A changed lease is still in the same subnet, so that is the first place
    to look — this is the whole reason find_seestar takes known_ip."""
    nets = candidate_networks("192.168.1.136")
    assert ipaddress.ip_network("192.168.1.0/24") in nets


def test_seestar_subnet_env_takes_priority():
    with patch.dict("os.environ", {"SEESTAR_SUBNET": "10.7.7.0/24"}):
        nets = candidate_networks("192.168.1.136")
    assert str(nets[0]) == "10.7.7.0/24"


def test_invalid_subnet_env_is_ignored_not_fatal():
    with patch.dict("os.environ", {"SEESTAR_SUBNET": "not-a-cidr"}):
        nets = candidate_networks("192.168.1.136")
    assert ipaddress.ip_network("192.168.1.0/24") in nets


def test_docker_bridges_are_never_swept():
    """172.17-172.20 are container networks; the scope is never there and
    sweeping them wastes seconds."""
    for bad in ("172.17.0.0/16", "172.18.0.0/16", "172.19.0.0/16"):
        assert ipaddress.ip_network(bad) not in candidate_networks(None)


def test_garbage_known_ip_does_not_crash():
    assert all(isinstance(n, ipaddress.IPv4Network) for n in candidate_networks("seestar.local"))


# --- candidate ordering ---


def test_arp_active_hosts_are_probed_first():
    net = ipaddress.ip_network("192.168.1.0/24")
    arp = "IP address       HW type     Flags       HW address            Mask     Device\n"
    arp += "192.168.1.200    0x1         0x2         aa:bb:cc:dd:ee:ff     *        eth0\n"
    handle = MagicMock()
    handle.readlines.return_value = arp.splitlines(keepends=True)
    handle.__enter__.return_value = handle  # open() is used as a context manager
    with patch("builtins.open", return_value=handle):
        hosts = _candidate_hosts(net)
    assert hosts[0] == "192.168.1.200"
    assert len(hosts) == 254


# --- identification ---


def _resp(payload, status=200):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload
    return r


def test_verify_accepts_a_seestar_by_device_name():
    with patch(
        "clients.discovery.requests.get",
        side_effect=[
            _resp({"Value": "Seestar s50.jmm2020ai.com Telescope"}),
            _resp({"Value": {"ManufacturerVersion": "1.3.4"}}),
        ],
    ):
        found = _verify_seestar("192.168.1.137", 32323)
    assert isinstance(found, DiscoveredScope)
    assert found.ip == "192.168.1.137"
    assert found.alpaca_version == "1.3.4"
    assert "Seestar" in found.label


def test_verify_rejects_other_alpaca_servers():
    """The seestar_alp bridge also speaks ALPACA. Matching any ALPACA responder
    would point the portal at itself."""
    with patch(
        "clients.discovery.requests.get",
        return_value=_resp({"Value": "Alpaca Sample Rotator Telescope"}),
    ):
        assert _verify_seestar("172.18.0.5", 5555) is None


def test_verify_returns_none_on_http_error():
    with patch("clients.discovery.requests.get", return_value=_resp({}, status=404)):
        assert _verify_seestar("192.168.1.9", 32323) is None


def test_verify_survives_a_non_json_body():
    """The scope returns a bare text body for unsupported routes; that must not
    raise out of discovery."""
    r = MagicMock()
    r.status_code = 200
    r.json.side_effect = ValueError("Expecting value: line 1 column 1")
    with patch("clients.discovery.requests.get", return_value=r):
        assert _verify_seestar("192.168.1.9", 32323) is None


# --- sweep behaviour ---


def test_find_seestar_returns_first_verifier_and_stops():
    """One live match should end the scan, not sweep all 254 addresses."""
    net = ipaddress.ip_network("192.168.1.0/24")
    scope = DiscoveredScope("192.168.1.137", 32323, "Seestar S50 Telescope", "1.3.4")
    with (
        patch("clients.discovery.candidate_networks", return_value=[net]),
        patch("clients.discovery._candidate_hosts", return_value=[f"192.168.1.{i}" for i in range(1, 200)]),
        patch("clients.discovery._port_open", side_effect=lambda h, p: h.endswith(".137")),
        patch("clients.discovery._verify_seestar", return_value=scope) as verify,
    ):
        found = find_seestar("192.168.1.136")
    assert found is scope
    # Only the single open port gets the (slower) HTTP verification.
    assert verify.call_count == 1


def test_find_seestar_none_when_nothing_answers():
    net = ipaddress.ip_network("192.168.1.0/24")
    with (
        patch("clients.discovery.candidate_networks", return_value=[net]),
        patch("clients.discovery._candidate_hosts", return_value=[f"192.168.1.{i}" for i in range(1, 70)]),
        patch("clients.discovery._port_open", return_value=False),
        patch("clients.discovery._verify_seestar") as verify,
    ):
        assert find_seestar("192.168.1.136") is None
    verify.assert_not_called()


def test_find_seestar_without_networks_is_not_a_crash():
    with patch("clients.discovery.candidate_networks", return_value=[]):
        assert find_seestar(None) is None


@pytest.mark.parametrize("bad", ["", None, "not-an-ip"])
def test_find_seestar_tolerates_missing_configured_ip(bad):
    net = ipaddress.ip_network("192.168.1.0/24")
    with (
        patch("clients.discovery.candidate_networks", return_value=[net]),
        patch("clients.discovery._candidate_hosts", return_value=["192.168.1.5"]),
        patch("clients.discovery._port_open", return_value=False),
    ):
        assert find_seestar(bad) is None
