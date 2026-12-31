"""Adw.Application subclass loading PURIFY CSS and presenting the main window."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk

from purify import APP_ID
from purify.ui.window import PurifyWindow


def _load_css() -> None:
    css_path = Path(__file__).parent / "resources" / "styles.css"
    if not css_path.is_file():
        return
    provider = Gtk.CssProvider()
    provider.load_from_path(str(css_path))
    display = Gdk.Display.get_default()
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(
            display,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )


class PurifyApplication(Adw.Application):
    """Main GTK4/Libadwaita application."""

    def __init__(self) -> None:
        super().__init__(application_id=APP_ID)
        self._window: PurifyWindow | None = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        _load_css()

    def do_activate(self) -> None:
        if self._window is None:
            self._window = PurifyWindow(self)
        self._window.present()
