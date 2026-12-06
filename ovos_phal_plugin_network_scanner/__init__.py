"""ovos-PHAL-plugin-network-scanner: what is on the local network, who is home, is the internet there.

The device part of ovos-skill-network-scanner, OVOS style: the skill only
speaks; this plugin looks at the network and answers on the bus. Running all
the time, it also tells the bus when a followed device comes home or leaves,
and when the internet goes or comes back - events Emkay Blocks and other
skills can start from. SPEC.md is the contract.

No setup is needed. The user picks the devices to follow (Mum's phone,
Sonia's tablet) in the control panel, from the devices the scan found, and
gives each a name. Nothing is followed until then.

Configuration, in mycroft.conf (all optional; the control panel writes it):

    "PHAL": {
      "ovos-PHAL-plugin-network-scanner": {
        "away_minutes": 10,          # gone this long before "left"
        "check_seconds": 60,         # how often the followed devices are looked for
        "notify_new": false,         # tell the bus about devices never seen before
        "internet_check": true,
        "internet_hosts": ["1.1.1.1:443", "9.9.9.9:443"]
      }
    }

The followed devices are kept in the plugin's own folder (followed.json).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Optional

from ovos_bus_client.message import Message
from ovos_plugin_manager.phal import PHALPlugin
from ovos_utils.log import LOG

from . import scan as scanner
from .internet import BACK, DEFAULT_HOSTS, LOST, Internet, reachable
from .presence import ARRIVED, LEFT, Presence

PLUGIN = "ovos-PHAL-plugin-network-scanner"
PREFIX = "ovos.netscan."
SWEEP_EVERY = 900          # at most this often a full sweep to find a followed device's new address
INTERNET_EVERY = 60
SCAN_FRESH = 300           # a scan younger than this answers "what's on the network?"
DEFAULTS = {"away_minutes": 10, "check_seconds": 60, "notify_new": False,
            "internet_check": True, "internet_hosts": DEFAULT_HOSTS}

__all__ = ["NetworkScannerPlugin", "PLUGIN"]


def data_folder(config: dict) -> Path:
    if config.get("data_dir"):
        return Path(config["data_dir"]).expanduser()
    try:
        from ovos_utils.xdg_utils import xdg_data_home
        return Path(xdg_data_home()) / PLUGIN
    except Exception:
        return Path.home() / ".local" / "share" / PLUGIN


def device_id(mac: str) -> str:
    return mac.replace(":", "").lower()


class Network:
    """What the plugin does to the network, in one place - the tests swap it for a fake one."""
    scan = staticmethod(scanner.scan)
    ping_many = staticmethod(scanner.ping_many)
    neighbours = staticmethod(scanner.neighbours)
    local_network = staticmethod(scanner.local_network)
    sweep_addresses = staticmethod(scanner.sweep_addresses)
    ping = staticmethod(scanner.ping)
    reachable = staticmethod(reachable)


class NetworkScannerPlugin(PHALPlugin):
    def __init__(self, bus=None, config=None, network=None, clock=time.time, start=True):
        super().__init__(bus=bus, name=PLUGIN, config=config)
        self.net = network or Network()
        self.clock = clock
        self.folder = data_folder(self.config)
        self.lock = threading.RLock()
        self.settings = {**DEFAULTS, **{k: v for k, v in self.config.items() if k in DEFAULTS}}
        self.followed: list[dict] = self._read("followed.json", [])
        known = self._read("known.json", None)
        self.known: set[str] = set(known or [])
        self.seeded = known is not None
        self.presence = Presence(self.settings["away_minutes"] * 60, self.clock())
        self.internet = Internet()
        self.last_scan: Optional[dict] = None
        self.last_sweep = 0.0
        self.last_check = 0.0
        self.last_internet = 0.0
        self.stopping = threading.Event()
        self.scanning = threading.Lock()

        handlers = {
            "scan": self.handle_scan,
            "devices.get": self.handle_devices,
            "presence.get": self.handle_presence,
            "internet.get": self.handle_internet,
            "follow": self.handle_follow,
            "unfollow": self.handle_unfollow,
            "reload": self.handle_reload,
            "panel.status": self.panel_status,
            "panel.followed": self.panel_followed,
            "panel.devices": self.panel_devices,
            "panel.scan": self.panel_scan,
            "panel.follow": self.panel_follow,
            "panel.unfollow": self.handle_unfollow,
            "panel.rename": self.panel_rename,
        }
        for name, handler in handlers.items():
            self.bus.on(PREFIX + name, handler)

        self.thread = None
        if start:
            self.thread = threading.Thread(target=self._run, name=PLUGIN, daemon=True)
            self.thread.start()

    # ---- files ---------------------------------------------------------------------------
    def _read(self, name: str, default):
        try:
            return json.loads((self.folder / name).read_text())
        except (OSError, ValueError):
            return default

    def _write(self, name: str, data):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.folder / (name + ".tmp")
            tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
            tmp.replace(self.folder / name)
        except OSError as e:
            LOG.error(f"{PLUGIN}: could not save {name}: {e}")

    # ---- the loop ----------------------------------------------------------------------------
    def _run(self):
        self.stopping.wait(5)            # let the bus and the rest start first
        while not self.stopping.is_set():
            try:
                self.tick()
            except Exception as e:       # one bad look must not end the watching
                LOG.exception(f"{PLUGIN}: {e}")
            self.stopping.wait(5)

    def tick(self):
        """One turn: looks for the followed devices and the internet when it is time."""
        now = self.clock()
        if self.followed and now - self.last_check >= self.settings["check_seconds"]:
            self.last_check = now
            self.check_presence()
        if self.settings["internet_check"] and now - self.last_internet >= INTERNET_EVERY:
            self.last_internet = now
            self.check_internet()

    # ---- who is home -------------------------------------------------------------------------
    @staticmethod
    def _look(followed: list[dict], answered: set[str], table: dict) -> dict[str, tuple[bool, Optional[str]]]:
        """{id: (seen, address)} - found by MAC, wherever DHCP moved its address."""
        where = {mac: ip for ip, (mac, _) in table.items()}
        result = {}
        for d in followed:
            ip = where.get(d["mac"].upper())
            state = table[ip][1] if ip else ""
            result[d["id"]] = (bool(ip) and (ip in answered or state in scanner.FRESH_STATES), ip)
        return result

    def check_presence(self):
        with self.lock:
            followed = [dict(d) for d in self.followed]
        if not followed:
            return
        answered = self.net.ping_many([d["ip"] for d in followed if d.get("ip")])
        looked = self._look(followed, answered, self.net.neighbours())
        now = self.clock()
        if not all(s for s, _ in looked.values()) and now - self.last_sweep >= SWEEP_EVERY:
            # someone wasn't where they were: a sweep finds a device whose address changed
            self.last_sweep = now
            net = self.net.local_network()
            if net.get("ip"):
                answered |= self.net.ping_many(self.net.sweep_addresses(net["ip"], net["prefix"]))
                looked = self._look(followed, answered, self.net.neighbours())
        events, changed = [], False
        with self.lock:
            for d in self.followed:
                if d["id"] not in looked:
                    continue           # followed meanwhile: its turn comes next time
                seen, ip = looked[d["id"]]
                if ip and ip != d.get("ip"):
                    d["ip"], changed = ip, True
                what = self.presence.update(d["id"], seen, now)
                if what:
                    events.append((what, dict(d)))
            if changed:
                self._write("followed.json", self.followed)
        for what, d in events:
            data = {"id": d["id"], "name": d["name"], "source": PLUGIN,
                    "since": self.presence.since.get(d["id"])}
            LOG.info(f"{PLUGIN}: {d['name']} {what}")
            self.bus.emit(Message("ovos.presence.arrived" if what == ARRIVED else "ovos.presence.left", data))

    # ---- the internet ------------------------------------------------------------------------
    def check_internet(self):
        hosts = self.settings.get("internet_hosts") or DEFAULT_HOSTS
        ok = self.net.reachable(hosts)
        router_ok = True
        if not ok:
            gateway = self.net.local_network().get("gateway")
            router_ok = bool(gateway) and self.net.ping(gateway)
        what = self.internet.update(ok, router_ok, self.clock())
        if what == LOST:
            LOG.info(f"{PLUGIN}: the internet is gone ({self.internet.cause})")
            self.bus.emit(Message("ovos.internet.lost", {"cause": self.internet.cause, "source": PLUGIN}))
        elif what == BACK:
            LOG.info(f"{PLUGIN}: the internet is back after {self.internet.down_for:.0f} s")
            self.bus.emit(Message("ovos.internet.back", {"down_for": round(self.internet.down_for),
                                                         "source": PLUGIN}))

    # ---- scanning ----------------------------------------------------------------------------
    def full_scan(self) -> dict:
        """A fresh scan; one at a time - a second asker waits for the running one."""
        with self.scanning:
            result = self.net.scan()
        with self.lock:
            self.last_scan = result
            self.last_sweep = self.clock()
            self._new_devices(result["devices"])
        return result

    def recent_scan(self) -> dict:
        with self.lock:
            last = self.last_scan
        if last and self.clock() - last["at"] < SCAN_FRESH:
            return last
        return self.full_scan()

    def _new_devices(self, devices: list[dict]):
        macs = {d["mac"]: d for d in devices if d.get("mac")}
        new = [macs[m] for m in macs if m not in self.known]
        self.known |= set(macs)
        if new or not self.seeded:
            self._write("known.json", sorted(self.known))
        if self.seeded and self.settings["notify_new"]:
            for d in new:
                self.bus.emit(Message("ovos.netscan.device.new", {
                    "label": d["label"], "ip": d["ip"], "mac": d["mac"],
                    "vendor": d.get("vendor"), "source": PLUGIN}))
        self.seeded = True

    # ---- following -----------------------------------------------------------------------------
    def follow(self, mac: str, name: str, ip: Optional[str] = None) -> dict:
        mac = (mac or "").upper()
        if len(mac) != 17:
            return {"ok": False, "error": "netscan.err.mac"}
        name = (name or "").strip()[:60] or mac
        did = device_id(mac)
        with self.lock:
            for d in self.followed:
                if d["id"] == did:
                    d["name"] = name
                    break
            else:
                self.followed.append({"id": did, "name": name, "mac": mac, "ip": ip})
                self.presence.watch(did, self.clock())
                self.last_check = 0           # look for it on the next turn
            self._write("followed.json", self.followed)
        return {"ok": True, "id": did}

    def unfollow(self, did: str) -> dict:
        with self.lock:
            before = len(self.followed)
            self.followed = [d for d in self.followed if d["id"] != did]
            if len(self.followed) == before:
                return {"ok": False, "error": "netscan.err.gone"}
            self.presence.forget(did)
            self._write("followed.json", self.followed)
        return {"ok": True}

    def presence_list(self) -> list[dict]:
        with self.lock:
            return [{"id": d["id"], "name": d["name"], "state": self.presence.state(d["id"]),
                     "since": self.presence.since.get(d["id"])} for d in self.followed]

    # ---- the bus contract ------------------------------------------------------------------------
    def _answer(self, message: Message, data: dict):
        self.bus.emit(message.response(data))

    def handle_scan(self, message: Message):
        self._answer(message, self.full_scan())

    def handle_devices(self, message: Message):
        self._answer(message, self.recent_scan())

    def handle_presence(self, message: Message):
        self._answer(message, {"devices": self.presence_list()})

    def handle_internet(self, message: Message):
        state = self.internet.state()
        state["checking"] = bool(self.settings["internet_check"])
        if state["online"] is None and state["checking"]:
            self.check_internet()          # asked before the first check: check now
            state.update(self.internet.state())
        self._answer(message, state)

    def handle_follow(self, message: Message):
        d = message.data
        self._answer(message, self.follow(d.get("mac", ""), d.get("name", ""), d.get("ip")))

    def handle_unfollow(self, message: Message):
        self._answer(message, self.unfollow(message.data.get("id", "")))

    def handle_reload(self, message: Message):
        """The control panel saved the settings (in mycroft.conf): use them now."""
        config = message.data.get("config") or {}
        with self.lock:
            self.settings = {**DEFAULTS, **{k: v for k, v in config.items() if k in DEFAULTS}}
            self.presence.away_after = float(self.settings["away_minutes"]) * 60
            self.last_check = self.last_internet = 0
            if not self.settings["internet_check"]:
                self.internet = Internet()
        self._answer(message, {"ok": True})

    # ---- the control panel's page (controlpanel.json) ---------------------------------------------
    def panel_status(self, message: Message):
        people = self.presence_list()
        state = self.internet.state()
        if not self.settings["internet_check"]:
            internet = "off"
        elif state["online"] is None:
            internet = "unknown"
        else:
            internet = "online" if state["online"] else state["cause"]
        with self.lock:
            last = self.last_scan
        self._answer(message, {
            "internet": internet,
            "home": ", ".join(p["name"] for p in people if p["state"] == "home"),
            "away": ", ".join(p["name"] for p in people if p["state"] == "away"),
            "followed": len(people),
            "devices": len(last["devices"]) if last else "",
            "scanned": last["at"] if last else None,
            "nobody": not people,
        })

    def panel_followed(self, message: Message):
        with self.lock:
            by_id = {d["id"]: d for d in self.followed}
        items = []
        for p in self.presence_list():
            d = by_id.get(p["id"], {})
            items.append({**p, "ip": d.get("ip") or "", "mac": d.get("mac", "")})
        self._answer(message, {"items": items})

    def _scan_rows(self) -> list[dict]:
        with self.lock:
            last = self.last_scan
            followed = {d["mac"] for d in self.followed}
        rows = []
        for d in (last or {}).get("devices", []):
            rows.append({"key": d.get("mac") or d["ip"], "label": d["label"], "ip": d["ip"],
                         "vendor": d.get("vendor") or "", "mac": d.get("mac") or "",
                         "names": ", ".join(d.get("names", [])[1:]),
                         "badge": "router" if d.get("router") else ("random" if d.get("random_mac") else ""),
                         "followed": d.get("mac") in followed,
                         "can_follow": bool(d.get("mac")) and d.get("mac") not in followed
                         and not d.get("router")})
        return rows

    def panel_devices(self, message: Message):
        self._answer(message, {"items": self._scan_rows()})

    def panel_scan(self, message: Message):
        """A scan takes a few seconds - longer than the panel waits - so it runs on its own."""
        threading.Thread(target=self.full_scan, daemon=True).start()
        self._answer(message, {"ok": True})

    def panel_follow(self, message: Message):
        key = message.data.get("key", "")
        row = next((r for r in self._scan_rows() if r["key"] == key and r["mac"]), None)
        if row is None:
            self._answer(message, {"error": "netscan.err.gone"})
            return
        self._answer(message, self.follow(row["mac"], row["label"], row["ip"]))

    def panel_rename(self, message: Message):
        did, name = message.data.get("id", ""), (message.data.get("name") or "").strip()
        with self.lock:
            d = next((d for d in self.followed if d["id"] == did), None)
        if d is None:
            self._answer(message, {"error": "netscan.err.gone"})
        elif not name:
            self._answer(message, {"error": "netscan.err.name"})
        else:
            self._answer(message, self.follow(d["mac"], name))

    def shutdown(self):
        self.stopping.set()
        super().shutdown()
