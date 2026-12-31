"""Safe freedesktop Trash helper using `gio trash` with strict path validation."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from purify.core.validation import is_within_root


def move_to_trash(target: Path, *, approved_root: Path | None = None) -> tuple[bool, str]:
    """Move a user-owned file or directory to Trash without deleting permanently.

    Returns (success, message).
    """
    root = approved_root or Path.home()
    if not target.exists() and not target.is_symlink():
        return False, "Item no longer exists."
    if target.is_symlink():
        return False, "Refused: item is a symlink."
    if not is_within_root(target, root):
        return False, "Refused: item is outside your home directory."

    gio = shutil.which("gio")
    if not gio:
        return False, "`gio` command is unavailable; cannot move to Trash safely."
    try:
        proc = subprocess.run(
            [gio, "trash", str(target)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if proc.returncode == 0:
            return True, f"Moved to Trash: {target.name}"
        msg = (proc.stderr or proc.stdout or f"gio trash exited {proc.returncode}").strip()
        return False, msg[:240]
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
