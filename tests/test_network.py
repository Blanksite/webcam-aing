"""Tests for LAN IP detection and Windows ipconfig parsing."""

from __future__ import annotations

from webcam_aing.network import list_lan_interfaces, parse_windows_ipconfig


SAMPLE_IPCONFIG = """
Windows IP Configuration


Ethernet adapter vEthernet (WSL (Hyper-V firewall)):

   Connection-specific DNS Suffix  . :
   Link-local IPv6 Address . . . . . : fe80::1
   IPv4 Address. . . . . . . . . . . : 172.24.112.1
   Subnet Mask . . . . . . . . . . . : 255.255.240.0
   Default Gateway . . . . . . . . . :

Wireless LAN adapter Wi-Fi:

   Connection-specific DNS Suffix  . : home
   IPv4 Address. . . . . . . . . . . : 192.168.1.23
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : 192.168.1.1

Wireless LAN adapter Local Area Connection* 10:

   IPv4 Address. . . . . . . . . . . : 192.168.137.1
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . :
"""


def test_parse_windows_ipconfig() -> None:
    parsed = parse_windows_ipconfig(SAMPLE_IPCONFIG)
    assert ("172.24.112.1", "vEthernet (WSL (Hyper-V firewall))") in parsed
    assert ("192.168.1.23", "Wi-Fi") in parsed
    assert ("192.168.137.1", "Local Area Connection* 10") in parsed
    # Subnet masks and gateways must not be returned
    ips = [ip for ip, _ in parsed]
    assert "255.255.255.0" not in ips
    assert "192.168.1.1" not in ips


def test_list_lan_interfaces_returns_non_empty() -> None:
    interfaces = list_lan_interfaces()
    assert len(interfaces) >= 1
    assert all(iface.ip for iface in interfaces)
