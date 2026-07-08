"""The poll-and-publish loop, decoupled from the GTK UI.

Runs on its own thread so `window.py` can start/stop it without ever
blocking the UI thread. Also runnable standalone from a terminal, which
is the easiest way to test sensor readings before touching MQTT at all:

    python3 -m ha_agent_for_bazzite.service --once
"""

from __future__ import annotations

import argparse
import json
import logging
import threading
import time
from typing import Callable, Optional

from . import __version__, sensors
from .config import Settings, load_settings
from .mqtt_client import MqttBridge

logger = logging.getLogger(__name__)


def collect_state(settings: Settings) -> dict:
    """One snapshot of everything this device currently reports."""
    state: dict = {}

    if settings.enable_username:
        state["username"] = sensors.get_username()

    if settings.enable_media:
        media = sensors.get_media_state()
        state["media_state"] = media.state
        state["media_player"] = media.player
        state["media_title"] = media.title
        state["media_artist"] = media.artist

    if settings.enable_temps:
        state["temps"] = sensors.read_temperatures()

    return state


class BridgeService:
    """Owns the MQTT connection and the polling thread."""

    def __init__(self, settings: Settings, on_status: Optional[Callable[[str], None]] = None):
        self.settings = settings
        self.on_status = on_status or (lambda msg: None)
        self._mqtt = MqttBridge(settings, __version__, on_status=self.on_status)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._mqtt.connect()
        self._thread = threading.Thread(target=self._run, daemon=True, name="bridge-poll")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._mqtt.disconnect()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                state = collect_state(self.settings)
                self._mqtt.publish_state(state)
            except Exception:
                logger.exception("Failed to collect/publish sensor state")
            self._stop_event.wait(self.settings.poll_interval)


def _cli() -> None:
    parser = argparse.ArgumentParser(description="HA Agent for Bazzite — headless runner")
    parser.add_argument("--once", action="store_true", help="Print one reading as JSON and exit. No MQTT needed.")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                         format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()

    if args.once:
        print(json.dumps(collect_state(settings), indent=2))
        return

    service = BridgeService(settings, on_status=lambda msg: logger.info(msg))
    service.start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        service.stop()


if __name__ == "__main__":
    _cli()
