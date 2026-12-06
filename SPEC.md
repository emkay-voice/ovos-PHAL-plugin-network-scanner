# The network scanner's bus contract

What [ovos-PHAL-plugin-network-scanner](README.md) answers and tells on the
OpenVoiceOS bus. A skill, an Emkay Blocks skill or another plugin uses these;
another plugin may answer the same messages for other hardware (a router's own
API, a Home Assistant presence sensor) and every skill keeps working.

Every question is answered the usual OVOS way: the same type with `.response`
on the end (`message.response(data)`).

## Events – told, never answered

These are general on purpose, not tied to this plugin: anything that knows who
is home or whether the internet is there may send them.

| Message | Data | When |
| --- | --- | --- |
| `ovos.presence.arrived` | `id`, `name`, `since` (epoch seconds), `source` | A followed device was seen again after it had left. |
| `ovos.presence.left` | `id`, `name`, `since` (when it was last seen), `source` | A followed device has not been seen for `away_minutes`. |
| `ovos.internet.lost` | `cause`: `router` or `provider`, `source` | The internet has not answered twice in a row. `router`: the router doesn't answer either. `provider`: the router answers, so the trouble is outside the house. |
| `ovos.internet.back` | `down_for` (seconds), `source` | The internet answers again. |
| `ovos.netscan.device.new` | `label`, `ip`, `mac`, `vendor` | A device never seen before joined the network – only when `notify_new` is on. |

Nothing is announced right after a start: a device's state is first learned
(seen = home; missing for `away_minutes` = away), and only a change from a known
state is news. The same goes for the internet.

## Questions

| Message | Data | Answer |
| --- | --- | --- |
| `ovos.netscan.scan` | – | A fresh scan: `{"network": {"ip", "prefix", "gateway", "interface"}, "devices": [device], "at"}`. Takes some seconds (mDNS listens for 4). |
| `ovos.netscan.devices.get` | – | The same, from a scan less than five minutes old if there is one. |
| `ovos.netscan.presence.get` | – | `{"devices": [{"id", "name", "state", "since"}]}` – `state` is `home`, `away` or `unknown` (still looking). |
| `ovos.netscan.internet.get` | – | `{"online": true/false/null, "cause", "since", "checking"}` – `checking` false when the check is turned off. |
| `ovos.netscan.follow` | `mac`, `name`, `ip` (optional) | `{"ok": true, "id"}`. Following it again renames it. |
| `ovos.netscan.unfollow` | `id` | `{"ok": true}`, or `{"ok": false, "error": "netscan.err.gone"}`. |
| `ovos.netscan.reload` | `config` | Uses new settings at once (the control panel sends it after saving). |

A **device** from a scan:

```json
{"ip": "192.168.1.30", "mac": "AA:BB:CC:00:00:01", "label": "Stuen",
 "names": ["Stuen", "Stuen TV"], "kinds": ["speaker", "tv"], "hostname": "stuen.lan", "vendor": "Google, Inc.",
 "random_mac": false, "router": false}
```

`label` is the best name to say: its own mDNS name, else the router's name for
it, else the maker, else the address. `kinds` is what it is, read from the
services it announces: `printer`, `tv`, `speaker`, `computer`, `phone` – so a
skill can find "the printer" that calls itself "HP Color LaserJet". Only `ip`
and `label` are always there.

A followed device's `id` is its MAC without colons, in lower case.

The control panel's page uses `ovos.netscan.panel.*`; those are for the page only.

## How a device is found

A followed device is found by its MAC address, wherever DHCP has moved it.
Every `check_seconds` its last address is pinged; it counts as seen when it
answers, or when the neighbour table says its MAC answered just now
(`REACHABLE`) – even a phone that ignores pings answers the ARP question a ping
starts. When one isn't where it was, a full sweep of the network (at most every
15 minutes) looks for its MAC at a new address.

Where an ordinary user may not ping (some containers), an empty UDP packet to
the discard port does the same job: to send it, the kernel first asks "who has
this address?", every device answers that, and the neighbour table is read a
few seconds later. No special rights are needed either way.

Phones choose a private MAC per network, but keep it for that network, so they
can be followed all the same.

## Settings

In `mycroft.conf`, `PHAL.ovos-PHAL-plugin-network-scanner` – all optional:

| Key | Default | |
| --- | --- | --- |
| `away_minutes` | 10 | Gone this long before `left`. |
| `check_seconds` | 60 | How often the followed devices are looked for. |
| `notify_new` | false | Send `ovos.netscan.device.new`. |
| `internet_check` | true | Watch the internet. |
| `internet_hosts` | `["1.1.1.1:443", "9.9.9.9:443"]` | Where a TCP connection is opened and closed again – nothing is sent. |
| `data_dir` | the plugin's XDG data folder | Where `followed.json` and `known.json` are kept. |
