"""The control panel's page: every string in every language."""
import json
import re
from pathlib import Path

PKG = Path(__file__).parent.parent / "ovos_phal_plugin_network_scanner"


def test_every_language_has_every_string():
    keys = set(json.loads((PKG / "locale" / "en-US" / "controlpanel.json").read_text()))
    page = (PKG / "controlpanel.json").read_text()
    used = set(re.findall(r'"(netscan\.[a-z0-9_.]+)"', page))
    # the labels the plugin's answers pick ({internet@netscan.internet} and so on) and its errors
    used |= {f"netscan.{k}" for k in ("internet.online", "internet.provider", "internet.router", "internet.off",
                                      "internet.unknown", "state.home", "state.away", "state.unknown",
                                      "badge.router", "badge.random", "err.mac", "err.gone", "err.name")}
    assert used <= keys, used - keys
    langs = sorted(p.name for p in (PKG / "locale").iterdir())
    assert len(langs) == 14
    for lang in langs:
        assert set(json.loads((PKG / "locale" / lang / "controlpanel.json").read_text())) == keys, lang


def test_the_page_only_uses_its_own_messages():
    page = json.loads((PKG / "controlpanel.json").read_text())
    sent = re.findall(r'"(?:send|query|reload)": "([^"]+)"', (PKG / "controlpanel.json").read_text())
    assert sent and all(m.startswith(page["bus"]) for m in sent)
