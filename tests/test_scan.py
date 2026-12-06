"""Reading what the system says about the network - no network needed."""
from ovos_phal_plugin_network_scanner import scan

IP_ADDR = """1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever
2: ens18    inet 192.168.65.241/24 brd 192.168.65.255 scope global noprefixroute ens18\\       valid_lft forever
3: tailscale0    inet 100.81.176.43/32 scope global tailscale0\\       valid_lft forever preferred_lft forever"""

NEIGH = """192.168.65.103 dev ens18 lladdr 98:e7:f4:a3:fc:c5 STALE
192.168.65.1 dev ens18 lladdr f8:0d:a9:6d:f0:60 REACHABLE
192.168.65.94 dev ens18 lladdr 20:f1:b2:a2:36:f2 router DELAY
192.168.65.50 dev ens18  FAILED
fe80::1 dev ens18 lladdr f8:0d:a9:6d:f0:60 router STALE"""

PROC_ARP = """IP address       HW type     Flags       HW address            Mask     Device
192.168.1.20     0x1         0x2         aa:bb:cc:dd:ee:ff     *        eth0
192.168.1.21     0x1         0x0         00:00:00:00:00:00     *        eth0"""


def test_the_local_network_is_the_one_with_the_default_route():
    assert scan.parse_default_route("default via 192.168.65.1 dev ens18 proto static metric 100") == \
        ("192.168.65.1", "ens18")
    addrs = scan.parse_ip_addr(IP_ADDR)
    assert ("ens18", "192.168.65.241", 24) in addrs and all(a[1] != "127.0.0.1" for a in addrs)


def test_a_sweep_is_at_most_a_slash_24_without_this_device():
    ips = scan.sweep_addresses("10.0.5.7", 16)
    assert len(ips) == 253 and "10.0.5.7" not in ips and ips[0] == "10.0.5.1"


def test_the_neighbour_table_with_states():
    t = scan.parse_ip_neigh(NEIGH)
    assert t["192.168.65.1"] == ("F8:0D:A9:6D:F0:60", "REACHABLE")
    assert t["192.168.65.94"][1] == "DELAY"
    assert "192.168.65.50" not in t and "fe80::1" not in t


def test_proc_net_arp_when_ip_is_missing():
    assert scan.parse_proc_net_arp(PROC_ARP) == {"192.168.1.20": ("AA:BB:CC:DD:EE:FF", "STALE")}


def test_one_device_with_several_mdns_names_keeps_them_all():
    raw = [{"name": "Stuen._googlecast._tcp.local.", "type": "_googlecast._tcp.local.", "addresses": ["192.168.1.30"]},
           {"name": "Stuen TV._airplay._tcp.local.", "type": "_airplay._tcp.local.", "addresses": ["192.168.1.30", "fe80::2"]},
           {"name": "Stuen._spotify-connect._tcp.local.", "type": "_spotify-connect._tcp.local.", "addresses": ["192.168.1.30"]}]
    assert scan.merge_mdns(raw) == {"192.168.1.30": {"names": ["Stuen", "Stuen TV"], "kinds": ["speaker", "tv"]}}


def test_what_a_device_is_from_its_services():
    assert scan.kinds_of(["_ipp._tcp.local.", "_http._tcp.local."]) == ["printer"]
    assert scan.kinds_of(["_companion-link._tcp.local."]) == ["phone"]
    assert scan.kinds_of(["_http._tcp.local."]) == []


def test_random_macs_have_no_maker():
    assert scan.is_random_mac("DA:A1:19:00:00:01") and not scan.is_random_mac("F8:0D:A9:6D:F0:60")
    assert scan.vendor_for_mac("DA:A1:19:00:00:01") is None


def test_a_scan_merged():
    net = {"ip": "192.168.1.2", "prefix": 24, "gateway": "192.168.1.1"}
    mdns = {"192.168.1.30": {"names": ["Stuen"], "kinds": ["tv"]}, "100.64.0.9": {"names": ["vpn-only"], "kinds": []}}
    table = {"192.168.1.1": ("F8:0D:A9:6D:F0:60", "REACHABLE"), "192.168.1.30": ("AA:BB:CC:00:00:01", "STALE"),
             "192.168.1.40": ("DA:A1:19:00:00:01", "REACHABLE"), "192.168.1.99": ("AA:BB:CC:00:00:99", "STALE")}
    got = scan.merge(net, mdns, {"192.168.1.1"}, table, {"192.168.1.1": "router.lan"})
    by_ip = {d["ip"]: d for d in got}
    assert sorted(by_ip) == ["192.168.1.1", "192.168.1.30", "192.168.1.40"]    # .99 only stale, the VPN left out
    assert by_ip["192.168.1.1"]["router"] and by_ip["192.168.1.1"]["label"] == "router"
    assert by_ip["192.168.1.30"]["label"] == "Stuen" and by_ip["192.168.1.30"]["mac"] == "AA:BB:CC:00:00:01"
    assert by_ip["192.168.1.30"]["kinds"] == ["tv"]
    assert by_ip["192.168.1.40"]["random_mac"] and by_ip["192.168.1.40"]["label"] == "192.168.1.40"


def test_no_network_no_devices():
    assert scan.merge({"ip": None}, {}, set(), {}, {}) == []


def test_without_ping_the_arp_answers_count(monkeypatch):
    poked = []
    monkeypatch.setattr(scan, "_ping_works", False)
    monkeypatch.setattr(scan, "poke", poked.append)
    monkeypatch.setattr(scan.time, "sleep", lambda s: None)
    monkeypatch.setattr(scan, "neighbours", lambda: {"10.0.0.5": ("AA:BB:CC:00:00:05", "REACHABLE"),
                                                     "10.0.0.6": ("AA:BB:CC:00:00:06", "STALE")})
    assert scan.ping_many(["10.0.0.5", "10.0.0.6", "10.0.0.7"]) == {"10.0.0.5"}
    assert poked == ["10.0.0.5", "10.0.0.6", "10.0.0.7"]
    assert scan.ping("10.0.0.6") is False
