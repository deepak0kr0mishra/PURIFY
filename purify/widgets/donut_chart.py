"""Clean Cairo donut chart widget for storage breakdown."""

from __future__ import annotations

import math
from typing import Sequence

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (0.4, 0.9, 0.77)
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
    )


class StorageDonutChart(Gtk.DrawingArea):
    """Lightweight Cairo ring chart with centered metric text."""

    def __init__(self, *, size: int = 190) -> None:
        super().__init__()
        self.set_content_width(size)
        self.set_content_height(size)
        self.set_draw_func(self._draw)

        self._slices: list[tuple[float, str]] = []
        self._center_primary = "—"
        self._center_secondary = ""
        self._is_light = False

    def set_light_mode(self, is_light: bool) -> None:
        self._is_light = is_light
        self.queue_draw()

    def set_data(
        self,
        slices: Sequence[tuple[float, str]],
        *,
        center_primary: str,
        center_secondary: str = "",
    ) -> None:
        total = sum(max(0.0, float(v)) for v, _ in slices)
        if total > 0:
            self._slices = [(max(0.0, float(v)) / total, col) for v, col in slices if v > 0]
        else:
            self._slices = []
        self._center_primary = center_primary
        self._center_secondary = center_secondary
        self.queue_draw()

    def _draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        cx = width / 2.0
        cy = height / 2.0
        thickness = max(14.0, min(width, height) * 0.12)
        radius = min(width, height) / 2.0 - thickness / 2.0 - 6.0
        if radius <= 8:
            return

        # Track ring
        track_rgb = (0.87, 0.90, 0.94) if self._is_light else (0.145, 0.173, 0.212)
        cr.set_line_width(thickness)
        cr.set_source_rgb(*track_rgb)
        cr.arc(cx, cy, radius, 0, 2 * math.pi)
        cr.stroke()

        # Data arcs
        start = -math.pi / 2.0
        gap = 0.028 if len(self._slices) > 1 else 0.0
        for fraction, color_hex in self._slices:
            sweep = fraction * 2 * math.pi
            if sweep <= gap:
                continue
            r, g, b = _hex_to_rgb(color_hex)
            cr.set_source_rgb(r, g, b)
            cr.arc(cx, cy, radius, start, start + sweep - gap)
            cr.stroke()
            start += sweep

        # Center text
        fg_primary = (0.08, 0.09, 0.12) if self._is_light else (0.95, 0.96, 0.97)
        fg_secondary = (0.33, 0.38, 0.44) if self._is_light else (0.63, 0.66, 0.71)

        cr.select_font_face("Sans", 0, 1)  # bold
        cr.set_font_size(22)
        ext = cr.text_extents(self._center_primary)
        cr.set_source_rgb(*fg_primary)
        cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, cy + (4 if self._center_secondary else ext.height / 2.0 - 2))
        cr.show_text(self._center_primary)

        if self._center_secondary:
            cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(11.5)
            ext2 = cr.text_extents(self._center_secondary)
            cr.set_source_rgb(*fg_secondary)
            cr.move_to(cx - ext2.width / 2.0 - ext2.x_bearing, cy + 20)
            cr.show_text(self._center_secondary)
