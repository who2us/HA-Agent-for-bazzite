# HA Agent for Bazzite

A small GTK4/Libadwaita app for Bazzite (or any Linux desktop) that publishes
your gaming PC to Home Assistant over MQTT as a single device with several
sensors — no YAML editing required. First release covers:

- **Logged-in user**
- **Media playback state** — status, player, title, artist, aggregated across
  every MPRIS-capable app (Spotify, Steam, browsers, VLC, ...)
- **Temperatures** — everything under `/sys/class/hwmon` (CPU, AMD GPU, NVMe),
  plus best-effort NVIDIA GPU support if you opt into the extra permission it needs

It uses Home Assistant's newer **MQTT device discovery** format, so one
retained message registers the whole device and all its sensors at once.

**Heads up on naming:** "Bazzite Bazaar" is Bazzite's app store front-end, and it
pulls its catalog from Flathub. So "publishing on the Bazaar" in practice means
**packaging this as a Flatpak and submitting it to Flathub** — once it's there,
Bazaar picks it up automatically. There's no separate Bazzite-specific store to
submit to.

## Project layout

```
ha-agent-for-bazzite/
├── src/ha_agent_for_bazzite/
│   ├── config.py       # settings load/save (plain JSON, no GSettings needed)
│   ├── sensors.py       # username, MPRIS media state, hwmon/NVIDIA temps
│   ├── mqtt_client.py    # MQTT connection + HA discovery payload builder
│   ├── service.py        # background poll loop, also runnable as a CLI
│   ├── window.py          # the settings window (GTK4 + Libadwaita)
│   └── main.py             # application entry point
├── data/                    # desktop file, AppStream metainfo, icon
├── pyproject.toml
├── io.github.who2us.HAAgentForBazzite.json   # Flatpak manifest
└── LICENSE
```

## Naming — already filled in, one assumption to check

Everything below is set up for:

- **App ID:** `io.github.who2us.HAAgentForBazzite` (Flathub ties
  `io.github.<account>.<AppName>` to a GitHub account it verifies during
  review, so this only works once the repo actually lives under `who2us`)
- **Display name:** "HA Agent for Bazzite"
- **Developer:** muzz (in `LICENSE` and the About dialog)

One thing I had to guess: the **GitHub repo slug**. Every URL in this project
(the Flatpak manifest's git source, the metainfo homepage/bugtracker links,
the MQTT discovery "origin" URL) assumes the repo will be at
`github.com/who2us/ha-agent-for-bazzite`. If you create it under a different
name, update it in one pass:

```bash
grep -rl "ha-agent-for-bazzite" . --include="*.py" --include="*.json" \
  --include="*.xml" --include="*.toml" --include="*.md" \
  | xargs sed -i 's#who2us/ha-agent-for-bazzite#who2us/your-actual-repo-name#g'
```

(This only touches the *GitHub repo path* in URLs — the app ID, Python
package name, and MQTT topic prefix are independent of whatever you name
the repo, so there's no need to touch those.)

## Local development (fastest way to iterate)

You don't need Flatpak at all for day-to-day development — just a venv plus
your distro's PyGObject package (Bazzite/Fedora: `python3-gobject`,
`gtk4`, `libadwaita`; these are already on any Bazzite install).

```bash
python3 -m venv .venv --system-site-packages   # --system-site-packages gets you `gi`
source .venv/bin/activate
pip install -e .

# Test the sensor collectors with zero MQTT setup:
python3 -m ha_agent_for_bazzite.service --once

# Run the actual GTK app:
python3 -m ha_agent_for_bazzite.main
```

If you want a real broker to test against without touching your production
Home Assistant, spin up Mosquitto locally:

```bash
sudo dnf install mosquitto mosquitto-clients   # or your distro's equivalent
mosquitto -v &
mosquitto_sub -v -t '#'      # watch everything the app publishes, in another terminal
```

Point the app's "Broker Host" at `127.0.0.1`, hit Start, and you should see
the discovery message and periodic state updates appear in `mosquitto_sub`.
I ran exactly this loop while building it — connect → `online` availability →
one retained discovery message → a state update every poll interval → `offline`
on stop — and it behaved as expected end to end.

## Setting it up in Home Assistant

1. Make sure the **MQTT integration** is configured in Home Assistant,
   pointed at the same broker you put in the app (Settings → Devices &
   Services → MQTT). If you don't have a broker yet, the **Mosquitto broker**
   add-on (Settings → Add-ons → Add-on Store) is the easiest way to get one
   running alongside Home Assistant itself.
2. Start the bridge on your gaming PC. Home Assistant's discovery listens on
   `homeassistant/#` by default, matching this app's default discovery prefix,
   so the device and its sensors should just appear under Settings → Devices
   & Services → MQTT — no manual entity configuration needed.
3. If the device doesn't show up, double check the broker host/port/creds in
   the app match Home Assistant's MQTT integration exactly, and that nothing
   (a firewall, an isolated VLAN) is blocking port 1883/8883 between the two.

## Building and testing the Flatpak

```bash
flatpak install flathub org.gnome.Platform//50 org.gnome.Sdk//50
flatpak-builder --user --install --force-clean build-dir \
  io.github.who2us.HAAgentForBazzite.json
flatpak run io.github.who2us.HAAgentForBazzite
```

Notes on the manifest:

- **Python dependencies are pinned by hash**, not fetched at build time
  (Flatpak builds have no network access), following the same approach
  [`flatpak-pip-generator`](https://github.com/flatpak/flatpak-builder-tools/tree/master/pip)
  produces. I resolved and verified this chain by hand — `setuptools`,
  `wheel` (plus its own dependency, `packaging`), and `paho-mqtt` — and
  test-built the app package against them in a clean venv before writing
  this file, so the bootstrap sequence itself is solid. What I *couldn't*
  test here is a real `flatpak-builder` run against the actual GNOME SDK,
  since this environment doesn't have Flatpak tooling or access to Flathub's
  remote — do a real build locally before submitting, in case the SDK
  surfaces something environment-specific.
- The app module's source is a `git` entry pointing at your GitHub repo and
  a `v0.1.0` tag — that's the form Flathub expects. Tag a release before
  building, or temporarily swap it for `{"type": "dir", "path": "."}` while
  iterating locally against your working tree.
- `runtime-version` is set to **50**, current as of mid-2026 — GNOME ships a
  new runtime roughly every 6 months and retires old ones, so check
  [the Flathub runtime list](https://docs.flatpak.org/en/latest/available-runtimes.html)
  before you build, in case a newer one's out by the time you read this.
- Temperature reading needs `--filesystem=/sys/class/hwmon:ro`. This is a
  standard ask for hardware-monitor Flatpaks, but Flathub reviewers do check
  filesystem permissions, so be ready to explain it if asked.
- NVIDIA GPU temperatures need one more permission —
  `--talk-name=org.freedesktop.Flatpak` (to shell out to the host's
  `nvidia-smi`) — which is commented out by default since it's a broader ask.
  Add it back if you want that feature.

## Publishing to Flathub (→ Bazzite Bazaar)

1. Push your repo to GitHub and tag a release (`git tag v0.1.0 && git push --tags`).
2. Add at least one real screenshot — Flathub requires it for GUI apps. Take
   one of the settings window and fill in the commented-out `<screenshots>`
   block in the `.metainfo.xml`.
3. Validate the metainfo locally if you have `appstreamcli`:
   `appstreamcli validate data/io.github.who2us.HAAgentForBazzite.metainfo.xml`
4. Fork [flathub/flathub](https://github.com/flathub/flathub), open a PR
   adding your manifest following their
   [app submission guide](https://docs.flathub.org/docs/for-app-authors/submission).
   A reviewer will build it and may ask you to narrow permissions or fix
   metadata — this is normal for a first submission.
5. Once it's accepted and published, it shows up in Bazaar automatically —
   there's nothing Bazzite-specific left to do.

## Known limitations / roadmap

- NVIDIA temperatures are best-effort and off by default (see permissions
  note above). AMD and Intel CPUs/GPUs work out of the box via hwmon.
- Media metadata reflects whichever MPRIS player is judged "most active"
  (Playing beats Paused beats Stopped) — if you run two players at once,
  only one shows up at a time.
- Natural next sensors: battery percentage (useful on handhelds), currently
  running game, and playtime. `sensors.py` and `mqtt_client.py` are
  structured so adding a new sensor is just: collect the value in
  `service.collect_state()`, add a matching entry to `mqtt_client.
  build_discovery_payload()`, done — no changes needed anywhere else.

## Security note

The MQTT password lives in a plain JSON config file
(`$XDG_CONFIG_HOME/ha-agent-for-bazzite/config.json`, permissions `0600`, user-
readable only) rather than a secret-store. Fine for a home LAN broker; if
your broker is reachable outside your LAN, turn on the "Use TLS" switch and
consider a broker user account scoped to just this app's topics.
