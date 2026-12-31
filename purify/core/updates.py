"""Unified Update Center backend for APT, Snap, and Flatpak."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field

from purify.core.inventory import PackageInfo
from purify.core.validation import (
    is_valid_flatpak_id,
    is_valid_package_name,
    is_valid_snap_name,
)


@dataclass(frozen=True)
class UpdateItem:
    item_id: str
    name: str
    source: str  # "APT" | "Snap" | "Flatpak"
    installed_version: str
    available_version: str
    requires_auth: bool
    summary: str = ""


@dataclass(frozen=True)
class UpdateScanResult:
    items: list[UpdateItem] = field(default_factory=list)
    offline: bool = False
    warnings: list[str] = field(default_factory=list)


def scan_updates(
    *,
    packages: list[PackageInfo],
    offline_mode: bool = True,
) -> UpdateScanResult:
    """Collect available updates across local APT metadata and (if online) Snap/Flatpak."""
    items: list[UpdateItem] = []
    warnings: list[str] = []

    # APT upgradable packages come from local cached metadata (works offline!)
    for pkg in packages:
        if pkg.is_upgradable and pkg.status == "installed":
            items.append(
                UpdateItem(
                    item_id=pkg.name,
                    name=pkg.name,
                    source="APT",
                    installed_version=pkg.version,
                    available_version=pkg.candidate_version or "Newer",
                    requires_auth=True,
                    summary=pkg.summary,
                )
            )

    if offline_mode:
        return UpdateScanResult(items=items, offline=True, warnings=warnings)

    # Snap refresh --list
    snap_bin = shutil.which("snap")
    if snap_bin:
        try:
            proc = subprocess.run(
                [snap_bin, "refresh", "--list"],
                capture_output=True,
                text=True,
                timeout=12,
                check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines()[1:]:
                    parts = line.split()
                    if len(parts) >= 2 and is_valid_snap_name(parts[0]):
                        items.append(
                            UpdateItem(
                                item_id=parts[0],
                                name=parts[0],
                                source="Snap",
                                installed_version="Installed",
                                available_version=parts[1],
                                requires_auth=True,
                            )
                        )
        except (OSError, subprocess.SubprocessError) as exc:
            warnings.append(f"Snap update check failed: {exc}")

    # Flatpak remote-ls --updates
    fp_bin = shutil.which("flatpak")
    if fp_bin:
        try:
            proc = subprocess.run(
                [fp_bin, "remote-ls", "--updates", "--columns=application,version"],
                capture_output=True,
                text=True,
                timeout=12,
                check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    parts = line.split("\t")
                    if not parts:
                        continue
                    app_id = parts[0].strip()
                    ver = parts[1].strip() if len(parts) > 1 else "Newer"
                    if is_valid_flatpak_id(app_id):
                        items.append(
                            UpdateItem(
                                item_id=app_id,
                                name=app_id.rsplit(".", 1)[-1],
                                source="Flatpak",
                                installed_version="Installed",
                                available_version=ver,
                                requires_auth=False,
                            )
                        )
        except (OSError, subprocess.SubprocessError) as exc:
            warnings.append(f"Flatpak update check failed: {exc}")

    items.sort(key=lambda u: (u.source, u.name.lower()))
    return UpdateScanResult(items=items, offline=False, warnings=warnings)


def apply_update(item: UpdateItem) -> tuple[bool, bool, str]:
    """Apply a single validated update. Returns (success, cancelled, message)."""
    if item.source == "APT":
        if not is_valid_package_name(item.item_id):
            return False, False, f"Invalid APT package name: {item.item_id}"
        pkexec = shutil.which("pkexec")
        apt_get = shutil.which("apt-get")
        if not pkexec or not apt_get:
            return False, False, "pkexec or apt-get is unavailable."
        cmd = [pkexec, apt_get, "install", "--only-upgrade", "-y", item.item_id]
    elif item.source == "Snap":
        if not is_valid_snap_name(item.item_id):
            return False, False, f"Invalid Snap name: {item.item_id}"
        pkexec = shutil.which("pkexec")
        snap_bin = shutil.which("snap")
        if not pkexec or not snap_bin:
            return False, False, "pkexec or snap is unavailable."
        cmd = [pkexec, snap_bin, "refresh", item.item_id]
    elif item.source == "Flatpak":
        if not is_valid_flatpak_id(item.item_id):
            return False, False, f"Invalid Flatpak ID: {item.item_id}"
        fp_bin = shutil.which("flatpak")
        if not fp_bin:
            return False, False, "flatpak is unavailable."
        cmd = [fp_bin, "update", "-y", item.item_id]
    else:
        return False, False, f"Unsupported update source: {item.source}"

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, False, str(exc)

    if proc.returncode in (126, 127):
        return False, True, "Authentication was cancelled."
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or f"Command exited {proc.returncode}").strip()
        return False, False, msg[:260]
    return True, False, f"Updated {item.name} ({item.source})."
