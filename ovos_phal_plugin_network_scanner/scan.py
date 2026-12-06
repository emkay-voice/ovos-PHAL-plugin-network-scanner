"""Finding what is on the local network - without root, without the internet.

Two techniques that catch different devices:

* mDNS/Bonjour (``zeroconf``): devices that announce themselves - TVs,
  printers, speakers, phones - give a clean name of their own.
* A ping sweep, then the system's own neighbour (ARP) table: almost anything
  with an address answers one or the other, and the table gives its MAC
  address. The MAC's first half names the maker, looked up in the offline
  IEEE list that ``mac-vendor-lookup`` ships with.

Pinging with the system's ``ping`` and reading the neighbour table are both
ordinary user rights. Both protocols stop at the router, so only the local
network is ever seen - that is how they work, not a rule made here.

Everything that runs a program or touches the network is a small function of
its own, so the parsing and merging can be tested without a network.
"""
from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Optional

PING_TIMEOUT = 1          # seconds per ping
PING_WORKERS = 64
MDNS_SECONDS = 4
#: A sweep never covers more than this many addresses: a /24. A bigger network
#: is swept around this device's own address.
MAX_PREFIX = 24
#: Neighbour table states that mean "answered just now". Not DELAY: an old
#: entry goes to DELAY the moment something is sent to it, answer or not.
FRESH_STATES = ("REACHABLE",)


# ---- this device's network ---------------------------------------------------------

def _run(args: list[str], timeout: float = 5) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def parse_ip_addr(text: str) -> list[tuple[str, str, int]]:
    """``ip -o -4 addr show`` -> [(interface, address, prefix)], loopback left out."""
    found = []
    for line in text.splitlines():
        m = re.search(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)", line)
        if m and not m.group(2).startswith("127."):
            found.append((m.group(1), m.group(2), int(m.group(3))))
    return found


def parse_default_route(text: str) -> tuple[Optional[str], Optional[str]]:
    """``ip route show default`` -> (gateway, interface)."""
    m = re.search(r"default via (\d+\.\d+\.\d+\.\d+) dev (\S+)", text)
    return (m.group(1), m.group(2)) if m else (None, None)


def local_network() -> dict:
    """This device's address on the local network, its prefix and the router.

    The interface that holds the default route is the local network; a VPN
    (Tailscale, WireGuard) with a /32 is never mistaken for it.
    """
    gateway, iface = parse_default_route(_run(["ip", "route", "show", "default"]))
    addrs = parse_ip_addr(_run(["ip", "-o", "-4", "addr", "show"]))
    pick = next((a for a in addrs if a[0] == iface), None)
    if pick is None:
        pick = next((a for a in addrs if a[2] < 32), None)
    if pick is None:
        return {"ip": None, "prefix": None, "gateway": gateway, "interface": iface}
    return {"ip": pick[1], "prefix": pick[2], "gateway": gateway, "interface": pick[0]}


def sweep_addresses(ip: str, prefix: int) -> list[str]:
    """The addresses to ping: the network, at most a /24, without this device."""
    net = ipaddress.ip_network(f"{ip}/{max(prefix, MAX_PREFIX)}", strict=False)
    return [str(h) for h in net.hosts() if str(h) != ip]


# ---- ping and the neighbour table ------------------------------------------------------

#: Seconds to wait for ARP answers after poking. An address the table already
#: knows (STALE) is only asked again after the kernel's 5-second delay.
ARP_WAIT = 6.5
_ping_works: Optional[bool] = None


def _ping(ip: str, timeout: int = PING_TIMEOUT) -> bool:
    try:
        return subprocess.run(["ping", "-c", "1", "-W", str(timeout), "-n", ip],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=timeout + 2).returncode == 0
    except Exception:
        return False


def ping_works() -> bool:
    """Not every system lets an ordinary user ping (some containers don't)."""
    global _ping_works
    if _ping_works is None:
        _ping_works = _ping("127.0.0.1")
    return _ping_works


def poke(ip: str):
    """An empty UDP packet to the discard port. Nothing needs to answer it: to
    send it at all, the kernel first asks the network "who has this address?"
    (ARP), and every device answers that - even one that ignores pings. No
    special rights needed."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setblocking(False)
            s.sendto(b"", (ip, 9))
    except OSError:
        pass


def answered_arp(ips: Iterable[str], wait: float = ARP_WAIT) -> set[str]:
    """Pokes the addresses, waits, and returns those whose MAC answered just now."""
    ips = list(ips)
    for ip in ips:
        poke(ip)
    time.sleep(wait)
    table = neighbours()
    return {ip for ip in ips if table.get(ip, ("", ""))[1] in FRESH_STATES}


def ping(ip: str, timeout: int = PING_TIMEOUT) -> bool:
    if ping_works():
        return _ping(ip, timeout)
    return bool(answered_arp([ip]))


def ping_many(ips: Iterable[str]) -> set[str]:
    """Which of the addresses answer - a whole /24 in a few seconds, not minutes.

    With ping: pinged in parallel; even a device that ignores pings answers
    the ARP question the ping starts, and shows up in the neighbour table.
    Without: every address is poked (see poke) and the table read after.
    """
    ips = list(ips)
    if not ips:
        return set()
    if not ping_works():
        return answered_arp(ips)
    with ThreadPoolExecutor(max_workers=min(PING_WORKERS, len(ips))) as pool:
        return {ip for ip, ok in zip(ips, pool.map(_ping, ips)) if ok}


def parse_ip_neigh(text: str) -> dict[str, tuple[str, str]]:
    """``ip neigh`` -> {ip: (MAC, state)}; entries without a MAC (FAILED) left out."""
    found = {}
    pattern = re.compile(r"^(\d+\.\d+\.\d+\.\d+)\s+dev\s+\S+\s+lladdr\s+([0-9a-fA-F:]{17})(?:\s+\S+)*?\s+([A-Z]+)\s*$")
    for line in text.splitlines():
        m = pattern.match(line.strip())
        if m:
            found[m.group(1)] = (m.group(2).upper(), m.group(3))
    return found


def parse_proc_net_arp(text: str) -> dict[str, tuple[str, str]]:
    """/proc/net/arp -> {ip: (MAC, state)}, for when ``ip`` is missing.

    It has no states as such; a complete entry (flag 0x2) counts as STALE,
    so it is a known address but not proof of an answer just now.
    """
    found = {}
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4 and parts[3] != "00:00:00:00:00:00" and parts[2] != "0x0":
            found[parts[0]] = (parts[3].upper(), "STALE")
    return found


def neighbours() -> dict[str, tuple[str, str]]:
    found = parse_ip_neigh(_run(["ip", "neigh"]))
    if found:
        return found
    try:
        with open("/proc/net/arp") as f:
            return parse_proc_net_arp(f.read())
    except OSError:
        return {}


def reverse_dns(ip: str) -> Optional[str]:
    """The router's name for the address, if it has one (it often hasn't)."""
    try:
        name = socket.gethostbyaddr(ip)[0].rstrip(".")
    except Exception:
        return None
    # "_gateway" and the like are systemd-resolved's own made-up names, not the device's
    return None if name == ip or name.startswith("_") else name


# ---- makers ----------------------------------------------------------------------------

_lookup = None


def vendor_for_mac(mac: str) -> Optional[str]:
    """The maker of the MAC's first half, from the bundled IEEE list - never fetched.

    Phones and tablets usually use a random MAC per network for privacy; those
    have no maker, and that is how it should be.
    """
    global _lookup
    if not mac or is_random_mac(mac):
        return None
    try:
        if _lookup is None:
            from mac_vendor_lookup import BaseMacLookup, MacLookup
            if not BaseMacLookup().find_vendors_list():
                _lookup = False               # without the list we'd download it: don't
            else:
                _lookup = MacLookup()
        return _lookup.lookup(mac) if _lookup else None
    except Exception:
        return None


def is_random_mac(mac: str) -> bool:
    try:
        return bool(int(mac[1], 16) & 0x2)
    except (ValueError, IndexError):
        return False


# ---- mDNS ------------------------------------------------------------------------------

def clean_mdns_name(raw: str, service_type: str) -> str:
    """'Stuen._googlecast._tcp.local.' -> 'Stuen'."""
    if raw.endswith(service_type):
        raw = raw[: -len(service_type)]
    return raw.rstrip(".")


#: What a device is, from the services it announces - so "is the printer on the
#: network?" finds the HP LaserJet that never calls itself a printer.
KINDS = {
    "printer": ("_ipp._tcp", "_ipps._tcp", "_printer._tcp", "_pdl-datastream._tcp", "_uscan._tcp", "_scanner._tcp"),
    "tv": ("_googlecast._tcp", "_androidtvremote._tcp", "_androidtvremote2._tcp", "_airplay._tcp"),
    "speaker": ("_raop._tcp", "_spotify-connect._tcp", "_sonos._tcp", "_googlecast._tcp"),
    "computer": ("_workstation._tcp", "_smb._tcp", "_sftp-ssh._tcp", "_ssh._tcp", "_rfb._tcp", "_adisk._tcp"),
    "phone": ("_companion-link._tcp", "_apple-mobdev2._tcp"),
}


def kinds_of(service_types) -> list[str]:
    found = set()
    for t in service_types:
        t = t.rstrip(".").removesuffix(".local")
        found |= {k for k, types in KINDS.items() if t in types}
    return sorted(found)


def merge_mdns(raw_entries: list[dict]) -> dict[str, dict]:
    """Raw mDNS answers -> {ip: {"names": [...], "kinds": [...]}}.

    One device announces several services, often under the same name
    (AirPlay, Spotify Connect ...) and sometimes under different ones. Every
    name is kept, in a stable order - the shortest first, as it is usually
    the one people use.
    """
    names: dict[str, set[str]] = {}
    types: dict[str, set[str]] = {}
    for e in raw_entries:
        name = clean_mdns_name(e["name"], e["type"])
        for addr in e.get("addresses", []):
            try:
                if ipaddress.ip_address(addr).version != 4:
                    continue
            except ValueError:
                continue
            names.setdefault(addr, set()).add(name)
            types.setdefault(addr, set()).add(e["type"])
    return {ip: {"names": sorted(n, key=lambda s: (len(s), s.lower())), "kinds": kinds_of(types[ip])}
            for ip, n in names.items()}


def scan_mdns(seconds: float = MDNS_SECONDS) -> list[dict]:
    """Every service announced on the network right now, with its addresses."""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf, ZeroconfServiceTypes
    except ImportError:
        return []

    found = []

    class Listener(ServiceListener):
        def add_service(self, zc, type_, name):
            try:
                info = zc.get_service_info(type_, name, timeout=1500)
            except Exception:
                info = None
            if info:
                try:
                    addresses = info.parsed_addresses()
                except Exception:
                    addresses = []
                found.append({"name": name, "type": type_, "addresses": addresses})

        def update_service(self, zc, type_, name):
            pass

        def remove_service(self, zc, type_, name):
            pass

    zc = None
    try:
        zc = Zeroconf()
        types = list(ZeroconfServiceTypes.find(zc=zc, timeout=seconds))
        listener = Listener()
        browsers = [ServiceBrowser(zc, t, listener) for t in types]
        time.sleep(seconds)
        for b in browsers:
            b.cancel()
    except Exception:
        pass
    finally:
        if zc is not None:
            zc.close()
    return found


# ---- the whole scan --------------------------------------------------------------------

def label(device: dict) -> str:
    """The best name to say: its own mDNS name, the router's name, the maker, the address."""
    if device.get("names"):
        return device["names"][0]
    if device.get("hostname"):
        return device["hostname"].split(".")[0]     # "printer.lan" / "printer.home" -> "printer"
    if device.get("vendor"):
        return device["vendor"]
    return device["ip"]


def rank(device: dict) -> int:
    """Named devices first when only a few are read aloud."""
    if device.get("names") or device.get("hostname"):
        return 0
    return 1 if device.get("vendor") else 2


def merge(net: dict, mdns: dict[str, dict], alive: set[str],
          table: dict[str, tuple[str, str]], names: dict[str, Optional[str]]) -> list[dict]:
    """Puts the pieces together, one entry per address on the local network."""
    if not net.get("ip"):
        return []
    local = ipaddress.ip_network(f"{net['ip']}/{max(net['prefix'], MAX_PREFIX)}", strict=False)
    devices: dict[str, dict] = {}

    def entry(ip):
        return devices.setdefault(ip, {"ip": ip})

    for ip, m in mdns.items():
        if ipaddress.ip_address(ip) in local and ip != net["ip"]:
            entry(ip)["names"] = m["names"]
            if m.get("kinds"):
                entry(ip)["kinds"] = m["kinds"]
    for ip in alive:
        entry(ip)
    for ip, (mac, state) in table.items():
        try:
            inside = ipaddress.ip_address(ip) in local
        except ValueError:
            inside = False
        if inside and (ip in devices or state in FRESH_STATES):
            entry(ip)["mac"] = mac
    for ip, d in devices.items():
        if names.get(ip):
            d["hostname"] = names[ip]
        if d.get("mac"):
            d["random_mac"] = is_random_mac(d["mac"])
            vendor = vendor_for_mac(d["mac"])
            if vendor:
                d["vendor"] = vendor
        if ip == net.get("gateway"):
            d["router"] = True
        d["label"] = label(d)
    return sorted(devices.values(), key=lambda d: tuple(int(p) for p in d["ip"].split(".")))


def scan(mdns_seconds: float = MDNS_SECONDS) -> dict:
    """A full scan: mDNS and the sweep side by side, a few seconds in all."""
    net = local_network()
    if not net.get("ip"):
        return {"network": net, "devices": [], "at": time.time()}
    with ThreadPoolExecutor(max_workers=2) as pool:
        mdns_job = pool.submit(scan_mdns, mdns_seconds)
        alive = ping_many(sweep_addresses(net["ip"], net["prefix"]))
        mdns = merge_mdns(mdns_job.result())
    table = neighbours()
    ips = set(alive) | set(mdns) | {ip for ip, (_, s) in table.items() if s in FRESH_STATES}
    with ThreadPoolExecutor(max_workers=16) as pool:
        names = dict(zip(ips, pool.map(reverse_dns, ips)))
    return {"network": net, "devices": merge(net, mdns, alive, table, names), "at": time.time()}
