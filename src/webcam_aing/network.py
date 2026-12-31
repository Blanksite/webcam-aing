"""Local LAN IPv4 detection utilities for Windows and cross-platform fallback."""

from __future__ import annotations

import ipaddress
import platform
import re
import socket
import subprocess
from dataclasses import asdict, dataclass

_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")

_VIRTUAL_KEYWORDS = (
    "vethernet",
    "wsl",
    "hyper-v",
    "virtualbox",
    "vmware",
    "docker",
    "tailscale",
    "zerotier",
    "wireguard",
    "hamachi",
    "loopback",
    "bluetooth",
    "npcap",
    "vpn",
    "radmin",
)

_WIFI_KEYWORDS = (
    "wi-fi",
    "wifi",
    "wireless",
    "wlan",
    "hotspot",
    "local area connection*",
)


@dataclass(frozen=True)
class NetworkInterface:
    """Represents a candidate local IPv4 address for phone pairing."""

    ip: str
    name: str
    is_primary: bool = False
    is_virtual: bool = False

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _is_usable_lan_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip.version != 4:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    return True


def get_primary_outbound_ip() -> str | None:
    """Ask the OS routing table which local IPv4 reaches external networks."""
    for target in (("1.1.1.1", 80), ("8.8.8.8", 80), ("192.168.1.1", 80)):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(0.2)
            sock.connect(target)
            ip = sock.getsockname()[0]
            if _is_usable_lan_ip(ip):
                return ip
        except OSError:
            continue
        finally:
            sock.close()
    return None


def _is_virtual_adapter_name(name: str) -> bool:
    lowered = name.lower()
    return any(keyword in lowered for keyword in _VIRTUAL_KEYWORDS)


def _is_wifi_adapter_name(name: str) -> bool:
    lowered = name.lower()
    return any(keyword in lowered for keyword in _WIFI_KEYWORDS)


def parse_windows_ipconfig(output: str) -> list[tuple[str, str]]:
    """Extract (ip, adapter_name) pairs from Windows `ipconfig` output."""
    results: list[tuple[str, str]] = []
    current_adapter = "Network Adapter"

    for raw_line in output.splitlines():
        line = raw_line.rstrip()
        if not line:
            continue

        # Top-level adapter header (no leading spaces, ends with ':')
        if not line[0].isspace() and line.endswith(":"):
            header = line[:-1].strip()
            # Shorten verbose Windows prefix for clean UI display
            for prefix in (
                "Wireless LAN adapter ",
                "Ethernet adapter ",
                "Unknown adapter ",
            ):
                if header.startswith(prefix):
                    header = header[len(prefix) :]
                    break
            current_adapter = header or "Network Adapter"
            continue

        lowered = line.lower()
        # Match IPv4 Address lines (English/Indonesian Windows) and skip Subnet Mask / Gateway
        if "ipv4" in lowered or ("ip address" in lowered and "gateway" not in lowered):
            match = _IPV4_RE.search(line)
            if match:
                ip = match.group(1)
                if _is_usable_lan_ip(ip):
                    results.append((ip, current_adapter))

    return results


def _collect_windows_adapters() -> list[tuple[str, str]]:
    if platform.system().lower() != "windows":
        return []
    try:
        proc = subprocess.run(
            ["ipconfig"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return parse_windows_ipconfig(proc.stdout)
    except (OSError, subprocess.SubprocessError):
        pass
    return []


def _collect_socket_ips() -> list[str]:
    ips: list[str] = []
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        for info in infos:
            ip = info[4][0]
            if _is_usable_lan_ip(ip) and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def _interface_sort_key(iface: NetworkInterface) -> tuple[int, int, int, str]:
    """Sort best Wi-Fi / LAN interface first, virtual adapters last."""
    primary_rank = 0 if (iface.is_primary and not iface.is_virtual) else 1
    virtual_rank = 1 if iface.is_virtual else 0
    wifi_rank = 0 if _is_wifi_adapter_name(iface.name) else 1
    # Prefer standard RFC1918 192.168.x.x / 10.x.x.x over 172.x.x.x virtual subnets
    private_rank = 0 if iface.ip.startswith(("192.168.", "10.")) else 1
    return (virtual_rank, primary_rank, wifi_rank + private_rank, iface.ip)


def list_lan_interfaces() -> list[NetworkInterface]:
    """Return all candidate IPv4 LAN interfaces ordered by best match for phone pairing."""
    primary_ip = get_primary_outbound_ip()
    seen: dict[str, str] = {}

    for ip, adapter_name in _collect_windows_adapters():
        if ip not in seen:
            seen[ip] = adapter_name

    for ip in _collect_socket_ips():
        if ip not in seen:
            seen[ip] = "LAN Interface"

    if primary_ip and primary_ip not in seen:
        seen[primary_ip] = "Primary LAN"

    interfaces = [
        NetworkInterface(
            ip=ip,
            name=name,
            is_primary=(ip == primary_ip),
            is_virtual=_is_virtual_adapter_name(name),
        )
        for ip, name in seen.items()
    ]

    interfaces.sort(key=_interface_sort_key)

    if not interfaces:
        interfaces.append(
            NetworkInterface(
                ip="127.0.0.1",
                name="Localhost (Tidak ada Wi-Fi/LAN terdeteksi)",
                is_primary=True,
                is_virtual=True,
            )
        )

    return interfaces
