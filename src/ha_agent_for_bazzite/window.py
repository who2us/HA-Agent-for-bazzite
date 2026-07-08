"""The app's single window. It's both the settings screen and the
control for starting/stopping the background publisher — there's no
separate "preferences dialog" because for this app the settings *are*
the whole app."""

from __future__ import annotations

import threading
from typing import Optional

from gi.repository import Adw, Gio, GLib, Gtk

from .config import Settings, load_settings, save_settings
from .service import BridgeService


class BridgeWindow(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title("HA Agent for Bazzite")
        self.set_default_size(480, 680)

        self.settings: Settings = load_settings()
        self.service: Optional[BridgeService] = None

        toolbar_view = Adw.ToolbarView()
        self.set_content(toolbar_view)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)

        menu = Gio.Menu()
        menu.append("About HA Agent for Bazzite", "app.about")
        menu.append("Quit", "app.quit")
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu)
        header.pack_end(menu_button)

        self.toggle_button = Gtk.Button(label="Start")
        self.toggle_button.add_css_class("suggested-action")
        self.toggle_button.connect("clicked", self._on_toggle_clicked)
        header.pack_start(self.toggle_button)

        self.banner = Adw.Banner()
        self.banner.set_revealed(False)

        page = Adw.PreferencesPage()

        content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content_box.append(self.banner)
        content_box.append(page)
        toolbar_view.set_content(content_box)

        # --- Home Assistant connection ------------------------------
        conn_group = Adw.PreferencesGroup(title="Home Assistant Connection")
        page.add(conn_group)

        self.host_row = Adw.EntryRow(title="Broker Host")
        self.host_row.set_text(self.settings.mqtt_host)
        conn_group.add(self.host_row)

        self.port_row = Adw.SpinRow.new_with_range(1, 65535, 1)
        self.port_row.set_title("Port")
        self.port_row.set_value(self.settings.mqtt_port)
        conn_group.add(self.port_row)

        self.mqtt_user_row = Adw.EntryRow(title="MQTT Username (optional)")
        self.mqtt_user_row.set_text(self.settings.mqtt_username)
        conn_group.add(self.mqtt_user_row)

        self.mqtt_pass_row = Adw.PasswordEntryRow(title="MQTT Password")
        self.mqtt_pass_row.set_text(self.settings.mqtt_password)
        conn_group.add(self.mqtt_pass_row)

        self.tls_row = Adw.SwitchRow(title="Use TLS")
        self.tls_row.set_active(self.settings.mqtt_tls)
        conn_group.add(self.tls_row)

        self.prefix_row = Adw.EntryRow(title="Discovery Prefix")
        self.prefix_row.set_text(self.settings.discovery_prefix)
        conn_group.add(self.prefix_row)

        # --- Device ----------------------------------------------------
        device_group = Adw.PreferencesGroup(title="Device")
        page.add(device_group)

        self.device_name_row = Adw.EntryRow(title="Device Name")
        self.device_name_row.set_text(self.settings.device_name)
        device_group.add(self.device_name_row)

        self.interval_row = Adw.SpinRow.new_with_range(5, 300, 5)
        self.interval_row.set_title("Poll Interval (seconds)")
        self.interval_row.set_value(self.settings.poll_interval)
        device_group.add(self.interval_row)

        # --- Sensors -----------------------------------------------------
        sensors_group = Adw.PreferencesGroup(
            title="Sensors", description="Choose what to report to Home Assistant."
        )
        page.add(sensors_group)

        self.username_switch = Adw.SwitchRow(title="Logged-in User")
        self.username_switch.set_active(self.settings.enable_username)
        sensors_group.add(self.username_switch)

        self.media_switch = Adw.SwitchRow(
            title="Media State",
            subtitle="Playback status via MPRIS (Spotify, Steam, browsers, VLC, ...)",
        )
        self.media_switch.set_active(self.settings.enable_media)
        sensors_group.add(self.media_switch)

        self.temps_switch = Adw.SwitchRow(
            title="Temperatures",
            subtitle="CPU, GPU, NVMe — everything under /sys/class/hwmon",
        )
        self.temps_switch.set_active(self.settings.enable_temps)
        sensors_group.add(self.temps_switch)

        self.connect("close-request", self._on_close_request)

    # -- helpers ---------------------------------------------------------
    def _settings_from_form(self) -> Settings:
        s = self.settings
        s.mqtt_host = self.host_row.get_text().strip()
        s.mqtt_port = int(self.port_row.get_value())
        s.mqtt_username = self.mqtt_user_row.get_text().strip()
        s.mqtt_password = self.mqtt_pass_row.get_text()
        s.mqtt_tls = self.tls_row.get_active()
        s.discovery_prefix = self.prefix_row.get_text().strip() or "homeassistant"
        s.device_name = self.device_name_row.get_text().strip() or s.device_name
        s.poll_interval = int(self.interval_row.get_value())
        s.enable_username = self.username_switch.get_active()
        s.enable_media = self.media_switch.get_active()
        s.enable_temps = self.temps_switch.get_active()
        return s

    def _set_status(self, message: str, is_error: bool = False) -> bool:
        self.banner.set_title(message)
        self.banner.set_revealed(True)
        if is_error:
            self.banner.add_css_class("error")
        else:
            self.banner.remove_css_class("error")
        return GLib.SOURCE_REMOVE

    def _on_status_from_thread(self, message: str) -> None:
        # paho-mqtt invokes this from its own network thread — never
        # touch GTK widgets off the main thread, so hop back via idle_add.
        is_error = "failed" in message.lower() or "error" in message.lower()
        GLib.idle_add(self._set_status, message, is_error)

    def _on_toggle_clicked(self, button: Gtk.Button) -> None:
        if self.service is None:
            settings = self._settings_from_form()
            save_settings(settings)
            self.service = BridgeService(settings, on_status=self._on_status_from_thread)
            self.service.start()
            button.set_label("Stop")
            button.remove_css_class("suggested-action")
            button.add_css_class("destructive-action")
        else:
            # service.stop() can block briefly (it joins the poll thread,
            # which might be mid-read — e.g. the NVIDIA temp check has its
            # own multi-second timeout). Doing that on the button's click
            # handler would freeze the whole window for however long that
            # takes. Hand it to a throwaway thread instead so the UI stays
            # responsive no matter what the poll thread happens to be doing.
            service_to_stop = self.service
            self.service = None
            threading.Thread(target=service_to_stop.stop, daemon=True).start()
            button.set_label("Start")
            button.remove_css_class("destructive-action")
            button.add_css_class("suggested-action")
            self._set_status("Stopped")

    def _on_close_request(self, *_args) -> bool:
        # Hide rather than destroy — if the bridge is running, it should
        # keep publishing in the background. "Quit" in the menu is the
        # only thing that actually stops it.
        self.set_visible(False)
        return True

    def shutdown(self) -> None:
        if self.service is not None:
            self.service.stop()
            self.service = None
