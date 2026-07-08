"""Collects the raw values that get published to Home Assistant.

Kept free of any MQTT/GTK concerns so each collector can be unit tested
or run from a plain `python3 -c` one-liner.
"""

from __future__ import annotations

import getpass
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict

import gi

gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

HWMON_ROOT = Path("/sys/class/hwmon")


# --------------------------------------------------------------------------
# Username
# --------------------------------------------------------------------------
def get_username() -> str:
    """The logged-in username. Works unsandboxed and inside Flatpak."""
    for var in ("USER", "LOGNAME"):
        value = os.environ.get(var)
        if value:
            return value
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


# --------------------------------------------------------------------------
# Media state (MPRIS over D-Bus)
# --------------------------------------------------------------------------
@dataclass
class MediaInfo:
    state: str = "idle"  # playing | paused | stopped | idle
    player: str = ""
    title: str = ""
    artist: str = ""


def _session_bus() -> Gio.DBusConnection | None:
    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        return None


def _mpris_bus_names(bus: Gio.DBusConnection) -> list[str]:
    try:
        result = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "ListNames",
            None,
            GLib.VariantType.new("(as)"),
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        (names,) = result.unpack()
        return [n for n in names if n.startswith("org.mpris.MediaPlayer2.")]
    except GLib.Error:
        return []


def _player_properties(bus: Gio.DBusConnection, bus_name: str) -> dict | None:
    try:
        result = bus.call_sync(
            bus_name,
            "/org/mpris/MediaPlayer2",
            "org.freedesktop.DBus.Properties",
            "GetAll",
            GLib.Variant("(s)", ("org.mpris.MediaPlayer2.Player",)),
            GLib.VariantType.new("(a{sv})"),
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        (props,) = result.unpack()
        return props
    except GLib.Error:
        return None


def get_media_state() -> MediaInfo:
    """Aggregates every MPRIS-capable player (Spotify, Steam, browsers,
    VLC, etc.) into a single "most relevant" state: an actively Playing
    player wins over a Paused one, which wins over Stopped."""
    bus = _session_bus()
    if bus is None:
        return MediaInfo()

    names = _mpris_bus_names(bus)
    if not names:
        return MediaInfo(state="idle")

    priority = {"Playing": 2, "Paused": 1, "Stopped": 0}
    best = MediaInfo(state="stopped")
    best_score = -1

    for name in names:
        props = _player_properties(bus, name)
        if not props:
            continue
        status = props.get("PlaybackStatus", "Stopped")
        score = priority.get(status, -1)
        if score > best_score:
            metadata = props.get("Metadata") or {}
            title = metadata.get("xesam:title") or ""
            artist_field = metadata.get("xesam:artist") or []
            artist = ", ".join(artist_field) if isinstance(artist_field, list) else str(artist_field)
            best = MediaInfo(
                state=status.lower(),
                player=name.removeprefix("org.mpris.MediaPlayer2."),
                title=title,
                artist=artist,
            )
            best_score = score

    return best


# --------------------------------------------------------------------------
# Temperatures
# --------------------------------------------------------------------------
def read_temperatures() -> Dict[str, float]:
    """Every sensor under /sys/class/hwmon, keyed as '<chip>_<label>' in
    degrees Celsius. Covers CPU (k10temp/coretemp), AMD GPU (amdgpu), and
    NVMe drives out of the box. NVIDIA's proprietary driver doesn't
    register hwmon nodes, so that's handled separately below."""
    temps: Dict[str, float] = {}

    if HWMON_ROOT.is_dir():
        for hwmon in sorted(HWMON_ROOT.glob("hwmon*")):
            try:
                chip_name = (hwmon / "name").read_text().strip()
            except OSError:
                chip_name = hwmon.name

            for temp_input in sorted(hwmon.glob("temp*_input")):
                try:
                    millidegrees = int(temp_input.read_text().strip())
                except (OSError, ValueError):
                    continue

                label_file = temp_input.with_name(temp_input.name.replace("_input", "_label"))
                try:
                    label = label_file.read_text().strip()
                except OSError:
                    label = temp_input.name.replace("_input", "")

                key = f"{chip_name}_{label}".lower().replace(" ", "_").replace("-", "_")
                temps[key] = round(millidegrees / 1000, 1)

    temps.update(_read_nvidia_temps())
    return temps


def _read_nvidia_temps() -> Dict[str, float]:
    """Best-effort NVIDIA GPU temperature via nvidia-smi.

    Inside Flatpak this only works if the manifest grants
    `--talk-name=org.freedesktop.Flatpak` (to run nvidia-smi on the host
    via flatpak-spawn). Fails silently if unavailable — no NVIDIA GPU is
    a perfectly normal case, not an error.
    """
    candidates = [
        ["flatpak-spawn", "--host", "nvidia-smi",
         "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
        ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
    ]
    for cmd in candidates:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip():
            temps = {}
            for i, line in enumerate(result.stdout.strip().splitlines()):
                try:
                    temps[f"nvidia_gpu_{i}"] = float(line.strip())
                except ValueError:
                    continue
            return temps
    return {}
