"""Real filesystem metrics and honest storage breakdown."""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from purify.core.validation import safe_dir_size


@dataclass(frozen=True)
class DiskStats:
    mount_point: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent_used: float


@dataclass(frozen=True)
class StorageSlice:
    key: str
    label: str
    size_bytes: int
    color_hex: str
    note: str = ""
    partial: bool = False


@dataclass(frozen=True)
class SystemOverviewSnapshot:
    timestamp: float
    disk: DiskStats
    app_count: int
    package_count: int
    update_count: int | None
    autoremove_count: int | None
    residual_config_count: int | None
    duplicate_candidate_count: int
    reclaimable_bytes: int
    largest_cache_name: str
    largest_cache_bytes: int
    breakdown: list[StorageSlice] = field(default_factory=list)
    partial_errors: list[str] = field(default_factory=list)
    status_message: str = "Scan complete."


def read_disk_stats(path: str | Path = "/") -> DiskStats:
    """Read real filesystem capacity using os/shutil."""
    target = Path(path)
    usage = shutil.disk_usage(target)
    total = int(usage.total)
    used = int(usage.used)
    free = int(usage.free)
    pct = (used / total * 100.0) if total > 0 else 0.0
    return DiskStats(
        mount_point=str(target),
        total_bytes=total,
        used_bytes=used,
        free_bytes=free,
        percent_used=pct,
    )


def compute_storage_breakdown(
    disk: DiskStats,
    *,
    apt_cache_bytes: int = 0,
    dev_cache_bytes: int = 0,
    temp_cache_bytes: int = 0,
    user_cache_bytes: int = 0,
    home_bytes: int | None = None,
) -> list[StorageSlice]:
    """Build an honest storage breakdown without claiming overlapping paths are exact."""
    home = Path.home()
    partial_flags: dict[str, bool] = {}

    if home_bytes is None:
        h_size, _h_cnt, h_part = safe_dir_size(home, max_entries=60_000, max_depth=8)
        home_bytes = h_size
        partial_flags["user_files"] = h_part

    # Measure /usr (system software) quickly with bounded scan
    sys_size, _s_cnt, s_part = safe_dir_size(Path("/usr"), max_entries=40_000, max_depth=5)
    partial_flags["system"] = s_part

    # Subtract measured caches from home_bytes so we do not double-count user caches.
    net_user_files = max(0, home_bytes - dev_cache_bytes - user_cache_bytes)
    accounted = sys_size + net_user_files + dev_cache_bytes + temp_cache_bytes + apt_cache_bytes
    unclassified = max(0, disk.used_bytes - accounted)

    return [
        StorageSlice(
            key="system",
            label="System software (/usr)",
            size_bytes=sys_size,
            color_hex="#7C9CFF",
            note="Read-only bounded scan of /usr",
            partial=partial_flags.get("system", False),
        ),
        StorageSlice(
            key="user_files",
            label="User files & apps (~)",
            size_bytes=net_user_files,
            color_hex="#65E6C4",
            note="Home directory excluding measured caches",
            partial=partial_flags.get("user_files", False),
        ),
        StorageSlice(
            key="dev_caches",
            label="Developer caches",
            size_bytes=dev_cache_bytes,
            color_hex="#F4C66B",
            note="Detected package-manager and build caches",
        ),
        StorageSlice(
            key="temp_data",
            label="Temporary & APT cache",
            size_bytes=temp_cache_bytes + apt_cache_bytes + user_cache_bytes,
            color_hex="#F47777",
            note="Thumbnails, /var/cache/apt/archives, and temp caches",
        ),
        StorageSlice(
            key="other",
            label="Other / unclassified",
            size_bytes=unclassified,
            color_hex="#475569",
            note="System data, containers, logs, or locations not scanned",
            partial=True,
        ),
    ]


def quick_host_summary() -> dict[str, str]:
    """Read lightweight OS / kernel / host metadata without spawning slow commands."""
    pretty = "Ubuntu Linux"
    os_release = Path("/etc/os-release")
    try:
        for line in os_release.read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                pretty = line.split("=", 1)[1].strip().strip('"')
                break
    except OSError:
        pass
    return {
        "os": pretty,
        "kernel": os.uname().release,
        "arch": os.uname().machine,
        "hostname": os.uname().nodename,
        "timestamp": str(int(time.time())),
    }
