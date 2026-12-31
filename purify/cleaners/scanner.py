"""Read-only cleaner scanner detecting real caches without modifying files."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from purify.core.validation import safe_dir_size


@dataclass(frozen=True)
class CleanupCandidate:
    rule_id: str
    name: str
    category: str  # "safe" | "review" | "developer" | "browser" | "advanced"
    description: str
    path: str
    size_bytes: int
    file_count: int
    risk: str  # "Low" | "Moderate" | "Review"
    requires_auth: bool
    reversible: bool
    consequence: str
    selected_by_default: bool = False
    partial: bool = False


@dataclass(frozen=True)
class CleanerScanResult:
    candidates: list[CleanupCandidate] = field(default_factory=list)
    total_reclaimable_bytes: int = 0
    apt_cache_bytes: int = 0
    dev_cache_bytes: int = 0
    user_cache_bytes: int = 0
    temp_cache_bytes: int = 0
    largest_cache_name: str = "None"
    largest_cache_bytes: int = 0
    warnings: list[str] = field(default_factory=list)


def _rule_specs() -> list[dict[str, object]]:
    home = Path.home()
    return [
        {
            "rule_id": "apt-package-cache",
            "name": "APT package cache",
            "category": "safe",
            "description": "Downloaded .deb package archives cached after installation.",
            "path": Path("/var/cache/apt/archives"),
            "risk": "Low",
            "requires_auth": True,
            "reversible": False,
            "consequence": "Downloaded package archives will be removed. Installed software remains intact.",
            "selected_by_default": False,
        },
        {
            "rule_id": "thumbnail-cache",
            "name": "Thumbnail cache",
            "category": "safe",
            "description": "Cached image and video preview thumbnails for your file manager.",
            "path": home / ".cache" / "thumbnails",
            "risk": "Low",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Thumbnails will be regenerated automatically as you browse folders.",
            "selected_by_default": True,
        },
        {
            "rule_id": "user-trash",
            "name": "User Trash",
            "category": "advanced",
            "description": "Files previously moved to your desktop Trash.",
            "path": home / ".local" / "share" / "Trash" / "files",
            "risk": "Review",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Emptying Trash permanently removes these files.",
            "selected_by_default": False,
        },
        {
            "rule_id": "npm-cache",
            "name": "npm cache",
            "category": "developer",
            "description": "Cached JavaScript/Node.js packages downloaded by npm.",
            "path": home / ".npm",
            "risk": "Moderate",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Clearing this cache may cause dependencies to be downloaded again.",
            "selected_by_default": False,
        },
        {
            "rule_id": "pip-cache",
            "name": "pip cache",
            "category": "developer",
            "description": "Cached Python wheels and HTTP downloads from pip.",
            "path": home / ".cache" / "pip",
            "risk": "Moderate",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Clearing this cache may cause Python packages to be downloaded again.",
            "selected_by_default": False,
        },
        {
            "rule_id": "cargo-cache",
            "name": "Cargo cache",
            "category": "developer",
            "description": "Cached Rust crate archives and registry index.",
            "path": home / ".cargo" / "registry" / "cache",
            "risk": "Moderate",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Clearing this cache may cause Rust crates to be downloaded again.",
            "selected_by_default": False,
        },
        {
            "rule_id": "gradle-cache",
            "name": "Gradle cache",
            "category": "developer",
            "description": "Cached Java/Kotlin/Android build artifacts from Gradle.",
            "path": home / ".gradle" / "caches",
            "risk": "Moderate",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Clearing this cache will slow the next build and re-download dependencies.",
            "selected_by_default": False,
        },
        {
            "rule_id": "maven-cache",
            "name": "Maven repository cache",
            "category": "developer",
            "description": "Locally cached Maven JARs and metadata.",
            "path": home / ".m2" / "repository",
            "risk": "Moderate",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Clearing this cache may cause Maven dependencies to be downloaded again.",
            "selected_by_default": False,
        },
        {
            "rule_id": "chrome-cache",
            "name": "Google Chrome cache",
            "category": "browser",
            "description": "Temporary web page resources cached by Chrome (does not remove cookies or logins).",
            "path": home / ".cache" / "google-chrome",
            "risk": "Low",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Web pages may reload cached assets on your next visit.",
            "selected_by_default": False,
        },
        {
            "rule_id": "chromium-cache",
            "name": "Chromium cache",
            "category": "browser",
            "description": "Temporary web page resources cached by Chromium (does not remove cookies or logins).",
            "path": home / ".cache" / "chromium",
            "risk": "Low",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Web pages may reload cached assets on your next visit.",
            "selected_by_default": False,
        },
        {
            "rule_id": "firefox-cache",
            "name": "Firefox cache",
            "category": "browser",
            "description": "Temporary cached web assets for Mozilla Firefox.",
            "path": home / ".cache" / "mozilla" / "firefox",
            "risk": "Low",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Web pages may reload cached assets on your next visit.",
            "selected_by_default": False,
        },
        {
            "rule_id": "playwright-browsers",
            "name": "Playwright browser downloads",
            "category": "developer",
            "description": "Downloaded automation browser binaries for Playwright.",
            "path": home / ".cache" / "ms-playwright",
            "risk": "Moderate",
            "requires_auth": False,
            "reversible": False,
            "consequence": "Clearing removes downloaded test browsers; they must be re-installed before running tests.",
            "selected_by_default": False,
        },
    ]


def scan_cleanup_candidates(*, include_developer_caches: bool = True) -> CleanerScanResult:
    """Perform a strictly read-only scan of approved cleanup locations."""
    candidates: list[CleanupCandidate] = []
    warnings: list[str] = []
    apt_bytes = 0
    dev_bytes = 0
    user_cache_bytes = 0
    temp_bytes = 0

    for spec in _rule_specs():
        category = str(spec["category"])
        if category == "developer" and not include_developer_caches:
            continue
        path = spec["path"]
        assert isinstance(path, Path)
        if not path.exists():
            continue
        size, count, partial = safe_dir_size(path, max_entries=40_000, max_depth=8)
        if size <= 0 and count == 0:
            continue
        candidate = CleanupCandidate(
            rule_id=str(spec["rule_id"]),
            name=str(spec["name"]),
            category=category,
            description=str(spec["description"]),
            path=str(path),
            size_bytes=size,
            file_count=count,
            risk=str(spec["risk"]),
            requires_auth=bool(spec["requires_auth"]),
            reversible=bool(spec["reversible"]),
            consequence=str(spec["consequence"]),
            selected_by_default=bool(spec["selected_by_default"]),
            partial=partial,
        )
        candidates.append(candidate)

        if candidate.rule_id == "apt-package-cache":
            apt_bytes += size
        elif category == "developer":
            dev_bytes += size
        elif candidate.rule_id == "thumbnail-cache":
            temp_bytes += size
        else:
            user_cache_bytes += size

        if partial:
            warnings.append(f"Partial scan for {candidate.name} (some files unreadable or entry limit reached).")

    candidates.extend(_detect_system_cleanup_candidates())
    candidates.sort(key=lambda c: c.size_bytes, reverse=True)
    total = sum(c.size_bytes for c in candidates)
    largest_name = candidates[0].name if candidates else "None"
    largest_bytes = candidates[0].size_bytes if candidates else 0

    return CleanerScanResult(
        candidates=candidates,
        total_reclaimable_bytes=total,
        apt_cache_bytes=apt_bytes,
        dev_cache_bytes=dev_bytes,
        user_cache_bytes=user_cache_bytes,
        temp_cache_bytes=temp_bytes,
        largest_cache_name=largest_name,
        largest_cache_bytes=largest_bytes,
        warnings=warnings,
    )


def _parse_size_to_bytes(text: str) -> int:
    m = re.search(r"([\d.]+)\s*([KMGTP]?)(?:i?B)?", text.strip(), re.IGNORECASE)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2).upper()
    mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4, "P": 1024**5}.get(unit, 1)
    return int(val * mult)


def _detect_system_cleanup_candidates() -> list[CleanupCandidate]:
    """Read-only detection for disabled Snap revisions, Flatpak runtimes, journal logs, and APT autoremove."""
    found: list[CleanupCandidate] = []

    # 1. Disabled Snap revisions
    snap_bin = shutil.which("snap")
    if snap_bin:
        try:
            proc = subprocess.run(
                [snap_bin, "list", "--all"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if proc.returncode == 0:
                disabled = [
                    line.split()
                    for line in proc.stdout.splitlines()[1:]
                    if "disabled" in line.lower().split()
                ]
                if disabled:
                    found.append(
                        CleanupCandidate(
                            rule_id="old-snap-revisions",
                            name="Old Snap revisions",
                            category="review",
                            description=f"{len(disabled)} disabled older Snap revision(s) kept for rollback.",
                            path="snap list --all (disabled)",
                            size_bytes=0,
                            file_count=len(disabled),
                            risk="Moderate",
                            requires_auth=True,
                            reversible=False,
                            consequence="Removes disabled rollback revisions only. Active Snaps keep running.",
                            selected_by_default=False,
                        )
                    )
        except (OSError, subprocess.SubprocessError):
            pass

    # 2. Systemd journal logs
    journal_bin = shutil.which("journalctl")
    if journal_bin:
        try:
            proc = subprocess.run(
                [journal_bin, "--disk-usage"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                size = _parse_size_to_bytes(proc.stdout)
                if size >= 50 * 1024 * 1024:
                    found.append(
                        CleanupCandidate(
                            rule_id="systemd-journal-logs",
                            name="Systemd journal logs (keep 14 days)",
                            category="review",
                            description="Archived system logs managed by systemd-journald.",
                            path="/var/log/journal",
                            size_bytes=size,
                            file_count=1,
                            risk="Low",
                            requires_auth=True,
                            reversible=False,
                            consequence="Vacuums journal logs older than 14 days (`journalctl --vacuum-time=14d`). Recent logs are kept.",
                            selected_by_default=False,
                        )
                    )
        except (OSError, subprocess.SubprocessError):
            pass

    # 3. Unused Flatpak runtimes
    fp_bin = shutil.which("flatpak")
    if fp_bin:
        try:
            proc = subprocess.run(
                [fp_bin, "uninstall", "--unused", "--dry-run"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            # Some Flatpak versions lack --dry-run; check output gently
            out = (proc.stdout or "") + (proc.stderr or "")
            if proc.returncode == 0 and "Nothing unused" not in out and out.strip():
                found.append(
                    CleanupCandidate(
                        rule_id="unused-flatpak-runtimes",
                        name="Unused Flatpak runtimes",
                        category="review",
                        description="Shared Flatpak runtimes/extensions no longer needed by any installed app.",
                        path="flatpak uninstall --unused",
                        size_bytes=0,
                        file_count=1,
                        risk="Low",
                        requires_auth=False,
                        reversible=False,
                        consequence="Removes only unreferenced runtimes. Installed Flatpak apps remain intact.",
                        selected_by_default=False,
                    )
                )
        except (OSError, subprocess.SubprocessError):
            pass

    # 4. APT autoremove candidates
    try:
        import apt  # type: ignore[import-untyped]

        cache = apt.Cache()
        auto_pkgs = [p for p in cache if p.is_installed and p.is_auto_removable]
        if auto_pkgs:
            est_size = sum(int(getattr(p.installed, "installed_size", 0) or 0) for p in auto_pkgs)
            found.append(
                CleanupCandidate(
                    rule_id="apt-autoremove",
                    name="Unused APT dependencies",
                    category="review",
                    description=f"{len(auto_pkgs)} package(s) marked automatically installed with no remaining dependents.",
                    path="apt-get autoremove",
                    size_bytes=est_size,
                    file_count=len(auto_pkgs),
                    risk="Review",
                    requires_auth=True,
                    reversible=False,
                    consequence="Review carefully before running. Package manager reports no remaining dependency requirement.",
                    selected_by_default=False,
                )
            )
    except Exception:
        pass

    return found
