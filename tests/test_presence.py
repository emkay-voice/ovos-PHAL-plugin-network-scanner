"""Who is home, and the internet: the trackers on their own, then the plugin on a fake network."""
from ovos_phal_plugin_network_scanner.internet import BACK, LOST, PROVIDER, ROUTER, Internet
from ovos_phal_plugin_network_scanner.presence import ARRIVED, LEFT, Presence

from conftest import clock

MUM = "AA:BB:CC:00:00:01"


# ---- the trackers -------------------------------------------------------------------------

def test_a_start_never_announces():
    p = Presence(away_after=600, started=0)
    assert p.update("mum", True, 10) is None and p.state("mum") == "home"
    p2 = Presence(away_after=600, started=0)
    assert p2.update("dad", False, 300) is None and p2.state("dad") == "unknown"
    assert p2.update("dad", False, 600) is None and p2.state("dad") == "away"


def test_a_sleeping_phone_is_not_gone():
    p = Presence(away_after=600, started=0)
    p.update("mum", True, 0)
    assert p.update("mum", False, 300) is None          # asleep in a pocket for 5 minutes
    assert p.update("mum", True, 360) is None and p.state("mum") == "home"
    assert p.update("mum", False, 900) is None
    assert p.update("mum", False, 960) == LEFT and p.since["mum"] == 360
    assert p.update("mum", True, 2000) == ARRIVED and p.since["mum"] == 2000


def test_the_internet_needs_two_misses():
    i = Internet()
    assert i.update(True, True, 0) is None and i.online
    assert i.update(False, True, 60) is None and i.online       # one slow moment
    assert i.update(False, True, 120) == LOST and i.cause == PROVIDER
    assert i.update(False, False, 180) is None and i.cause == ROUTER   # now the router went too
    assert i.update(True, True, 300) == BACK and i.down_for == 180


def test_offline_from_the_start_is_not_news():
    i = Internet()
    assert i.update(False, False, 0) is None and i.online is False and i.cause == ROUTER
    assert i.update(True, True, 60) == BACK


# ---- the plugin ---------------------------------------------------------------------------

def test_nothing_followed_nothing_looked_for(plugin, net, bus):
    p = plugin()
    p.tick()
    assert net.pinged == []
    assert bus.ask("ovos.netscan.presence.get") == {"devices": []}


def test_mum_comes_home_and_leaves(plugin, net, bus):
    net.put("192.168.1.30", MUM)
    p = plugin(away_minutes=10)
    assert bus.ask("ovos.netscan.follow", {"mac": MUM, "name": "Mor", "ip": "192.168.1.30"})["ok"]
    p.tick()
    assert bus.ask("ovos.netscan.presence.get")["devices"][0]["state"] == "home"
    assert not bus.all("ovos.presence.arrived")              # it was only learned, not news

    net.devices["192.168.1.30"]["answers"] = False           # out the door
    for minute in range(1, 12):
        clock.now += 60
        p.tick()
    left = bus.all("ovos.presence.left")
    assert len(left) == 1 and left[0].data["name"] == "Mor"

    del net.devices["192.168.1.30"]                          # back, at a new address (DHCP)
    net.put("192.168.1.77", MUM)
    clock.now += 60
    p.tick()
    arrived = bus.all("ovos.presence.arrived")
    assert len(arrived) == 1 and arrived[0].data == {"id": "aabbcc000001", "name": "Mor",
                                                     "source": "ovos-PHAL-plugin-network-scanner",
                                                     "since": clock.now}
    assert p.followed[0]["ip"] == "192.168.1.77"


def test_follow_from_a_scan_and_rename_in_the_panel(plugin, net, bus, tmp_path):
    net.put("192.168.1.1", "F8:0D:A9:6D:F0:60", vendor="Router Inc")
    net.put("192.168.1.30", MUM, names=["Mors iPhone"])
    p = plugin()
    assert bus.ask("ovos.netscan.panel.devices") == {"items": []}
    p.full_scan()
    rows = {r["ip"]: r for r in bus.ask("ovos.netscan.panel.devices")["items"]}
    assert not rows["192.168.1.1"]["can_follow"] and rows["192.168.1.1"]["badge"] == "router"
    assert bus.ask("ovos.netscan.panel.follow", {"key": MUM})["ok"]
    assert bus.ask("ovos.netscan.panel.followed")["items"][0]["name"] == "Mors iPhone"
    assert bus.ask("ovos.netscan.panel.rename", {"id": "aabbcc000001", "name": "Mor"})["ok"]
    assert bus.ask("ovos.netscan.panel.rename", {"id": "aabbcc000001", "name": " "})["error"]
    assert '"Mor"' in (tmp_path / "followed.json").read_text()
    status = bus.ask("ovos.netscan.panel.status")
    assert status["followed"] == 1 and status["devices"] == 2 and not status["nobody"]
    assert bus.ask("ovos.netscan.panel.unfollow", {"id": "aabbcc000001"}) == {"ok": True}
    assert bus.ask("ovos.netscan.panel.unfollow", {"id": "aabbcc000001"})["error"] == "netscan.err.gone"


def test_followed_devices_survive_a_restart(plugin, net, bus):
    plugin().follow(MUM, "Mor", "192.168.1.30")
    again = plugin()
    assert [d["name"] for d in again.followed] == ["Mor"]


def test_the_internet_goes_and_comes_back(plugin, net, bus):
    p = plugin()
    assert bus.ask("ovos.netscan.internet.get")["online"] is True     # checked when first asked
    net.internet = False
    net.router = False
    for _ in range(2):
        clock.now += 60
        p.tick()
    lost = bus.all("ovos.internet.lost")
    assert len(lost) == 1 and lost[0].data["cause"] == "router"
    assert bus.ask("ovos.netscan.panel.status")["internet"] == "router"
    net.internet = net.router = True
    clock.now += 60
    p.tick()
    assert bus.all("ovos.internet.back")[0].data["down_for"] == 60


def test_internet_check_can_be_turned_off(plugin, net, bus):
    p = plugin()
    bus.ask("ovos.netscan.reload", {"config": {"internet_check": False}})
    net.internet = False
    clock.now += 300
    p.tick()
    assert not bus.all("ovos.internet.lost")
    assert bus.ask("ovos.netscan.internet.get")["checking"] is False


def test_new_devices_only_when_asked_for(plugin, net, bus):
    net.put("192.168.1.30", MUM)
    p = plugin(notify_new=True)
    p.full_scan()                                            # the first scan only learns
    net.put("192.168.1.40", "AA:BB:CC:00:00:40", vendor="Sony")
    p.full_scan()
    new = bus.all("ovos.netscan.device.new")
    assert [m.data["mac"] for m in new] == ["AA:BB:CC:00:00:40"]
    q = plugin()                                             # not asked for: silent
    net.put("192.168.1.41", "AA:BB:CC:00:00:41")
    q.full_scan()
    assert len(bus.all("ovos.netscan.device.new")) == 1
