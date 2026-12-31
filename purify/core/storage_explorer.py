"""Cancelable Storage Explorer (drill-down + largest files) and Duplicate File Finder."""

from __future__ import annotations

import hashlib
import heapq
import os
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from purify.core.validation import is_virtual_fs_path, safe_dir_size


@dataclass(frozen=True)
class DirChildEntry:
    path: Path
    name: str
    is_dir: bool
    size_bytes: int
    percent_of_parent: float
    partial: bool = False


@dataclass(frozen=True)
class LargeFileEntry:
    path: Path
    name: str
    size_bytes: int


@dataclass(frozen=True)
class DirectoryScanResult:
    root: Path
    total_bytes: int
    children: list[DirChildEntry] = field(default_factory=list)
    largest_files: list[LargeFileEntry] = field(default_factory=list)
    partial: bool = False
    cancelled: bool = False


@dataclass(frozen=True)
class DuplicateGroup:
    sha256: str
    size_bytes: int
    paths: list[Path]

    @property
    def wasted_bytes(self) -> int:
        return self.size_bytes * max(0, len(self.paths) - 1)


@dataclass(frozen=True)
class DuplicateScanResult:
    root: Path
    groups: list[DuplicateGroup] = field(default_factory=list)
    total_wasted_bytes: int = 0
    files_scanned: int = 0
    cancelled: bool = False
    partial: bool = False


def scan_directory(
    root: Path,
    *,
    cancel_event: threading.Event | None = None,
    max_largest_files: int = 25,
) -> DirectoryScanResult:
    """Scan direct children of `root` plus the largest files underneath it."""
    if not root.is_dir() or is_virtual_fs_path(root):
        return DirectoryScanResult(root=root, total_bytes=0, partial=True)

    raw_children: list[tuple[Path, str, bool, int, bool]] = []
    partial = False
    cancelled = False

    try:
        root_dev = root.lstat().st_dev
        with os.scandir(root) as it:
            entries = list(it)
    except OSError:
        return DirectoryScanResult(root=root, total_bytes=0, partial=True)

    for entry in entries:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        p = Path(entry.path)
        if is_virtual_fs_path(p):
            continue
        try:
            if entry.is_symlink():
                continue
            st = entry.stat(follow_symlinks=False)
            if st.st_dev != root_dev:
                continue
            if entry.is_dir(follow_symlinks=False):
                sz, _cnt, p_part = safe_dir_size(p, max_entries=30_000, max_depth=8)
                partial = partial or p_part
                raw_children.append((p, entry.name, True, sz, p_part))
            elif entry.is_file(follow_symlinks=False):
                raw_children.append((p, entry.name, False, st.st_size, False))
        except OSError:
            partial = True

    total = sum(item[3] for item in raw_children)
    raw_children.sort(key=lambda item: item[3], reverse=True)
    children = [
        DirChildEntry(
            path=p,
            name=name,
            is_dir=is_dir,
            size_bytes=sz,
            percent_of_parent=(sz / total * 100.0) if total > 0 else 0.0,
            partial=p_part,
        )
        for p, name, is_dir, sz, p_part in raw_children
    ]

    # Collect largest files recursively (bounded heap, skips symlinks and virtual FS)
    heap: list[tuple[int, str, Path]] = []
    seen_inodes: set[tuple[int, int]] = set()
    stack: list[tuple[Path, int]] = [(root, 0)]
    scanned_count = 0
    max_entries = 60_000

    while stack and not cancelled:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        cur, depth = stack.pop()
        if depth > 8 or scanned_count >= max_entries:
            partial = True
            continue
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if scanned_count >= max_entries:
                        partial = True
                        break
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    try:
                        if entry.is_symlink():
                            continue
                        ep = Path(entry.path)
                        if is_virtual_fs_path(ep):
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if st.st_dev != root_dev:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((ep, depth + 1))
                        elif entry.is_file(follow_symlinks=False):
                            key = (st.st_dev, st.st_ino)
                            if key in seen_inodes:
                                continue
                            seen_inodes.add(key)
                            scanned_count += 1
                            if len(heap) < max_largest_files:
                                heapq.heappush(heap, (st.st_size, ep.name, ep))
                            elif st.st_size > heap[0][0]:
                                heapq.heapreplace(heap, (st.st_size, ep.name, ep))
                    except OSError:
                        partial = True
        except OSError:
            partial = True

    largest = [
        LargeFileEntry(path=p, name=name, size_bytes=sz)
        for sz, name, p in sorted(heap, key=lambda t: t[0], reverse=True)
    ]

    return DirectoryScanResult(
        root=root,
        total_bytes=total,
        children=children,
        largest_files=largest,
        partial=partial,
        cancelled=cancelled,
    )


def _hash_file(path: Path, *, max_bytes: int | None = None) -> str | None:
    h = hashlib.sha256()
    remaining = max_bytes
    try:
        with path.open("rb") as fh:
            while True:
                chunk_size = 65536 if remaining is None else min(65536, remaining)
                if chunk_size <= 0:
                    break
                data = fh.read(chunk_size)
                if not data:
                    break
                h.update(data)
                if remaining is not None:
                    remaining -= len(data)
        return h.hexdigest()
    except OSError:
        return None


def find_duplicate_files(
    root: Path,
    *,
    min_size_bytes: int = 100_000,
    max_files: int = 60_000,
    cancel_event: threading.Event | None = None,
    skip_noise_dirs: bool = True,
) -> DuplicateScanResult:
    """Fast 3-stage duplicate file finder: size -> 64 KB hash -> full SHA-256."""
    if not root.is_dir() or is_virtual_fs_path(root):
        return DuplicateScanResult(root=root, partial=True)

    noise_dirs = {".git", "node_modules", "__pycache__", ".cache", "Trash"} if skip_noise_dirs else set()
    by_size: dict[int, list[Path]] = defaultdict(list)
    seen_inodes: set[tuple[int, int]] = set()
    files_scanned = 0
    partial = False
    cancelled = False

    try:
        root_dev = root.lstat().st_dev
    except OSError:
        return DuplicateScanResult(root=root, partial=True)

    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack and not cancelled:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        cur, depth = stack.pop()
        if depth > 12 or files_scanned >= max_files:
            partial = True
            continue
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if files_scanned >= max_files:
                        partial = True
                        break
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False) and entry.name in noise_dirs:
                            continue
                        ep = Path(entry.path)
                        if is_virtual_fs_path(ep):
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if st.st_dev != root_dev:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((ep, depth + 1))
                        elif entry.is_file(follow_symlinks=False):
                            ino = (st.st_dev, st.st_ino)
                            if ino in seen_inodes:
                                continue
                            seen_inodes.add(ino)
                            files_scanned += 1
                            if st.st_size >= min_size_bytes:
                                by_size[st.st_size].append(ep)
                    except OSError:
                        partial = True
        except OSError:
            partial = True

    groups: list[DuplicateGroup] = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break

        # Stage 2: partial hash (first 64 KB)
        by_partial: dict[str, list[Path]] = defaultdict(list)
        for p in paths:
            ph = _hash_file(p, max_bytes=65536)
            if ph is not None:
                by_partial[ph].append(p)

        # Stage 3: full SHA-256 only for partial-hash collisions
        for p_group in by_partial.values():
            if len(p_group) < 2:
                continue
            by_full: dict[str, list[Path]] = defaultdict(list)
            for p in p_group:
                fh = _hash_file(p, max_bytes=None)
                if fh is not None:
                    by_full[fh].append(p)
            for digest, dup_paths in by_full.items():
                if len(dup_paths) >= 2:
                    dup_paths.sort()
                    groups.append(DuplicateGroup(sha256=digest, size_bytes=size, paths=dup_paths))

    groups.sort(key=lambda g: g.wasted_bytes, reverse=True)
    wasted = sum(g.wasted_bytes for g in groups)
    return DuplicateScanResult(
        root=root,
        groups=groups,
        total_wasted_bytes=wasted,
        files_scanned=files_scanned,
        cancelled=cancelled,
        partial=partial,
    )
