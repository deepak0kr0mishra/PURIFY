"""Reusable card, chip, and empty-state builder helpers."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


def make_chip(label: str, variant: str = "neutral") -> Gtk.Label:
    """Create a compact semantic status chip (never relies on color alone)."""
    chip = Gtk.Label(label=label)
    chip.add_css_class("purify-chip")
    chip.add_css_class(f"purify-chip-{variant}")
    chip.set_valign(Gtk.Align.CENTER)
    return chip


def make_empty_state(
    icon_name: str,
    title: str,
    subtitle: str,
    *,
    action_label: str | None = None,
    on_action=None,
) -> Gtk.Box:
    """Create a calm, consistent empty/error/offline state panel."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.set_halign(Gtk.Align.CENTER)
    box.set_valign(Gtk.Align.CENTER)
    box.set_margin_top(48)
    box.set_margin_bottom(48)
    box.set_margin_start(24)
    box.set_margin_end(24)

    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.set_pixel_size(48)
    icon.add_css_class("purify-empty-icon")
    box.append(icon)

    title_lbl = Gtk.Label(label=title)
    title_lbl.add_css_class("purify-stat-value")
    title_lbl.set_wrap(True)
    title_lbl.set_justify(Gtk.Justification.CENTER)
    box.append(title_lbl)

    sub_lbl = Gtk.Label(label=subtitle)
    sub_lbl.add_css_class("purify-page-subtitle")
    sub_lbl.set_wrap(True)
    sub_lbl.set_max_width_chars(56)
    sub_lbl.set_justify(Gtk.Justification.CENTER)
    box.append(sub_lbl)

    if action_label and on_action is not None:
        btn = Gtk.Button(label=action_label)
        btn.add_css_class("purify-btn-secondary")
        btn.set_halign(Gtk.Align.CENTER)
        btn.set_margin_top(6)
        btn.connect("clicked", lambda _b: on_action())
        box.append(btn)

    return box


def make_page_header(title: str, subtitle: str, trailing: Gtk.Widget | None = None) -> Gtk.Box:
    """Create a consistent page header with title, subtitle, and optional actions."""
    header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
    header.set_margin_bottom(6)

    text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    text_col.set_hexpand(True)

    title_lbl = Gtk.Label(label=title, xalign=0)
    title_lbl.add_css_class("purify-page-title")
    text_col.append(title_lbl)

    sub_lbl = Gtk.Label(label=subtitle, xalign=0)
    sub_lbl.add_css_class("purify-page-subtitle")
    sub_lbl.set_wrap(True)
    text_col.append(sub_lbl)

    header.append(text_col)
    if trailing is not None:
        trailing.set_valign(Gtk.Align.CENTER)
        header.append(trailing)
    return header


def make_stat_card(
    label: str,
    value: str,
    *,
    icon_name: str,
    hint: str = "",
    accent_class: str = "",
) -> tuple[Gtk.Box, Gtk.Label, Gtk.Label]:
    """Create a compact secondary KPI card. Returns (card, value_label, hint_label)."""
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    card.add_css_class("purify-card-interactive")
    card.set_hexpand(True)

    top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    badge = Gtk.Box()
    badge.add_css_class("purify-icon-badge")
    badge.set_halign(Gtk.Align.CENTER)
    badge.set_valign(Gtk.Align.CENTER)
    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.set_pixel_size(18)
    if accent_class:
        icon.add_css_class(accent_class)
    icon.set_halign(Gtk.Align.CENTER)
    icon.set_valign(Gtk.Align.CENTER)
    icon.set_hexpand(True)
    icon.set_vexpand(True)
    badge.append(icon)
    top.append(badge)

    lbl = Gtk.Label(label=label, xalign=0)
    lbl.add_css_class("purify-stat-label")
    lbl.set_wrap(True)
    lbl.set_hexpand(True)
    top.append(lbl)
    card.append(top)

    val_lbl = Gtk.Label(label=value, xalign=0)
    val_lbl.add_css_class("purify-stat-value")
    card.append(val_lbl)

    hint_lbl = Gtk.Label(label=hint, xalign=0)
    hint_lbl.add_css_class("purify-brand-tagline")
    hint_lbl.set_wrap(True)
    card.append(hint_lbl)

    return card, val_lbl, hint_lbl
