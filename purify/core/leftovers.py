"""Leftover Hunter: residual APT configs and conservative orphaned user data detection."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from purify.core.inventory import InstalledApp, PackageInfo
from purify.core.validation import is_valid_package_name, safe_dir_size

# Well-known desktop/system directories in ~/.config / ~/.local/share that are NEVER orphans.
PROTECTED_USER_DIRS: frozenset[str] = frozenset({
    "autostart",
    "dconf",
    "evolution",
    "fontconfig",
    "gnome-initial-setup-done",
    "gnome-session",
    "gnome-shell",
    "goa-1.0",
    "gtk-2.0",
    "gtk-3.0",
    "gtk-4.0",
    "ibus",
    "menus",
    "mime",
    "nautilus",
    "pulse",
    "purify",
    "session",
    "systemd",
    "Trash",
    "user-dirs.dirs",
    "user-dirs.locale",
    "xdg-terminals.list",
    "applications",
    "icons",
    "fonts",
    "themes",
    "keyrings",
    "gvfs-metadata",
    "flatpak",
    "pip",
    "uv",
    "snapd",
    "common",
})


@dataclass(frozen=True)
class LeftoverCandidate:
    item_id: str
    name: str
    path: str
    kind: str  # "apt-residual" | "snap-orphan" | "flatpak-orphan" | "user-data"
    confidence: str  # "Confirmed residual" | "Possible orphan"
    reason: str
    size_bytes: int
    modified_ts: float = 0.0
    package_name: str = ""
    requires_auth: bool = False


@dataclass(frozen=True)
class LeftoverScanResult:
    candidates: list[LeftoverCandidate] = field(default_factory=list)
    total_bytes: int = 0
    warnings: list[str] = field(default_factory=list)


def _known_identifiers(apps: Iterable[InstalledApp], packages: Iterable[PackageInfo]) -> set[str]:
    known: set[str] = set()
    for p in packages:
        if p.status == "installed":
            known.add(p.name.lower())
    for a in apps:
        for val in (a.app_id, a.package_name, a.name):
            v = val.strip().lower()
            if not v:
                continue
            known.add(v)
            known.add(v.replace(" ", "-"))
            known.add(v.replace(" ", ""))
            if "_" in v:
                known.add(v.split("_", 1)[0])
            if "." in v:
                known.add(v.rsplit(".", 1)[-1])
    return known


def _installed_snap_names() -> set[str] | None:
    snap_bin = shutil.which("snap")
    if not snap_bin:
        return None
    try:
        proc = subprocess.run(
            [snap_bin, "list"],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return {line.split()[0].lower() for line in proc.stdout.splitlines()[1:] if line.strip()}
    except (OSError, subprocess.SubprocessError):
        return None


def _installed_flatpak_ids() -> set[str] | None:
    fp_bin = shutil.which("flatpak")
    if not fp_bin:
        return None
    try:
        proc = subprocess.run(
            [fp_bin, "list", "--columns=application"],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return {line.strip().lower() for line in proc.stdout.splitlines() if line.strip()}
    except (OSError, subprocess.SubprocessError):
        return None


def _live_apt_residual_packages() -> list[str] | None:
    """Query dpkg-query directly for live residual-config (`rc`) packages (never stale)."""
    dq = shutil.which("dpkg-query")
    if not dq:
        return None
    try:
        proc = subprocess.run(
            [dq, "-W", "-f=${db:Status-Abbrev}\t${Package}\n"],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode != 0:
            return None
        res: list[str] = []
        for line in proc.stdout.splitlines():
            parts = line.split("\t", 1)
            if len(parts) == 2 and parts[0].strip().startswith("rc"):
                pkg = parts[1].strip()
                if is_valid_package_name(pkg):
                    res.append(pkg)
        return res
    except (OSError, subprocess.SubprocessError):
        return None


def scan_leftovers(
    *,
    apps: Iterable[InstalledApp],
    packages: Iterable[PackageInfo],
    excluded_paths: Iterable[str] = (),
    home: Path | None = None,
    check_system_tools: bool = True,
) -> LeftoverScanResult:
    """Detect residual APT configs and conservative orphaned user folders (read-only)."""
    h = home or Path.home()
    excluded = {str(Path(p)) for p in excluded_paths}
    candidates: list[LeftoverCandidate] = []
    warnings: list[str] = []

    # 1. Confirmed residual APT package configs (rc state) — prefer live dpkg-query
    live_residuals = _live_apt_residual_packages() if check_system_tools else None
    if live_residuals is not None:
        residual_names = live_residuals
    else:
        residual_names = [p.name for p in packages if p.status == "residual-config"]

    for pkg_name in residual_names:
        if pkg_name in excluded:
            continue
        candidates.append(
            LeftoverCandidate(
                item_id=f"apt-rc:{pkg_name}",
                name=pkg_name,
                path=f"APT residual config ({pkg_name})",
                kind="apt-residual",
                confidence="Confirmed residual",
                reason="Package was removed earlier, leaving system configuration files behind.",
                size_bytes=0,
                package_name=pkg_name,
                requires_auth=True,
            )
        )

    # 2. Orphaned ~/snap/<name> folders (only when snap list succeeds)
    snap_root = h / "snap"
    if check_system_tools and snap_root.is_dir() and not snap_root.is_symlink():
        installed_snaps = _installed_snap_names()
        if installed_snaps is not None:
            for entry in sorted(snap_root.iterdir()):
                if not entry.is_dir() or entry.is_symlink():
                    continue
                if entry.name.lower() in installed_snaps or entry.name in PROTECTED_USER_DIRS:
                    continue
                if str(entry) in excluded:
                    continue
                sz, _cnt, _p = safe_dir_size(entry, max_entries=15_000, max_depth=6)
                mtime = entry.stat().st_mtime if entry.exists() else 0.0
                candidates.append(
                    LeftoverCandidate(
                        item_id=f"snap:{entry.name}",
                        name=entry.name,
                        path=str(entry),
                        kind="snap-orphan",
                        confidence="Possible orphan",
                        reason="Directory exists in ~/snap, but no matching Snap package is currently installed.",
                        size_bytes=sz,
                        modified_ts=mtime,
                    )
                )

    # 3. Orphaned ~/.var/app/<app_id> folders (only when flatpak list succeeds)
    fp_root = h / ".var" / "app"
    if check_system_tools and fp_root.is_dir() and not fp_root.is_symlink():
        installed_fps = _installed_flatpak_ids()
        if installed_fps is not None:
            for entry in sorted(fp_root.iterdir()):
                if not entry.is_dir() or entry.is_symlink():
                    continue
                if entry.name.lower() in installed_fps or entry.name in PROTECTED_USER_DIRS:
                    continue
                if str(entry) in excluded:
                    continue
                sz, _cnt, _p = safe_dir_size(entry, max_entries=15_000, max_depth=6)
                mtime = entry.stat().st_mtime if entry.exists() else 0.0
                candidates.append(
                    LeftoverCandidate(
                        item_id=f"flatpak:{entry.name}",
                        name=entry.name,
                        path=str(entry),
                        kind="flatpak-orphan",
                        confidence="Possible orphan",
                        reason="Directory exists in ~/.var/app, but no matching Flatpak app is currently installed.",
                        size_bytes=sz,
                        modified_ts=mtime,
                    )
                )

    # 4. Very conservative check in ~/.config and ~/.local/share for uninstalled app folders
    known = _known_identifiers(apps, packages)
    if known:
        for base in (h / ".config", h / ".local" / "share"):
            if not base.is_dir() or base.is_symlink():
                continue
            try:
                entries = sorted(base.iterdir())
            except OSError:
                warnings.append(f"Could not read {base}.")
                continue
            for entry in entries:
                if not entry.is_dir() or entry.is_symlink():
                    continue
                name = entry.name
                low = name.lower()
                if name in PROTECTED_USER_DIRS or name.startswith("."):
                    continue
                if str(entry) in excluded:
                    continue
                # Conservative: skip if any known identifier matches exact or substring
                if low in known or any(len(k) >= 4 and (k == low or low == f"{k}-config") for k in known):
                    continue
                # Only surface non-trivial folders (>= 64 KB) to avoid noise
                sz, _cnt, _p = safe_dir_size(entry, max_entries=10_000, max_depth=5)
                if sz < 64 * 1024:
                    continue
                try:
                    mtime = entry.stat().st_mtime
                except OSError:
                    mtime = 0.0
                candidates.append(
                    LeftoverCandidate(
                        item_id=f"user:{entry}",
                        name=name,
                        path=str(entry),
                        kind="user-data",
                        confidence="Possible orphan",
                        reason=f"No exact match found among installed apps/packages inside {base.name}. Review carefully before removing.",
                        size_bytes=sz,
                        modified_ts=mtime,
                    )
                )

    candidates.sort(key=lambda c: (0 if c.kind == "apt-residual" else 1, -c.size_bytes, c.name.lower()))
    total = sum(c.size_bytes for c in candidates)
    return LeftoverScanResult(candidates=candidates, total_bytes=total, warnings=warnings)


def purge_apt_residual(pkg_name: str) -> tuple[bool, bool, str]:
    """Purge a single validated residual APT package config via pkexec dpkg --purge.

    Returns (success, cancelled, message).
    """
    if not is_valid_package_name(pkg_name):
        return False, False, f"Invalid package name: {pkg_name}"
    pkexec = shutil.which("pkexec")
    dpkg = shutil.which("dpkg")
    if not pkexec or not dpkg:
        return False, False, "pkexec or dpkg is unavailable."
    try:
        proc = subprocess.run(
            [pkexec, dpkg, "--purge", pkg_name],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, False, str(exc)

    if proc.returncode in (126, 127):
        return False, True, "Authentication was cancelled."
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or f"dpkg exited {proc.returncode}").strip()
        return False, False, msg[:240]

    # Verify package is no longer in `rc` state.
    live = _live_apt_residual_packages()
    if live is not None and pkg_name in live:
        return False, False, f"Residual config for '{pkg_name}' is still present after purge."
    return True, False, f"Purged residual config for {pkg_name}."
