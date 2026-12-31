"""Formatting utilities for sizes, counts, and timestamps."""

from __future__ import annotations

from datetime import datetime, timezone


def format_bytes(num_bytes: int | float | None, *, precision: int = 1) -> str:
    """Format a byte count using base-1000 SI units (matches Ubuntu disk tools)."""
    if num_bytes is None or num_bytes < 0:
        return "Unknown"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if value < 1000.0 or unit == "PB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.{precision}f} {unit}"
        value /= 1000.0
    return f"{value:.{precision}f} PB"


def format_relative_time(timestamp: float | None) -> str:
    """Return a concise human-readable relative time string."""
    if timestamp is None:
        return "Never scanned"
    now = datetime.now(timezone.utc).timestamp()
    delta = max(0, int(now - timestamp))
    if delta < 10:
        return "Just now"
    if delta < 60:
        return f"{delta}s ago"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    days = delta // 86400
    return f"{days}d ago"


def format_timestamp(timestamp: float | None) -> str:
    """Format a Unix timestamp as a compact local date/time string."""
    if timestamp is None:
        return "—"
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def format_duration(seconds: float | None) -> str:
    """Format an operation duration in seconds."""
    if seconds is None or seconds < 0:
        return "—"
    if seconds < 1:
        return f"{int(seconds * 1000)} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    mins, secs = divmod(int(seconds), 60)
    return f"{mins}m {secs}s"
