"""Safe, validated cleanup execution engine for PURIFY."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from purify.cleaners.scanner import CleanupCandidate
from purify.core.validation import is_within_root, safe_dir_size

# Explicit allowlist of rule IDs that this executor is allowed to touch.
ALLOWED_RULE_IDS: frozenset[str] = frozenset({
    "apt-package-cache",
    "apt-autoremove",
    "old-snap-revisions",
    "unused-flatpak-runtimes",
    "systemd-journal-logs",
    "thumbnail-cache",
    "user-trash",
    "npm-cache",
    "pip-cache",
    "cargo-cache",
    "gradle-cache",
    "maven-cache",
    "chrome-cache",
    "chromium-cache",
    "firefox-cache",
    "playwright-browsers",
})


@dataclass(frozen=True)
class CleanupItemResult:
    rule_id: str
    name: str
    path: str
    status: str  # "success" | "failed" | "skipped" | "cancelled"
    estimated_bytes: int
    actual_bytes: int
    error: str = ""


@dataclass(frozen=True)
class CleanupExecutionReport:
    items: list[CleanupItemResult] = field(default_factory=list)
    total_estimated_bytes: int = 0
    total_actual_bytes: int = 0
    duration_seconds: float = 0.0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    cancelled: int = 0


def _clear_directory_contents(target: Path, *, approved_root: Path) -> tuple[int, str]:
    """Delete files/subdirectories INSIDE target without following symlinks.

    Never deletes target itself, and refuses paths outside approved_root.
    Returns (files_removed, error_message).
    """
    if not target.exists():
        return 0, ""
    if target.is_symlink():
        return 0, "Refused: target path is a symlink."
    if not is_within_root(target, approved_root):
        return 0, "Refused: target path is outside approved root."
    if not target.is_dir():
        return 0, "Refused: target path is not a directory."

    removed = 0
    errors: list[str] = []

    try:
        with os.scandir(target) as it:
            entries = list(it)
    except OSError as exc:
        return 0, str(exc)

    for entry in entries:
        entry_path = Path(entry.path)
        try:
            # Never follow symlinks when deleting; only unlink the symlink itself.
            if entry.is_symlink() or entry.is_file(follow_symlinks=False):
                entry_path.unlink()
                removed += 1
            elif entry.is_dir(follow_symlinks=False):
                if not is_within_root(entry_path, target):
                    continue
                shutil.rmtree(entry_path)
                removed += 1
        except OSError as exc:
            errors.append(f"{entry.name}: {exc}")

    return removed, "; ".join(errors[:3])


def clear_user_cache_dir(target: Path, *, approved_root: Path | None = None) -> tuple[int, int, str]:
    """Clear a validated user cache directory and return (before_bytes, actual_reclaimed, error)."""
    root = approved_root or Path.home()
    if not target.exists():
        return 0, 0, ""
    if target.is_symlink() or not is_within_root(target, root):
        return 0, 0, "Refused: cache path is outside your home directory or is a symlink."

    before_bytes, _cnt, _partial = safe_dir_size(target, max_entries=60_000, max_depth=10)
    _removed, err = _clear_directory_contents(target, approved_root=root)
    after_bytes, _cnt2, _partial2 = safe_dir_size(target, max_entries=60_000, max_depth=10)
    reclaimed = max(0, before_bytes - after_bytes)
    return before_bytes, reclaimed, err


def _clean_apt_cache(candidate: CleanupCandidate) -> CleanupItemResult:
    pkexec = shutil.which("pkexec")
    apt_get = shutil.which("apt-get")
    if not pkexec or not apt_get:
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="skipped",
            estimated_bytes=candidate.size_bytes,
            actual_bytes=0,
            error="pkexec or apt-get is unavailable.",
        )

    cache_path = Path(candidate.path)
    before_bytes, _, _ = safe_dir_size(cache_path, max_entries=20_000, max_depth=4)
    try:
        proc = subprocess.run(
            [pkexec, apt_get, "clean"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="failed",
            estimated_bytes=candidate.size_bytes,
            actual_bytes=0,
            error=str(exc),
        )

    if proc.returncode in (126, 127):
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="cancelled",
            estimated_bytes=candidate.size_bytes,
            actual_bytes=0,
            error="Authentication was cancelled or dismissed.",
        )

    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or f"apt-get clean exited with {proc.returncode}").strip()
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="failed",
            estimated_bytes=candidate.size_bytes,
            actual_bytes=0,
            error=msg[:240],
        )

    after_bytes, _, _ = safe_dir_size(cache_path, max_entries=20_000, max_depth=4)
    reclaimed = max(0, before_bytes - after_bytes)
    return CleanupItemResult(
        rule_id=candidate.rule_id,
        name=candidate.name,
        path=candidate.path,
        status="success",
        estimated_bytes=candidate.size_bytes,
        actual_bytes=reclaimed,
    )


def execute_cleanup(
    candidates: Sequence[CleanupCandidate],
    *,
    approved_home: Path | None = None,
) -> CleanupExecutionReport:
    """Execute user-approved cleanup candidates with strict allowlist validation."""
    started = time.monotonic()
    home = approved_home or Path.home()
    results: list[CleanupItemResult] = []

    for cand in candidates:
        if cand.rule_id not in ALLOWED_RULE_IDS:
            results.append(
                CleanupItemResult(
                    rule_id=cand.rule_id,
                    name=cand.name,
                    path=cand.path,
                    status="skipped",
                    estimated_bytes=cand.size_bytes,
                    actual_bytes=0,
                    error="Unknown or unapproved cleanup rule ID.",
                )
            )
            continue

        if cand.rule_id == "apt-package-cache":
            results.append(_clean_apt_cache(cand))
            continue

        if cand.rule_id == "systemd-journal-logs":
            results.append(_run_system_rule(cand, needs_pkexec=True, args=["journalctl", "--vacuum-time=14d"]))
            continue

        if cand.rule_id == "unused-flatpak-runtimes":
            results.append(_run_system_rule(cand, needs_pkexec=False, args=["flatpak", "uninstall", "--unused", "-y"]))
            continue

        if cand.rule_id == "apt-autoremove":
            results.append(_run_system_rule(cand, needs_pkexec=True, args=["apt-get", "autoremove", "-y"]))
            continue

        if cand.rule_id == "old-snap-revisions":
            results.append(_clean_old_snap_revisions(cand))
            continue

        target = Path(cand.path)
        if not target.exists():
            results.append(
                CleanupItemResult(
                    rule_id=cand.rule_id,
                    name=cand.name,
                    path=cand.path,
                    status="skipped",
                    estimated_bytes=cand.size_bytes,
                    actual_bytes=0,
                    error="Directory no longer exists.",
                )
            )
            continue

        _before, reclaimed, err = clear_user_cache_dir(target, approved_root=home)
        if err:
            status = "failed"
        else:
            status = "success"
        results.append(
            CleanupItemResult(
                rule_id=cand.rule_id,
                name=cand.name,
                path=cand.path,
                status=status,
                estimated_bytes=cand.size_bytes,
                actual_bytes=reclaimed,
                error=err,
            )
        )

        # If emptying User Trash, also clear matching .trashinfo entries safely.
        if cand.rule_id == "user-trash" and status == "success":
            info_dir = target.parent / "info"
            if info_dir.is_dir() and not info_dir.is_symlink() and is_within_root(info_dir, home):
                _clear_directory_contents(info_dir, approved_root=home)

    duration = time.monotonic() - started
    return CleanupExecutionReport(
        items=results,
        total_estimated_bytes=sum(r.estimated_bytes for r in results),
        total_actual_bytes=sum(r.actual_bytes for r in results),
        duration_seconds=duration,
        succeeded=sum(1 for r in results if r.status == "success"),
        failed=sum(1 for r in results if r.status == "failed"),
        skipped=sum(1 for r in results if r.status == "skipped"),
        cancelled=sum(1 for r in results if r.status == "cancelled"),
    )


def _run_system_rule(
    candidate: CleanupCandidate,
    *,
    needs_pkexec: bool,
    args: list[str],
) -> CleanupItemResult:
    exe = shutil.which(args[0])
    if not exe:
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="skipped",
            estimated_bytes=candidate.size_bytes,
            actual_bytes=0,
            error=f"{args[0]} is unavailable.",
        )
    cmd = [exe, *args[1:]]
    if needs_pkexec:
        pkexec = shutil.which("pkexec")
        if not pkexec:
            return CleanupItemResult(
                rule_id=candidate.rule_id,
                name=candidate.name,
                path=candidate.path,
                status="skipped",
                estimated_bytes=candidate.size_bytes,
                actual_bytes=0,
                error="pkexec is unavailable.",
            )
        cmd = [pkexec, *cmd]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="failed",
            estimated_bytes=candidate.size_bytes,
            actual_bytes=0,
            error=str(exc),
        )
    if proc.returncode in (126, 127):
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="cancelled",
            estimated_bytes=candidate.size_bytes,
            actual_bytes=0,
            error="Authentication was cancelled or dismissed.",
        )
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or f"Exited with {proc.returncode}").strip()
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="failed",
            estimated_bytes=candidate.size_bytes,
            actual_bytes=0,
            error=msg[:240],
        )
    return CleanupItemResult(
        rule_id=candidate.rule_id,
        name=candidate.name,
        path=candidate.path,
        status="success",
        estimated_bytes=candidate.size_bytes,
        actual_bytes=0,
    )


def _clean_old_snap_revisions(candidate: CleanupCandidate) -> CleanupItemResult:
    snap_bin = shutil.which("snap")
    pkexec = shutil.which("pkexec")
    if not snap_bin or not pkexec:
        return CleanupItemResult(
            rule_id=candidate.rule_id,
            name=candidate.name,
            path=candidate.path,
            status="skipped",
            estimated_bytes=0,
            actual_bytes=0,
            error="snap or pkexec is unavailable.",
        )
    try:
        listing = subprocess.run([snap_bin, "list", "--all"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return CleanupItemResult(candidate.rule_id, candidate.name, candidate.path, "failed", 0, 0, str(exc))

    targets: list[tuple[str, str]] = []
    for line in listing.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 3 and "disabled" in [p.lower() for p in parts]:
            targets.append((parts[0], parts[2]))
    if not targets:
        return CleanupItemResult(candidate.rule_id, candidate.name, candidate.path, "skipped", 0, 0, "No disabled Snap revisions found.")

    errors: list[str] = []
    for name, rev in targets:
        if not name.replace("-", "").isalnum() or not rev.isdigit():
            continue
        proc = subprocess.run([pkexec, snap_bin, "remove", name, f"--revision={rev}"], capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode in (126, 127):
            return CleanupItemResult(candidate.rule_id, candidate.name, candidate.path, "cancelled", 0, 0, "Authentication was cancelled.")
        if proc.returncode != 0:
            errors.append(f"{name}@{rev}: {(proc.stderr or proc.stdout).strip()[:120]}")

    return CleanupItemResult(
        rule_id=candidate.rule_id,
        name=candidate.name,
        path=candidate.path,
        status="failed" if errors else "success",
        estimated_bytes=0,
        actual_bytes=0,
        error="; ".join(errors[:2]),
    )
