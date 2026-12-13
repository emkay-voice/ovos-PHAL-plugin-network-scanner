# <img src='https://raw.githubusercontent.com/emkay-voice/ovos-PHAL-plugin-network-scanner/main/icon.png' card_color='#2F6F4F' width='50' height='50' style='vertical-align:bottom'/> Network scanner (PHAL plugin)


What is on your local network, who is home and whether the internet works –
found on your own network, with no setup and nothing sent out. Made for
[Emkay](https://emkay.ai), works on any OpenVoiceOS.

This is the device part of
[ovos-skill-network-scanner](https://github.com/emkay-voice/ovos-skill-network-scanner),
OVOS style: the skill only speaks, this plugin looks at the network and answers
on the bus. It runs where the network is – Emkay Home, a Raspberry Pi, a PC with
OpenVoiceOS. A browser can't look at the network, so it is not for Emkay in a
browser on its own.

## What it does

- **Scans the network** when asked: mDNS/Bonjour names, plus a ping sweep and
  the neighbour (ARP) table with each device's maker – a few seconds, no root.
- **Follows the devices you choose** – Mum's phone, Sonia's tablet – and tells
  the bus when one comes home or leaves (`ovos.presence.arrived` / `left`).
  A sleeping phone drops off the wifi now and then, so "gone" waits ten minutes.
- **Watches the internet**, and when it goes, tells whether the router answers
  (then it is the provider) or not (then it is the router or the wifi):
  `ovos.internet.lost` / `back`.
- **Can tell about new devices** joining the network – off unless you turn it on.

Those events are what [Emkay Blocks](https://blocks.emkay.ai) and other skills
start from: "when Mum comes home, say welcome and turn on the light", "when the
internet goes, say so".

The whole contract is in [SPEC.md](https://github.com/emkay-voice/ovos-PHAL-plugin-network-scanner/blob/main/SPEC.md).

## Setting it up

Install it where OpenVoiceOS runs, and restart:

```
pip install ovos-PHAL-plugin-network-scanner
```

It reads the network with the system's own `ip` command (iproute2, on almost
every Linux; a slim container image needs it added) and pings where an
ordinary user may – where not, it manages without.

Then open **On the network** in the [control panel](https://github.com/OpenVoiceOS/ovos-control-panel),
scan the network, press **Follow** on the devices that go with a person, and
rename them to what you call them ("Mum", "Sonia"). That's all: "is Mum home?"
works, and so do the events.

## Settings

All optional, in the control panel (Advanced) or in `mycroft.conf`:

```json
"PHAL": {
  "ovos-PHAL-plugin-network-scanner": {
    "away_minutes": 10,
    "check_seconds": 60,
    "notify_new": false,
    "internet_check": true,
    "internet_hosts": ["1.1.1.1:443", "9.9.9.9:443"]
  }
}
```

## Privacy

- Everything happens on your own network. mDNS and ARP stop at the router –
  that is how the protocols work – so nothing outside your network is ever seen.
- Makers are looked up in the IEEE list that comes with the package. If that
  list is missing, makers are left out rather than downloaded.
- The internet check opens a TCP connection to two well-known addresses and
  closes it at once: nothing is sent, no name is looked up. Change the
  addresses, or turn the check off, in the settings.
- The followed devices (MAC address and the name you gave) are kept in the
  plugin's own folder, on this device only.

## Languages

The control-panel page is in every language Emkay speaks: Catalan, Danish,
Dutch, English, French, Galician, German, Italian, Norwegian Bokmål, Portuguese
(Brazil and Portugal), Spanish, Swedish and Basque. Swedish and Norwegian are
machine translated and only loosely read through by a native Dane.

## Category
**Configuration**

## Tags
#network #presence #internet #homeautomation #emkay

## Questions and ideas

Ask, share an idea or show what you made in [Smart home](https://github.com/orgs/emkay-voice/discussions/categories/smart-home) in Emkay's discussions – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-PHAL-plugin-network-scanner/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen.
