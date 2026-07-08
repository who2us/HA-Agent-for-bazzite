"""Talks to the MQTT broker and speaks Home Assistant's MQTT discovery
protocol.

Uses HA's newer *device discovery* format: one retained JSON message on
`<discovery_prefix>/device/<device_id>/config` describes every sensor
("components") that belongs to this device, and they all share a single
state topic. This is simpler and chattier-network-friendly than the
older one-topic-per-entity format. Reference:
https://www.home-assistant.io/integrations/mqtt/
"""

from __future__ import annotations

import json
import logging
from typing import Callable, Iterable, Optional

import paho.mqtt.client as mqtt

from .config import Settings

logger = logging.getLogger(__name__)


def _topics(settings: Settings) -> dict:
    base = f"ha_agent_for_bazzite/{settings.device_id}"
    return {
        "discovery": f"{settings.discovery_prefix}/device/{settings.device_id}/config",
        "state": f"{base}/state",
        "availability": f"{base}/availability",
    }


def build_discovery_payload(settings: Settings, sw_version: str, temp_keys: Iterable[str] = ()) -> dict:
    """Builds the HA device-discovery JSON payload for whichever sensor
    categories are enabled. Temperature sensors are variable per machine
    (a laptop has different hwmon chips than a desktop with an AMD GPU),
    so their component entries are generated from whatever keys have
    actually been observed at runtime by service.py."""
    topics = _topics(settings)
    device_id = settings.device_id
    components: dict = {}

    if settings.enable_username:
        components["username"] = {
            "p": "sensor",
            "name": "Logged-in User",
            "unique_id": f"{device_id}_username",
            "icon": "mdi:account",
            "value_template": "{{ value_json.username }}",
        }

    if settings.enable_media:
        components.update({
            "media_state": {
                "p": "sensor",
                "name": "Media State",
                "unique_id": f"{device_id}_media_state",
                "icon": "mdi:play-circle-outline",
                "value_template": "{{ value_json.media_state }}",
            },
            "media_player": {
                "p": "sensor",
                "name": "Media Player",
                "unique_id": f"{device_id}_media_player",
                "icon": "mdi:controller-classic",
                "value_template": "{{ value_json.media_player }}",
            },
            "media_title": {
                "p": "sensor",
                "name": "Media Title",
                "unique_id": f"{device_id}_media_title",
                "icon": "mdi:music-note",
                "value_template": "{{ value_json.media_title }}",
            },
            "media_artist": {
                "p": "sensor",
                "name": "Media Artist",
                "unique_id": f"{device_id}_media_artist",
                "icon": "mdi:account-music",
                "value_template": "{{ value_json.media_artist }}",
            },
        })

    if settings.enable_temps:
        for key in temp_keys:
            components[f"temp_{key}"] = {
                "p": "sensor",
                "name": key.replace("_", " ").title(),
                "unique_id": f"{device_id}_temp_{key}",
                "device_class": "temperature",
                "unit_of_measurement": "°C",
                "state_class": "measurement",
                "value_template": "{{ value_json.temps['%s'] }}" % key,
            }

    return {
        "dev": {
            "ids": [device_id],
            "name": settings.device_name,
            "mf": "HA Agent for Bazzite",
            "mdl": "Gaming PC",
            "sw": sw_version,
        },
        "o": {
            "name": "ha-agent-for-bazzite",
            "sw": sw_version,
            "url": "https://github.com/who2us/ha-agent-for-bazzite",
        },
        "cmps": components,
        "state_topic": topics["state"],
        "availability_topic": topics["availability"],
        "payload_available": "online",
        "payload_not_available": "offline",
        "qos": 1,
    }


class MqttBridge:
    """One instance = one connection to the broker for one gaming PC."""

    def __init__(self, settings: Settings, sw_version: str, on_status: Optional[Callable[[str], None]] = None):
        self.settings = settings
        self.sw_version = sw_version
        self.on_status = on_status or (lambda msg: None)
        self.topics = _topics(settings)
        self._known_temp_keys: set[str] = set()

        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"ha-agent-for-bazzite-{settings.device_id}",
        )
        if settings.mqtt_username:
            self._client.username_pw_set(settings.mqtt_username, settings.mqtt_password or None)
        if settings.mqtt_tls:
            self._client.tls_set()

        # Last Will and Testament: if the app crashes or loses network,
        # the broker marks the device "offline" in HA automatically.
        self._client.will_set(self.topics["availability"], payload="offline", qos=1, retain=True)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_connect_fail = self._on_connect_fail

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        try:
            ok = not reason_code.is_failure
        except AttributeError:
            ok = reason_code == 0
        if ok:
            self.on_status(f"Connected to {self.settings.mqtt_host}:{self.settings.mqtt_port}")
            client.publish(self.topics["availability"], "online", qos=1, retain=True)
            self._publish_discovery()
        else:
            self.on_status(f"Connection failed: {reason_code}")

    def _on_disconnect(self, client, userdata, disconnect_flags=None, reason_code=None, properties=None):
        self.on_status("Disconnected")

    def _on_connect_fail(self, client, userdata):
        # Fires when the broker can't even be reached — bad hostname, no
        # route, wrong port, etc. paho will keep retrying in the background
        # on its own, so this is just a status update, not a fatal error.
        self.on_status(
            f"Can't reach {self.settings.mqtt_host}:{self.settings.mqtt_port} — "
            "check the broker host/port. Retrying in the background..."
        )

    def connect(self) -> None:
        # connect_async() hands the actual DNS lookup/TCP connect off to
        # paho's background loop thread instead of doing it here. That
        # matters because this method is normally called from the GTK main
        # thread: a plain connect() would both freeze the UI while it
        # resolves the hostname, and raise straight through the button's
        # click handler (e.g. socket.gaierror for a bad hostname) instead
        # of failing gracefully. connect_async() never blocks and never
        # raises for network-level failures — those surface via
        # on_connect_fail / on_disconnect instead, and paho retries
        # automatically with a backoff.
        self._client.connect_async(self.settings.mqtt_host, self.settings.mqtt_port, keepalive=60)
        self._client.loop_start()

    def disconnect(self) -> None:
        try:
            self._client.publish(self.topics["availability"], "offline", qos=1, retain=True)
        except Exception:
            logger.debug("Couldn't publish offline status on shutdown", exc_info=True)
        self._client.loop_stop()
        self._client.disconnect()

    def _publish_discovery(self) -> None:
        payload = build_discovery_payload(self.settings, self.sw_version, sorted(self._known_temp_keys))
        self._client.publish(self.topics["discovery"], json.dumps(payload), qos=1, retain=True)

    def publish_state(self, state: dict) -> None:
        """`state` should look like:
        {"username": "...", "media_state": "...", "media_player": "...",
         "media_title": "...", "media_artist": "...", "temps": {...}}
        Missing keys are fine — just omit whichever categories are disabled.
        """
        temp_keys = set((state.get("temps") or {}).keys())
        if not temp_keys.issubset(self._known_temp_keys):
            # A new sensor showed up (e.g. the app just started and read
            # hwmon for the first time) — re-announce discovery so HA
            # creates entities for it too.
            self._known_temp_keys |= temp_keys
            self._publish_discovery()
        self._client.publish(self.topics["state"], json.dumps(state), qos=0, retain=False)
