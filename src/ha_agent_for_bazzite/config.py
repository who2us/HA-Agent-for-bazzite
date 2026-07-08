"""Settings persistence.

Uses a plain JSON file under $XDG_CONFIG_HOME instead of GSettings/dconf.
Inside Flatpak, $XDG_CONFIG_HOME is already redirected to the app's own
sandboxed data directory, so this needs no extra permissions and behaves
identically whether you're running from a venv or from the installed
Flatpak.
"""

from __future__ import annotations

import json
import os
import socket
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ha-agent-for-bazzite"
CONFIG_FILE = CONFIG_DIR / "config.json"


@dataclass
class Settings:
    mqtt_host: str = "homeassistant.local"
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_tls: bool = False
    discovery_prefix: str = "homeassistant"
    device_name: str = field(default_factory=socket.gethostname)
    poll_interval: int = 15
    enable_username: bool = True
    enable_media: bool = True
    enable_temps: bool = True
    # Stable per-install identifier used to build MQTT topics and HA
    # unique_ids. Generated once and then kept forever so HA doesn't
    # create duplicate devices across restarts.
    device_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


def load_settings() -> Settings:
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text())
            return Settings.from_dict(data)
        except (json.JSONDecodeError, OSError):
            pass
    settings = Settings()
    save_settings(settings)
    return settings


def save_settings(settings: Settings) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(settings.to_dict(), indent=2))
    # Config contains an MQTT password — keep it user-readable only.
    try:
        os.chmod(CONFIG_FILE, 0o600)
    except OSError:
        pass
