"""Animated segmented storage bar widget drawn with Cairo."""

from __future__ import annotations

import math
from typing import Sequence

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (0.4, 0.9, 0.77)
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
    )


def _rounded_rect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class SegmentedStorageBar(Gtk.DrawingArea):
    """Smoothly animated segmented horizontal storage bar."""

    def __init__(self, *, height: int = 18, reduced_motion: bool = False) -> None:
        super().__init__()
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

        self._segments: list[tuple[float, str]] = []  # (fraction, hex_color)
        self._progress = 1.0
        self._target_progress = 1.0
        self._anim_source_id: int | None = None
        self._reduced_motion = reduced_motion
        self._track_rgb = (0.145, 0.173, 0.212)

    def set_light_mode(self, is_light: bool) -> None:
        self._track_rgb = (0.87, 0.90, 0.94) if is_light else (0.145, 0.173, 0.212)
        self.queue_draw()

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = enabled

    def set_segments(self, segments: Sequence[tuple[float, str]], *, animate: bool = True) -> None:
        cleaned = [(max(0.0, float(f)), col) for f, col in segments if f > 0]
        total = sum(f for f, _ in cleaned)
        if total > 1.0:
            cleaned = [(f / total, col) for f, col in cleaned]
        self._segments = cleaned

        if not animate or self._reduced_motion:
            self._cancel_anim()
            self._progress = 1.0
            self.queue_draw()
            return

        self._cancel_anim()
        self._progress = 0.05
        self._target_progress = 1.0
        self._anim_source_id = GLib.timeout_add(16, self._tick)

    def _cancel_anim(self) -> None:
        if self._anim_source_id is not None:
            GLib.source_remove(self._anim_source_id)
            self._anim_source_id = None

    def _tick(self) -> bool:
        diff = self._target_progress - self._progress
        if abs(diff) < 0.01:
            self._progress = self._target_progress
            self._anim_source_id = None
            self.queue_draw()
            return False
        self._progress += diff * 0.18
        self.queue_draw()
        return True

    def _draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        if width <= 0 or height <= 0:
            return
        radius = height / 2.0

        # Background track
        cr.set_source_rgb(*self._track_rgb)
        _rounded_rect(cr, 0, 0, width, height, radius)
        cr.fill()

        if not self._segments:
            return

        # Clip to rounded track for crisp segment ends
        _rounded_rect(cr, 0, 0, width, height, radius)
        cr.clip()

        x = 0.0
        gap = 2.0
        for idx, (fraction, color_hex) in enumerate(self._segments):
            seg_w = width * fraction * self._progress
            if seg_w < 2.0:
                continue
            r, g, b = _hex_to_rgb(color_hex)
            cr.set_source_rgb(r, g, b)
            draw_w = seg_w - (gap if idx < len(self._segments) - 1 else 0.0)
            if draw_w > 0:
                cr.rectangle(x, 0, draw_w, height)
                cr.fill()
            x += seg_w
