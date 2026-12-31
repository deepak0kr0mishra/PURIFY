"""PURIFY compact vertical navigation sidebar."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from purify import APP_NAME, APP_TAGLINE


@dataclass(frozen=True)
class NavItem:
    page_id: str
    label: str
    icon_name: str
    section: str


NAV_ITEMS: tuple[NavItem, ...] = (
    NavItem("overview", "Overview", "view-grid-symbolic", "SYSTEM"),
    NavItem("applications", "Applications", "view-app-grid-symbolic", "SOFTWARE"),
    NavItem("packages", "Packages", "application-x-addon-symbolic", "SOFTWARE"),
    NavItem("cleaner", "Cleaner", "edit-clear-all-symbolic", "CLEANUP"),
    NavItem("leftovers", "Leftovers", "folder-symbolic", "CLEANUP"),
    NavItem("storage", "Storage", "drive-harddisk-symbolic", "SYSTEM"),
    NavItem("updates", "Updates", "software-update-available-symbolic", "SOFTWARE"),
    NavItem("protection", "System Protection", "security-high-symbolic", "SAFETY"),
    NavItem("history", "History", "document-open-recent-symbolic", "SAFETY"),
    NavItem("settings", "Settings", "emblem-system-symbolic", "SAFETY"),
)


class PurifySidebar(Gtk.Box):
    """Refined 232px sidebar with brand badge and grouped symbolic navigation."""

    def __init__(self, on_navigate: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_size_request(232, -1)
        self.add_css_class("purify-sidebar")
        self._on_navigate = on_navigate
        self._rows_by_id: dict[str, Gtk.ListBoxRow] = {}

        # Brand header
        brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        brand.set_margin_top(20)
        brand.set_margin_bottom(14)
        brand.set_margin_start(16)
        brand.set_margin_end(16)

        dot = Gtk.Box()
        dot.add_css_class("purify-brand-dot")
        dot.set_halign(Gtk.Align.CENTER)
        dot.set_valign(Gtk.Align.CENTER)
        brand_icon = Gtk.Image.new_from_icon_name("security-high-symbolic")
        brand_icon.set_pixel_size(18)
        brand_icon.set_hexpand(True)
        brand_icon.set_vexpand(True)
        brand_icon.set_halign(Gtk.Align.CENTER)
        brand_icon.set_valign(Gtk.Align.CENTER)
        dot.append(brand_icon)
        brand.append(dot)

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        title = Gtk.Label(label=APP_NAME, xalign=0)
        title.add_css_class("purify-brand-title")
        tagline = Gtk.Label(label=APP_TAGLINE, xalign=0)
        tagline.add_css_class("purify-brand-tagline")
        tagline.set_ellipsize(3)  # Pango.EllipsizeMode.END
        text_col.append(title)
        text_col.append(tagline)
        brand.append(text_col)
        self.append(brand)

        # Navigation list
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.add_css_class("purify-scroll-clean")

        self._listbox = Gtk.ListBox()
        self._listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._listbox.add_css_class("purify-nav-list")
        self._listbox.connect("row-selected", self._handle_row_selected)

        for item in NAV_ITEMS:
            row = Gtk.ListBoxRow()
            row.add_css_class("purify-nav-row")
            row._page_id = item.page_id  # type: ignore[attr-defined]
            row.set_tooltip_text(item.label)

            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=11)
            inner.set_margin_start(8)
            inner.set_margin_end(8)
            inner.set_margin_top(6)
            inner.set_margin_bottom(6)

            icon = Gtk.Image.new_from_icon_name(item.icon_name)
            icon.set_pixel_size(16)
            lbl = Gtk.Label(label=item.label, xalign=0)
            lbl.set_hexpand(True)

            inner.append(icon)
            inner.append(lbl)
            row.set_child(inner)
            self._listbox.append(row)
            self._rows_by_id[item.page_id] = row

        scroll.set_child(self._listbox)
        self.append(scroll)

        # Footer subtle status pill
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.set_margin_start(16)
        footer.set_margin_end(16)
        footer.set_margin_top(10)
        footer.set_margin_bottom(14)

        self._mode_icon = Gtk.Image.new_from_icon_name("network-offline-symbolic")
        self._mode_icon.set_pixel_size(13)
        self._mode_icon.add_css_class("purify-muted")
        self._mode_label = Gtk.Label(label="Offline-first · Read-only scan", xalign=0)
        self._mode_label.add_css_class("purify-brand-tagline")
        footer.append(self._mode_icon)
        footer.append(self._mode_label)
        self.append(footer)

    def select_page(self, page_id: str) -> None:
        row = self._rows_by_id.get(page_id)
        if row is not None:
            self._listbox.select_row(row)

    def _handle_row_selected(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        page_id = getattr(row, "_page_id", None)
        if page_id:
            self._on_navigate(page_id)
