"""The package is installed (pip install -e .). No test touches the real network."""
import json
import threading

import pytest
from ovos_bus_client.message import Message


class FakeBus:
    """Enough of a MessageBusClient: on/emit/wait_for_response, and a record of what was emitted."""

    def __init__(self):
        self.handlers = {}
        self.emitted = []
        self.lock = threading.Lock()

    def on(self, msg_type, handler):
        self.handlers.setdefault(msg_type, []).append(handler)

    def remove(self, msg_type, handler):
        if handler in self.handlers.get(msg_type, []):
            self.handlers[msg_type].remove(handler)

    def once(self, msg_type, handler):
        self.on(msg_type, handler)

    def emit(self, message):
        json.dumps(message.data)                 # what goes on the bus must be JSON
        with self.lock:
            self.emitted.append(message)
        for h in list(self.handlers.get(message.msg_type, [])):
            h(message)

    def wait_for_response(self, message, reply_type=None, timeout=3.0):
        reply_type = reply_type or message.msg_type + ".response"
        got = []
        self.on(reply_type, got.append)
        self.emit(message)
        self.remove(reply_type, got.append)
        return got[0] if got else None

    def ask(self, msg_type, data=None):
        return self.wait_for_response(Message(msg_type, data or {}), msg_type + ".response").data

    def all(self, msg_type):
        with self.lock:
            return [m for m in self.emitted if m.msg_type == msg_type]


class FakeNetwork:
    """A house's network: who answers, which MAC sits at which address, is the internet there."""

    def __init__(self):
        self.devices = {}          # ip -> {"mac", "answers", "names", "vendor"}
        self.internet = True
        self.router = True
        self.pinged = []

    def put(self, ip, mac, answers=True, **more):
        self.devices[ip] = {"mac": mac, "answers": answers, **more}

    def local_network(self):
        return {"ip": "192.168.1.2", "prefix": 24, "gateway": "192.168.1.1", "interface": "eth0"}

    def sweep_addresses(self, ip, prefix):
        return [f"192.168.1.{i}" for i in range(1, 255) if f"192.168.1.{i}" != ip]

    def ping_many(self, ips):
        ips = list(ips)
        self.pinged.append(ips)
        return {ip for ip in ips if self.devices.get(ip, {}).get("answers")}

    def ping(self, ip):
        return self.router if ip == "192.168.1.1" else bool(self.devices.get(ip, {}).get("answers"))

    def neighbours(self):
        return {ip: (d["mac"], "REACHABLE" if d["answers"] else "STALE") for ip, d in self.devices.items()}

    def reachable(self, hosts):
        return self.internet

    def scan(self):
        devices = []
        for ip, d in sorted(self.devices.items()):
            if d["answers"]:
                dev = {"ip": ip, "mac": d["mac"], "label": d.get("names", [d.get("vendor") or ip])[0]}
                if d.get("names"):
                    dev["names"] = d["names"]
                if d.get("vendor"):
                    dev["vendor"] = d["vendor"]
                if ip == "192.168.1.1":
                    dev["router"] = True
                devices.append(dev)
        return {"network": self.local_network(), "devices": devices, "at": clock.now}


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


clock = Clock()


@pytest.fixture
def bus():
    return FakeBus()


@pytest.fixture
def net():
    return FakeNetwork()


@pytest.fixture
def plugin(bus, net, tmp_path):
    from ovos_phal_plugin_network_scanner import NetworkScannerPlugin
    clock.now = 1_000_000.0

    def make(**config):
        conf = {"data_dir": str(tmp_path), **config}
        return NetworkScannerPlugin(bus=bus, config=conf, network=net, clock=clock, start=False)
    return make
