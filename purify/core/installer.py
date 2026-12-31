"""Self-contained user-level installation paths and safe uninstall logic."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from purify import APP_ID


@dataclass(frozen=True)
class InstallPaths:
    app_dir: Path
    launcher: Path
    desktop_entry: Path
    icon_file: Path
    config_dir: Path
    data_dir: Path
    history_db: Path


def get_install_paths(*, home: Path | None = None) -> InstallPaths:
    """Return the exact XDG user-level paths for a standalone PURIFY install."""
    h = home or Path.home()
    xdg_data = Path(os.environ["XDG_DATA_HOME"]) if (home is None and os.environ.get("XDG_DATA_HOME")) else h / ".local" / "share"
    xdg_config = Path(os.environ["XDG_CONFIG_HOME"]) if (home is None and os.environ.get("XDG_CONFIG_HOME")) else h / ".config"
    data_dir = xdg_data / "purify"
    return InstallPaths(
        app_dir=data_dir / "app",
        launcher=h / ".local" / "bin" / "purify",
        desktop_entry=xdg_data / "applications" / f"{APP_ID}.desktop",
        icon_file=xdg_data / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg",
        config_dir=xdg_config / "purify",
        data_dir=data_dir,
        history_db=data_dir / "history.db",
    )


def is_installed(*, paths: InstallPaths | None = None) -> bool:
    """Return True if a standalone copy of PURIFY is installed in user XDG dirs."""
    p = paths or get_install_paths()
    return (p.app_dir / "purify").is_dir() or p.desktop_entry.exists() or p.launcher.exists()


def _safe_remove_file(target: Path) -> bool:
    """Remove a single file or symlink without following symlinks."""
    if not target.exists() and not target.is_symlink():
        return False
    target.unlink()
    return True


def _safe_remove_dir(target: Path, *, expected_name: str) -> bool:
    """Safely remove a dedicated PURIFY directory after strict sanity checks."""
    if not target.exists() and not target.is_symlink():
        return False
    if target.name != expected_name:
        raise ValueError(f"Refusing to remove unexpected directory: {target}")
    if target.is_symlink():
        target.unlink()
        return True
    shutil.rmtree(target)
    return True


def uninstall_self(
    *,
    remove_user_data: bool = False,
    paths: InstallPaths | None = None,
    refresh_desktop_db: bool = True,
) -> tuple[list[str], list[str]]:
    """Remove the standalone PURIFY installation cleanly.

    Returns (removed_paths, errors). Never touches anything outside PURIFY's
    exact XDG install locations.
    """
    p = paths or get_install_paths()
    removed: list[str] = []
    errors: list[str] = []

    for label, fn in (
        (str(p.desktop_entry), lambda: _safe_remove_file(p.desktop_entry)),
        (str(p.launcher), lambda: _safe_remove_file(p.launcher)),
        (str(p.icon_file), lambda: _safe_remove_file(p.icon_file)),
        (str(p.app_dir), lambda: _safe_remove_dir(p.app_dir, expected_name="app")),
    ):
        try:
            if fn():
                removed.append(label)
        except OSError as exc:
            errors.append(f"{label}: {exc}")

    if remove_user_data:
        for label, fn in (
            (str(p.history_db), lambda: _safe_remove_file(p.history_db)),
            (str(p.config_dir), lambda: _safe_remove_dir(p.config_dir, expected_name="purify")),
        ):
            try:
                if fn():
                    removed.append(label)
            except OSError as exc:
                errors.append(f"{label}: {exc}")

    # Clean up empty data_dir if nothing remains inside it
    try:
        if p.data_dir.is_dir() and not any(p.data_dir.iterdir()):
            p.data_dir.rmdir()
            removed.append(str(p.data_dir))
    except OSError:
        pass

    if refresh_desktop_db:
        update_db = shutil.which("update-desktop-database")
        if update_db and p.desktop_entry.parent.is_dir():
            try:
                subprocess.run(
                    [update_db, str(p.desktop_entry.parent)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

    return removed, errors
