"""Strict path and identifier validation utilities."""

from __future__ import annotations

import os
import re
from pathlib import Path

_SAFE_PKG_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-:]*$")
_SAFE_SNAP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9\-]*$")
_SAFE_FLATPAK_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")

VIRTUAL_FILESYSTEM_PREFIXES = (
    "/proc",
    "/sys",
    "/dev",
    "/run",
    "/snap",
)


def is_valid_package_name(name: str) -> bool:
    """Validate a Debian/APT package identifier."""
    if not name or len(name) > 200:
        return False
    return bool(_SAFE_PKG_NAME_RE.match(name))


def is_valid_snap_name(name: str) -> bool:
    if not name or len(name) > 100:
        return False
    return bool(_SAFE_SNAP_NAME_RE.match(name))


def is_valid_flatpak_id(app_id: str) -> bool:
    if not app_id or len(app_id) > 255 or ".." in app_id:
        return False
    return bool(_SAFE_FLATPAK_ID_RE.match(app_id))


def is_within_root(candidate: Path, root: Path) -> bool:
    """Return True if candidate resolves inside root without symlink escape."""
    try:
        resolved_root = root.resolve(strict=True)
        resolved_candidate = candidate.resolve(strict=False)
        return resolved_candidate == resolved_root or resolved_root in resolved_candidate.parents
    except OSError:
        return False


def is_symlink_or_escapes(path: Path, approved_root: Path) -> bool:
    """Return True if path is a symlink pointing outside approved_root."""
    try:
        if path.is_symlink():
            target = path.resolve(strict=False)
            root = approved_root.resolve(strict=True)
            return target != root and root not in target.parents
        return not is_within_root(path, approved_root)
    except OSError:
        return True


def is_virtual_fs_path(path: str | Path) -> bool:
    p = str(path)
    return any(p == prefix or p.startswith(prefix + "/") for prefix in VIRTUAL_FILESYSTEM_PREFIXES)


def safe_dir_size(
    path: Path,
    *,
    max_entries: int = 50_000,
    max_depth: int = 12,
    follow_symlinks: bool = False,
    same_device: bool = True,
) -> tuple[int, int, bool]:
    """Safely compute directory size without following symlinks or crossing devices.

    Returns (total_bytes, file_count, partial_or_errors).
    """
    if not path.exists() or (path.is_symlink() and not follow_symlinks):
        return 0, 0, False

    try:
        root_stat = path.lstat()
        root_dev = root_stat.st_dev
    except OSError:
        return 0, 0, True

    if path.is_file():
        return root_stat.st_size, 1, False

    total = 0
    count = 0
    partial = False
    seen_inodes: set[tuple[int, int]] = set()
    stack: list[tuple[Path, int]] = [(path, 0)]

    while stack:
        current, depth = stack.pop()
        if depth > max_depth or count >= max_entries:
            partial = True
            continue
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if count >= max_entries:
                        partial = True
                        break
                    try:
                        st = entry.stat(follow_symlinks=follow_symlinks)
                        if same_device and st.st_dev != root_dev:
                            continue
                        if entry.is_symlink() and not follow_symlinks:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((Path(entry.path), depth + 1))
                        elif entry.is_file(follow_symlinks=False):
                            ino_key = (st.st_dev, st.st_ino)
                            if ino_key in seen_inodes:
                                continue
                            seen_inodes.add(ino_key)
                            total += st.st_size
                            count += 1
                    except OSError:
                        partial = True
        except OSError:
            partial = True

    return total, count, partial
