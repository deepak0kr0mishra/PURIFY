"""Read-only installed application and package discovery."""

from __future__ import annotations

import configparser
import os
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class InstalledApp:
    app_id: str
    name: str
    source: str  # "APT" | "Snap" | "Flatpak" | "AppImage" | "Desktop" | "Manual"
    version: str = "Unknown"
    available_version: str = ""
    description: str = ""
    install_path: str = ""
    size_bytes: int | None = None
    icon_name: str = "application-x-executable-symbolic"
    package_name: str = ""
    is_system: bool = False
    has_update: bool = False


@dataclass(frozen=True)
class PackageInfo:
    name: str
    version: str
    candidate_version: str
    architecture: str
    source: str
    installed_size_bytes: int
    status: str  # "installed" | "residual-config"
    is_auto_installed: bool
    is_essential: bool
    is_protected: bool
    is_upgradable: bool
    is_autoremove_candidate: bool
    section: str = ""
    priority: str = ""
    summary: str = ""
    protection_reason: str = ""


@dataclass(frozen=True)
class InventorySnapshot:
    apps: list[InstalledApp] = field(default_factory=list)
    packages: list[PackageInfo] = field(default_factory=list)
    update_count: int = 0
    autoremove_count: int = 0
    residual_config_count: int = 0
    duplicate_candidates: list[tuple[str, list[InstalledApp]]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


_DESKTOP_DIRS = (
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path.home() / ".local" / "share" / "applications",
    Path("/var/lib/snapd/desktop/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
)


def _detect_source_from_desktop(desktop_path: Path, exec_cmd: str) -> str:
    p_str = str(desktop_path)
    if "/snapd/" in p_str or exec_cmd.startswith("/snap/"):
        return "Snap"
    if "/flatpak/" in p_str or "flatpak run " in exec_cmd:
        return "Flatpak"
    if ".AppImage" in exec_cmd or ".appimage" in exec_cmd.lower():
        return "AppImage"
    if p_str.startswith(str(Path.home())) or exec_cmd.strip().strip('"').startswith("/opt/"):
        return "Manual"
    return "APT"


def scan_desktop_applications() -> list[InstalledApp]:
    """Discover user-facing GUI applications from standard XDG .desktop files."""
    seen_ids: set[str] = set()
    apps: list[InstalledApp] = []

    for directory in _DESKTOP_DIRS:
        if not directory.is_dir():
            continue
        try:
            entries = sorted(directory.glob("*.desktop"))
        except OSError:
            continue
        for desktop_file in entries:
            app_id = desktop_file.stem
            if app_id in seen_ids:
                continue
            parser = configparser.ConfigParser(interpolation=None)
            try:
                parser.read(desktop_file, encoding="utf-8")
            except (configparser.Error, OSError, UnicodeDecodeError):
                continue
            if not parser.has_section("Desktop Entry"):
                continue
            entry = parser["Desktop Entry"]
            if entry.get("NoDisplay", "").lower() == "true":
                continue
            if entry.get("Hidden", "").lower() == "true":
                continue
            name = entry.get("Name", "").strip()
            if not name:
                continue
            exec_cmd = entry.get("Exec", "").strip()
            source = _detect_source_from_desktop(desktop_file, exec_cmd)
            icon_name = entry.get("Icon", "").strip() or "application-x-executable-symbolic"
            comment = entry.get("Comment", "").strip()
            is_system = str(desktop_file).startswith("/usr/share/applications")

            seen_ids.add(app_id)
            apps.append(
                InstalledApp(
                    app_id=app_id,
                    name=name,
                    source=source,
                    description=comment,
                    install_path=str(desktop_file),
                    icon_name=icon_name,
                    package_name=app_id if source in ("Snap", "Flatpak") else "",
                    is_system=is_system,
                )
            )

    apps.sort(key=lambda a: a.name.lower())
    return apps


def scan_apt_packages() -> tuple[list[PackageInfo], int, int, int, list[str]]:
    """Read APT package inventory using python3-apt (read-only, offline-safe).

    Returns (packages, upgradable_count, autoremove_count, residual_config_count, warnings).
    """
    warnings: list[str] = []
    try:
        import apt  # type: ignore[import-untyped]
    except ImportError:
        warnings.append("python3-apt is not installed; APT package metadata unavailable.")
        return [], 0, 0, 0, warnings

    packages: list[PackageInfo] = []
    upgradable_count = 0
    autoremove_count = 0
    residual_count = 0

    try:
        cache = apt.Cache()
    except Exception as exc:  # pragma: no cover - defensive for locked/corrupt cache
        warnings.append(f"Could not open APT cache: {exc}")
        return [], 0, 0, 0, warnings

    for pkg in cache:
        try:
            is_installed = pkg.is_installed
            is_residual = getattr(pkg, "has_config_files", False) and not is_installed
            if not is_installed and not is_residual:
                continue

            installed = pkg.installed
            candidate = pkg.candidate
            priority = (installed.priority if installed else "") or ""
            section = (installed.section if installed else "") or ""
            is_essential = bool(pkg.essential)
            is_protected = (
                is_essential
                or priority == "required"
                or pkg.name in {"apt", "dpkg", "systemd", "ubuntu-desktop", "ubuntu-minimal", "sudo", "gdm3"}
                or pkg.name.startswith(("linux-image-", "grub-"))
            )
            reason = ""
            if is_essential:
                reason = "Debian Essential flag"
            elif priority == "required":
                reason = "Priority: required"
            elif pkg.name.startswith("linux-image-"):
                reason = "Installed kernel package"
            elif pkg.name.startswith("grub-"):
                reason = "Bootloader component"
            elif is_protected:
                reason = "Core Ubuntu system package"

            upgradable = bool(is_installed and pkg.is_upgradable)
            auto_rem = bool(is_installed and pkg.is_auto_removable)
            if upgradable:
                upgradable_count += 1
            if auto_rem:
                autoremove_count += 1
            if is_residual:
                residual_count += 1

            installed_size = int(getattr(installed, "installed_size", 0) or 0)
            packages.append(
                PackageInfo(
                    name=pkg.name,
                    version=installed.version if installed else "—",
                    candidate_version=candidate.version if candidate else "",
                    architecture=pkg.architecture() or "all",
                    source="APT",
                    installed_size_bytes=installed_size,
                    status="installed" if is_installed else "residual-config",
                    is_auto_installed=bool(pkg.is_auto_installed),
                    is_essential=is_essential,
                    is_protected=is_protected,
                    is_upgradable=upgradable,
                    is_autoremove_candidate=auto_rem,
                    section=section,
                    priority=priority,
                    summary=(installed.summary if installed else "") or "",
                    protection_reason=reason,
                )
            )
        except Exception:
            continue

    packages.sort(key=lambda p: p.name.lower())
    return packages, upgradable_count, autoremove_count, residual_count, warnings


def scan_snap_names() -> list[str]:
    """Return installed snap package names via read-only `snap list` if available."""
    snap_bin = shutil.which("snap")
    if not snap_bin:
        return []
    try:
        proc = subprocess.run(
            [snap_bin, "list"],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode != 0:
            return []
        lines = proc.stdout.splitlines()[1:]
        return [line.split()[0] for line in lines if line.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def scan_flatpak_ids() -> list[str]:
    """Return installed Flatpak app IDs via read-only `flatpak list` if available."""
    flatpak_bin = shutil.which("flatpak")
    if not flatpak_bin:
        return []
    try:
        proc = subprocess.run(
            [flatpak_bin, "list", "--app", "--columns=application"],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode != 0:
            return []
        return [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def detect_duplicate_candidates(apps: list[InstalledApp]) -> list[tuple[str, list[InstalledApp]]]:
    """Identify potential duplicate apps sharing a normalized display name across sources."""
    counts = Counter(app.name.strip().lower() for app in apps if app.name.strip())
    duplicates: list[tuple[str, list[InstalledApp]]] = []
    for norm_name, cnt in counts.items():
        if cnt < 2:
            continue
        group = [a for a in apps if a.name.strip().lower() == norm_name]
        if len({g.source for g in group}) >= 2 or len(group) >= 2:
            duplicates.append((group[0].name, group))
    duplicates.sort(key=lambda pair: pair[0].lower())
    return duplicates


def collect_inventory() -> InventorySnapshot:
    """Run a complete read-only inventory pass (safe to run on a worker thread)."""
    apps = scan_desktop_applications()
    packages, upd_count, auto_count, res_count, warnings = scan_apt_packages()
    duplicates = detect_duplicate_candidates(apps)
    return InventorySnapshot(
        apps=apps,
        packages=packages,
        update_count=upd_count,
        autoremove_count=auto_count,
        residual_config_count=res_count,
        duplicate_candidates=duplicates,
        warnings=warnings,
    )
