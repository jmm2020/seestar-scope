"""Find the Seestar S50 on the LAN without hardcoding its IP.

Why this exists
---------------
The S50 takes a DHCP lease like any other client, and its address has already
changed under us twice (192.168.0.132 -> 192.168.1.136 -> 192.168.1.137). Each
move meant editing three separate files, because the address is read from
``.env`` by the backend, from ``portal/config.toml`` by the Streamlit UI, and
from ``alp-config/config.toml`` by the seestar_alp bridge. Miss one and the
portal half-works: the UI shows telemetry while the bridge cannot stream, or the
reverse.

Why not the standard mechanisms
-------------------------------
Verified against a live S50 on ALPACA 1.3.4 on 2026-12-05:

- **ALPACA UDP discovery** (ASCOM standard, broadcast ``{"Action":"Ready",
  "Version":1}`` to port 32227): the scope does not implement it. Zero replies.
- **Seestar UDP channels** 4700 / 4701 / 4720: silent when listened to passively
  from the LAN. The PiStatus traffic does not reach a promiscuous listener here.
- **mDNS** (``seestar.local``): does not resolve, and there is no avahi on the
  workstation.
- **The Cloudflare hostname** the scope embeds in its own device name
  (``s50.jmm2020ai.com``) resolves to Cloudflare edge addresses and returns 404
  for the ALPACA API, because the tunnel only proxies its HTTPS port. It is not
  a LAN path.

What does work
--------------
A TCP sweep of the local /24 for port 32323, then confirming the responder is
actually a Seestar rather than some other ALPACA server. Only the scope answers
32323 on this network, and it identifies itself:

    GET /api/v1/telescope/0/name
    -> "Seestar s50.jmm2020ai.com Telescope"

So "is a Seestar" is a reliable filter: the device names all carry the
``Seestar`` prefix, which the stock seestar_alp sample devices do not.
"""

import ipaddress
import json
import logging
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

import requests

logger = logging.getLogger(__name__)

ALPACA_PORT = 32323

# Per-host budgets. A closed port on a live host refuses instantly; the timeout
# only matters for hosts that do not answer at all, so it mainly bounds how long
# a sweep waits on dead addresses.
_CONNECT_TIMEOUT_S = 0.4
_VERIFY_TIMEOUT_S = 1.5
_MAX_WORKERS = 64


@dataclass
class DiscoveredScope:
    ip: str
    port: int
    telescope_name: str
    alpaca_version: str
    # The address the app was configured with, filled in by the caller when
    # discovery overrides it, so the UI can report the mismatch.
    configured_ip: Optional[str] = None

    @property
    def label(self) -> str:
        return f"{self.telescope_name} @ {self.ip}:{self.port} (ALPACA {self.alpaca_version})"


def _networks_from_proc() -> list[ipaddress.IPv4Network]:
    """Routed /24s from /proc/net/route, when readable (works on the host)."""
    nets: list[ipaddress.IPv4Network] = []
    try:
        with open("/proc/net/route") as fh:
            rows = fh.readlines()[1:]
    except OSError:
        return nets
    for row in rows:
        parts = row.split()
        if len(parts) < 4 or parts[0] == "lo":
            continue
        try:
            dest = ipaddress.IPv4Address(int(parts[1], 16))
            mask = ipaddress.IPv4Address(int(parts[2], 16))
            net = ipaddress.ip_network(f"{dest}/{mask}", strict=False)
        except (ValueError, TypeError):
            continue
        if net.num_addresses <= 1024:
            nets.append(net)
    return nets


def candidate_networks(known_ip: Optional[str] = None) -> list[ipaddress.IPv4Network]:
    """Networks worth sweeping, in priority order.

    Inside the UI container the routing table belongs to the docker bridge, so
    it never mentions the LAN. The configured scope address is the reliable
    hint: when a DHCP lease changes it changes *within* the same /24, which is
    exactly the failure this module exists to survive.
    """
    nets: list[ipaddress.IPv4Network] = []

    for raw in (os.environ.get("SEESTAR_SUBNET", ""), ):
        if raw.strip():
            try:
                nets.append(ipaddress.ip_network(raw.strip(), strict=False))
            except ValueError:
                logger.warning("SEESTAR_SUBNET=%r is not a valid CIDR", raw)

    if known_ip:
        try:
            nets.append(ipaddress.ip_network(f"{known_ip}/24", strict=False))
        except ValueError:
            logger.debug("configured scope IP %r is not an IPv4 address", known_ip)

    nets.extend(_networks_from_proc())

    unique: list[ipaddress.IPv4Network] = []
    seen: set[str] = set()
    for n in nets:
        if n.is_loopback or str(n.network_address).startswith("172.1"):
            continue
        if str(n) not in seen:
            seen.add(str(n))
            unique.append(n)
    return unique


def _candidate_hosts(network: ipaddress.IPv4Network) -> list[str]:
    """ARP-active hosts first, then the rest of the /24 as fallback.

    /proc/net/arp is namespaced, so in the container it mostly holds docker
    bridge neighbours — harmless, it just means the fallback ordering does the
    work there.
    """
    known: set[str] = set()
    try:
        with open("/proc/net/arp") as fh:
            for line in fh.readlines()[1:]:
                addr = line.split()[0]
                try:
                    if ipaddress.ip_address(addr) in network:
                        known.add(addr)
                except (ValueError, IndexError):
                    continue
    except OSError:
        pass

    all_hosts = [str(h) for h in network.hosts()]
    ordered = sorted(known, key=lambda a: int(a.rsplit(".", 1)[1]))
    ordered += [h for h in all_hosts if h not in known]
    return ordered


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=_CONNECT_TIMEOUT_S):
            return True
    except OSError:
        return False


def _verify_seestar(host: str, port: int) -> Optional[DiscoveredScope]:
    """Confirm an ALPACA responder is a Seestar, by its device name."""
    base = f"http://{host}:{port}"
    try:
        resp = requests.get(
            f"{base}/api/v1/telescope/0/name",
            params={"ClientID": 1, "ClientTransactionID": 1},
            timeout=_VERIFY_TIMEOUT_S,
        )
        if resp.status_code != 200:
            return None
        name = str(resp.json().get("Value", ""))
        if "seestar" not in name.lower():
            logger.debug("%s answered %d but is not a Seestar (%r)", host, port, name)
            return None

        version = "unknown"
        try:
            desc = requests.get(
                f"{base}/management/v1/description",
                params={"ClientID": 1, "ClientTransactionID": 2},
                timeout=_VERIFY_TIMEOUT_S,
            ).json()
            version = str(desc.get("Value", {}).get("ManufacturerVersion", "unknown"))
        except Exception:
            pass
        return DiscoveredScope(ip=host, port=port, telescope_name=name, alpaca_version=version)
    except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
        logger.debug("verify %s:%d failed: %s", host, port, exc)
        return None


def find_seestar(
    known_ip: Optional[str] = None,
    port: int = ALPACA_PORT,
    networks: Optional[list[ipaddress.IPv4Network]] = None,
) -> Optional[DiscoveredScope]:
    """Sweep the LAN for a Seestar ALPACA server.

    `known_ip` is the currently configured scope address; its /24 becomes the
    first network tried, which is what covers a DHCP lease change. Returns the
    first host that answers on `port` and names itself a Seestar, or None.
    A /24 completes in roughly 2-4 seconds.
    """
    nets = networks if networks is not None else candidate_networks(known_ip)
    if not nets:
        logger.warning("scope discovery: no candidate networks to sweep")
        return None

    candidates: list[str] = []
    for net in nets:
        if net.num_addresses > 1024:
            logger.info("skipping oversized network %s", net)
            continue
        candidates.extend(_candidate_hosts(net))

    # De-duplicate while preserving order (ARP-active first).
    seen: set[str] = set()
    ordered = [h for h in candidates if not (h in seen or seen.add(h))]
    logger.info("scope discovery: probing %d hosts on port %d", len(ordered), port)

    # Probe in chunks so we can stop as soon as one host verifies, instead of
    # scanning the whole /24 after we already found the scope.
    for start in range(0, len(ordered), _MAX_WORKERS):
        batch = ordered[start : start + _MAX_WORKERS]
        with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as pool:
            open_hosts = [
                host
                for host, is_open in zip(batch, pool.map(lambda h: _port_open(h, port), batch))
                if is_open
            ]
        for host in open_hosts:
            found = _verify_seestar(host, port)
            if found:
                logger.info("scope discovered: %s", found.label)
                return found
    return None
