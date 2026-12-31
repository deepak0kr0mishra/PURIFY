"""Read-only APT dependency & reverse-dependency resolver mapped to desktop apps."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Iterable

from purify.core.app_actions import parse_dpkg_search_line
from purify.core.inventory import InstalledApp


@dataclass(frozen=True)
class PackageRelationships:
    package_name: str
    used_by_apps: list[str] = field(default_factory=list)
    used_by_packages: list[str] = field(default_factory=list)
    depends_on_packages: list[str] = field(default_factory=list)


def build_package_to_app_names(apps: Iterable[InstalledApp]) -> dict[str, list[str]]:
    """Map APT package names -> human-readable GUI app names using a single batched `dpkg -S`."""
    desktop_to_name: dict[str, str] = {}
    for app in apps:
        if app.source == "APT" and app.install_path and app.install_path.startswith("/"):
            desktop_to_name[app.install_path] = app.name

    if not desktop_to_name:
        return {}

    dpkg = shutil.which("dpkg")
    if not dpkg:
        return {}

    mapping: dict[str, list[str]] = {}
    try:
        proc = subprocess.run(
            [dpkg, "-S", *desktop_to_name.keys()],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        for line in proc.stdout.splitlines():
            pkg = parse_dpkg_search_line(line)
            if not pkg or ": " not in line:
                continue
            path = line.split(": ", 1)[1].strip()
            app_name = desktop_to_name.get(path)
            if not app_name:
                continue
            # Index both full multi-arch name (`pkg:i386`) and base name (`pkg`).
            for key in {pkg, pkg.split(":", 1)[0]}:
                names = mapping.setdefault(key, [])
                if app_name not in names:
                    names.append(app_name)
    except (OSError, subprocess.SubprocessError):
        return {}

    for names in mapping.values():
        names.sort(key=str.lower)
    return mapping


def get_package_relationships(
    pkg_name: str,
    *,
    pkg_to_apps: dict[str, list[str]] | None = None,
    max_items: int = 30,
) -> PackageRelationships:
    """Resolve installed reverse dependencies (`Used by`) and direct dependencies (`Uses`)."""
    base_name = pkg_name.split(":", 1)[0]
    apps_map = pkg_to_apps or {}

    try:
        import apt  # type: ignore[import-untyped]

        cache = apt.Cache()
    except Exception:
        return PackageRelationships(package_name=pkg_name)

    target = cache[pkg_name] if pkg_name in cache else (cache[base_name] if base_name in cache else None)
    if target is None or target.installed is None:
        return PackageRelationships(package_name=pkg_name)

    # Direct dependencies (installed packages that this package uses)
    deps_set: set[str] = set()
    for dep_group in target.installed.get_dependencies("PreDepends", "Depends"):
        for dep in dep_group:
            dname = dep.name
            if dname in cache and cache[dname].is_installed:
                deps_set.add(dname)
                break  # take the first satisfied alternative in an OR group

    # Reverse dependencies (installed packages that directly depend on this package)
    rev_names: set[str] = set()
    try:
        for rev in target._pkg.rev_depends_list:
            if rev.dep_type not in ("Depends", "PreDepends"):
                continue
            parent_name = rev.parent_pkg.name
            if parent_name in cache and cache[parent_name].is_installed:
                rev_names.add(parent_name)
    except Exception:
        pass

    used_by_apps_set: set[str] = set()
    # Direct match if this package itself ships a GUI app
    for key in (pkg_name, base_name):
        for app_name in apps_map.get(key, ()):
            used_by_apps_set.add(app_name)
    # Reverse-dependent packages that correspond to GUI apps
    for rname in rev_names:
        rbase = rname.split(":", 1)[0]
        for key in (rname, rbase):
            for app_name in apps_map.get(key, ()):
                used_by_apps_set.add(app_name)

    used_by_apps = sorted(used_by_apps_set, key=str.lower)[:max_items]
    used_by_packages = sorted(rev_names, key=str.lower)[:max_items]
    depends_on_packages = sorted(deps_set, key=str.lower)[:max_items]

    return PackageRelationships(
        package_name=pkg_name,
        used_by_apps=used_by_apps,
        used_by_packages=used_by_packages,
        depends_on_packages=depends_on_packages,
    )
