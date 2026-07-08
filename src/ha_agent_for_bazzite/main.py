"""Application entry point. Installed as the `ha-agent-for-bazzite`
console script (see pyproject.toml) and as the Flatpak `command`."""

from __future__ import annotations

import sys
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from . import __version__
from .window import BridgeWindow

APP_ID = "io.github.who2us.HAAgentForBazzite"


class HAAgentForBazziteApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window: Optional[BridgeWindow] = None
        self._build_actions()

    def _build_actions(self) -> None:
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", self._on_quit)
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<primary>q"])

        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", self._on_about)
        self.add_action(about_action)

    def do_activate(self) -> None:
        if not self.window:
            self.window = BridgeWindow(application=self)
            # hold() keeps the app (and its background publishing
            # thread) alive after the window is hidden. Only app.quit
            # should release it.
            self.hold()
        self.window.present()

    def _on_quit(self, action, param) -> None:
        if self.window:
            self.window.shutdown()
        self.release()
        self.quit()

    def _on_about(self, action, param) -> None:
        about = Adw.AboutWindow(
            transient_for=self.window,
            application_name="HA Agent for Bazzite",
            application_icon=APP_ID,
            version=__version__,
            developer_name="muzz",
            license_type=Gtk.License.MIT_X11,
            comments=(
                "Publishes your gaming PC's username, media playback state, "
                "and hardware temperatures to Home Assistant over MQTT."
            ),
            website="https://github.com/who2us/ha-agent-for-bazzite",
        )
        about.present()


def main() -> int:
    app = HAAgentForBazziteApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
