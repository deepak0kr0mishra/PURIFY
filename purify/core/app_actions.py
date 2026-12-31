"""Application details, cache detection, and safe removal preview/execution."""

from __future__ import annotations

import configparser
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from purify.core.inventory import InstalledApp
from purify.core.validation import (
    is_valid_flatpak_id,
    is_valid_package_name,
    is_valid_snap_name,
    is_within_root,
    safe_dir_size,
)


@dataclass(frozen=True)
class AppCacheInfo:
    path: Path
    size_bytes: int
    file_count: int


@dataclass(frozen=True)
class RemovalPlan:
    app: InstalledApp
    supported: bool
    blocked: bool
    block_reason: str = ""
    package_id: str = ""
    command_preview: str = ""
    affected_packages: list[str] = field(default_factory=list)
    requires_auth: bool = False
    reversible: bool = False
    command: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RemovalResult:
    success: bool
    cancelled: bool = False
    message: str = ""


def _candidate_cache_names(app: InstalledApp) -> list[str]:
    names: list[str] = []
    for raw in (app.package_name, app.app_id, app.name.lower().replace(" ", "-")):
        cleaned = raw.strip()
        if cleaned and cleaned not in names:
            names.append(cleaned)
        # Snap desktop IDs look like "firefox_firefox"
        if "_" in cleaned:
            base = cleaned.split("_", 1)[0]
            if base and base not in names:
                names.append(base)
        # Strip org.vendor.Name -> Name
        if "." in cleaned:
            tail = cleaned.rsplit(".", 1)[-1]
            if tail and tail not in names:
                names.append(tail)
                if tail.lower() not in names:
                    names.append(tail.lower())
    return names


def find_app_caches(app: InstalledApp, *, home: Path | None = None) -> list[AppCacheInfo]:
    """Find exact-name user cache folders for an app (read-only, never follows symlinks)."""
    h = home or Path.home()
    found: list[AppCacheInfo] = []
    seen: set[Path] = set()
    cache_root = h / ".cache"

    for name in _candidate_cache_names(app):
        candidates = [cache_root / name]
        if app.source == "Flatpak" and is_valid_flatpak_id(app.app_id):
            candidates.append(h / ".var" / "app" / app.app_id / "cache")
        for path in candidates:
            if path in seen or not path.exists() or path.is_symlink() or not path.is_dir():
                continue
            if not is_within_root(path, h):
                continue
            size, count, _partial = safe_dir_size(path, max_entries=20_000, max_depth=8)
            if size > 0 or count > 0:
                seen.add(path)
                found.append(AppCacheInfo(path=path, size_bytes=size, file_count=count))

    found.sort(key=lambda c: c.size_bytes, reverse=True)
    return found


def parse_dpkg_search_line(line: str) -> str:
    """Parse a `dpkg -S` output line while preserving multi-arch suffixes (e.g. xterm:i386)."""
    first = line.strip()
    if ": " not in first:
        return ""
    pkg_part = first.split(": ", 1)[0].strip()
    # In rare diversion lines there may be comma-separated packages; take the first valid one.
    for candidate in pkg_part.split(","):
        pkg = candidate.strip()
        if is_valid_package_name(pkg):
            return pkg
    return ""


def resolve_apt_package_for_desktop(desktop_path: str) -> str:
    """Resolve owning APT package name from a .desktop path using `dpkg -S`."""
    if not desktop_path or not desktop_path.startswith("/"):
        return ""
    dpkg = shutil.which("dpkg")
    if not dpkg:
        return ""
    try:
        proc = subprocess.run(
            [dpkg, "-S", desktop_path],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return ""
        lines = proc.stdout.splitlines()
        return parse_dpkg_search_line(lines[0]) if lines else ""
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _check_apt_protected(pkg_name: str) -> tuple[bool, str]:
    core_protected = {
        "apt",
        "dpkg",
        "systemd",
        "ubuntu-desktop",
        "ubuntu-minimal",
        "ubuntu-standard",
        "sudo",
        "gdm3",
        "gnome-shell",
        "bash",
        "coreutils",
    }
    if pkg_name in core_protected or pkg_name.startswith(("linux-image-", "grub-")):
        return True, f"{pkg_name} is a protected core system package."
    try:
        import apt  # type: ignore[import-untyped]

        cache = apt.Cache()
        if pkg_name in cache:
            pkg = cache[pkg_name]
            if pkg.essential:
                return True, f"{pkg_name} is marked Essential by Debian/Ubuntu."
            if pkg.installed and pkg.installed.priority == "required":
                return True, f"{pkg_name} has Priority: required."
    except Exception:
        pass
    return False, ""


def _simulate_apt_removal(pkg_name: str) -> list[str]:
    apt_get = shutil.which("apt-get")
    if not apt_get:
        return [pkg_name]
    try:
        proc = subprocess.run(
            [apt_get, "-s", "remove", pkg_name],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        affected: list[str] = []
        for line in proc.stdout.splitlines():
            if line.startswith("Remv "):
                parts = line.split()
                if len(parts) >= 2:
                    affected.append(parts[1])
        return affected or [pkg_name]
    except (OSError, subprocess.SubprocessError):
        return [pkg_name]


def _extract_exec_binary(desktop_path: str) -> str:
    """Read the executable path from a .desktop entry's Exec= line."""
    p = Path(desktop_path)
    if not p.is_file():
        return ""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(p, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return ""
    if not parser.has_section("Desktop Entry"):
        return ""
    raw = parser["Desktop Entry"].get("Exec", "").strip()
    if not raw:
        return ""
    try:
        tokens = shlex.split(raw)
    except ValueError:
        tokens = raw.split()
    for tok in tokens:
        if tok.startswith("%") or tok == "env":
            continue
        if "=" in tok and not tok.startswith("/"):
            continue
        return tok
    return ""


def resolve_opt_app_dir(exec_path: str) -> Path | None:
    """Return `/opt/<app-name>` ONLY for direct non-symlink subdirectories of /opt."""
    if not exec_path or not exec_path.startswith("/opt/"):
        return None
    parts = Path(exec_path).parts
    # Must be ('/', 'opt', '<app-dir>', ...) — at least 4 parts for a binary inside /opt/<app-dir>/
    if len(parts) < 3:
        return None
    app_dir_name = parts[2]
    if not app_dir_name or app_dir_name in (".", ".."):
        return None
    candidate = Path("/opt") / app_dir_name
    # Refuse /opt itself, symlinks, or anything outside /opt.
    if candidate.parent != Path("/opt") or candidate.is_symlink():
        return None
    return candidate


def _preview_manual_or_opt_removal(app: InstalledApp) -> RemovalPlan | None:
    """Build a safe removal plan for standalone /opt/<app> installs or user AppImages."""
    exec_bin = _extract_exec_binary(app.install_path)
    if not exec_bin:
        return None

    # Case A: Standalone app under /opt/<app-dir>/ (e.g. /opt/balena-etcher/balena-etcher)
    opt_dir = resolve_opt_app_dir(exec_bin)
    if opt_dir is not None and opt_dir.exists():
        # Double-check neither the /opt dir nor desktop file belongs to a dpkg package.
        if resolve_apt_package_for_desktop(str(opt_dir)) or resolve_apt_package_for_desktop(app.install_path):
            return None
        targets = [str(opt_dir)]
        if app.install_path and Path(app.install_path).is_file():
            targets.append(app.install_path)
        pkexec = shutil.which("pkexec") or "/usr/bin/pkexec"
        rm_bin = shutil.which("rm") or "/bin/rm"
        cmd = [pkexec, rm_bin, "-rf", "--", *targets]
        return RemovalPlan(
            app=app,
            supported=True,
            blocked=False,
            package_id=opt_dir.name,
            command_preview=f"pkexec rm -rf -- {' '.join(targets)}",
            affected_packages=targets,
            requires_auth=True,
            reversible=False,
            command=cmd,
        )

    # Case B: User AppImage inside home directory
    exec_path = Path(exec_bin)
    if (
        exec_bin.lower().endswith(".appimage")
        and exec_path.is_file()
        and not exec_path.is_symlink()
        and is_within_root(exec_path, Path.home())
    ):
        targets = [str(exec_path)]
        if app.install_path and is_within_root(Path(app.install_path), Path.home()):
            targets.append(app.install_path)
        gio = shutil.which("gio") or "/usr/bin/gio"
        cmd = [gio, "trash", *targets]
        return RemovalPlan(
            app=app,
            supported=True,
            blocked=False,
            package_id=exec_path.name,
            command_preview=f"gio trash {' '.join(targets)}",
            affected_packages=targets,
            requires_auth=False,
            reversible=True,
            command=cmd,
        )

    return None


def preview_app_removal(app: InstalledApp) -> RemovalPlan:
    """Build a safe, validated removal plan (never executes anything)."""
    if app.source == "APT":
        pkg_name = app.package_name or resolve_apt_package_for_desktop(app.install_path)
        if not pkg_name or not is_valid_package_name(pkg_name):
            # Fallback: check if this .desktop entry actually launches a manual /opt app or AppImage
            manual_plan = _preview_manual_or_opt_removal(app)
            if manual_plan is not None:
                return manual_plan
            return RemovalPlan(
                app=app,
                supported=False,
                blocked=True,
                block_reason="Could not verify the owning APT package for this application.",
            )
        is_prot, reason = _check_apt_protected(pkg_name)
        if is_prot:
            return RemovalPlan(
                app=app,
                supported=True,
                blocked=True,
                block_reason=reason,
                package_id=pkg_name,
            )
        affected = _simulate_apt_removal(pkg_name)
        for p in affected:
            p_prot, p_reason = _check_apt_protected(p)
            if p_prot:
                return RemovalPlan(
                    app=app,
                    supported=True,
                    blocked=True,
                    block_reason=f"Removing {pkg_name} would also remove protected package: {p_reason}",
                    package_id=pkg_name,
                    affected_packages=affected,
                )
        pkexec = shutil.which("pkexec") or "/usr/bin/pkexec"
        apt_get = shutil.which("apt-get") or "/usr/bin/apt-get"
        cmd = [pkexec, apt_get, "remove", "-y", pkg_name]
        return RemovalPlan(
            app=app,
            supported=True,
            blocked=False,
            package_id=pkg_name,
            command_preview=f"pkexec apt-get remove -y {pkg_name}",
            affected_packages=affected,
            requires_auth=True,
            reversible=False,
            command=cmd,
        )

    if app.source == "Snap":
        raw_name = app.package_name or app.app_id
        snap_name = raw_name.split("_", 1)[0]
        if not is_valid_snap_name(snap_name):
            return RemovalPlan(
                app=app,
                supported=False,
                blocked=True,
                block_reason=f"Invalid snap name: {snap_name}",
            )
        pkexec = shutil.which("pkexec") or "/usr/bin/pkexec"
        snap_bin = shutil.which("snap") or "/usr/bin/snap"
        return RemovalPlan(
            app=app,
            supported=True,
            blocked=False,
            package_id=snap_name,
            command_preview=f"pkexec snap remove {snap_name}",
            affected_packages=[snap_name],
            requires_auth=True,
            reversible=False,
            command=[pkexec, snap_bin, "remove", snap_name],
        )

    if app.source == "Flatpak":
        app_id = app.package_name or app.app_id
        if not is_valid_flatpak_id(app_id):
            return RemovalPlan(
                app=app,
                supported=False,
                blocked=True,
                block_reason=f"Invalid Flatpak app ID: {app_id}",
            )
        flatpak_bin = shutil.which("flatpak") or "/usr/bin/flatpak"
        return RemovalPlan(
            app=app,
            supported=True,
            blocked=False,
            package_id=app_id,
            command_preview=f"flatpak uninstall -y {app_id}",
            affected_packages=[app_id],
            requires_auth=False,
            reversible=False,
            command=[flatpak_bin, "uninstall", "-y", app_id],
        )

    if app.source in ("Manual", "AppImage"):
        manual_plan = _preview_manual_or_opt_removal(app)
        if manual_plan is not None:
            return manual_plan

    return RemovalPlan(
        app=app,
        supported=False,
        blocked=True,
        block_reason=f"Automatic removal for {app.source} apps is not yet enabled. Use 'Open location' to inspect and remove it manually.",
    )


def _is_apt_pkg_still_installed(pkg_name: str) -> bool:
    dpkg_query = shutil.which("dpkg-query")
    if not dpkg_query:
        return False
    try:
        proc = subprocess.run(
            [dpkg_query, "-W", "-f=${Status}", pkg_name],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0 and "install ok installed" in proc.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def _is_snap_still_installed(snap_name: str) -> bool:
    snap_bin = shutil.which("snap")
    if not snap_bin:
        return False
    try:
        proc = subprocess.run(
            [snap_bin, "list", snap_name],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _is_flatpak_still_installed(app_id: str) -> bool:
    fp_bin = shutil.which("flatpak")
    if not fp_bin:
        return False
    try:
        proc = subprocess.run(
            [fp_bin, "info", app_id],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def verify_removal_output(plan: RemovalPlan, stdout: str, stderr: str) -> tuple[bool, str]:
    """Never blindly trust exit code 0: verify the package was genuinely removed."""
    combined = (stdout or "") + "\n" + (stderr or "")
    if "not installed, so not removed" in combined.lower():
        return False, f"Package '{plan.package_id}' was not matched/installed, so nothing was removed."

    if plan.app.source == "APT":
        if _is_apt_pkg_still_installed(plan.package_id):
            return False, f"APT package '{plan.package_id}' is still installed after removal."
    elif plan.app.source == "Snap":
        if _is_snap_still_installed(plan.package_id):
            return False, f"Snap '{plan.package_id}' is still installed after removal."
    elif plan.app.source == "Flatpak":
        if _is_flatpak_still_installed(plan.package_id):
            return False, f"Flatpak '{plan.package_id}' is still installed after removal."

    elif plan.app.source in ("Manual", "AppImage") or plan.command_preview.startswith(("pkexec rm ", "gio trash ")):
        still_there = [p for p in plan.affected_packages if Path(p).exists()]
        if still_there:
            return False, f"Some files still remain after removal: {', '.join(still_there)}"

    return True, f"Verified removed: {plan.app.name} ({plan.package_id})."


def execute_app_removal(plan: RemovalPlan) -> RemovalResult:
    """Execute a previously validated, non-blocked RemovalPlan and verify the outcome."""
    if plan.blocked or not plan.supported or not plan.command:
        return RemovalResult(success=False, message=plan.block_reason or "Operation blocked.")
    try:
        proc = subprocess.run(
            plan.command,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return RemovalResult(success=False, message=str(exc))

    if proc.returncode in (126, 127):
        return RemovalResult(success=False, cancelled=True, message="Authentication was cancelled.")
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or f"Command exited with {proc.returncode}").strip()
        return RemovalResult(success=False, message=msg[:300])

    verified_ok, verify_msg = verify_removal_output(plan, proc.stdout, proc.stderr)
    return RemovalResult(success=verified_ok, message=verify_msg)


def open_in_file_manager(path: str | Path) -> bool:
    """Open a file or its parent directory in the user's file manager."""
    target = Path(path)
    if target.is_file():
        target = target.parent
    if not target.exists():
        return False
    xdg_open = shutil.which("xdg-open")
    if not xdg_open:
        return False
    try:
        subprocess.Popen(
            [xdg_open, str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False
