"""Unit tests for Leftover Hunter, Storage Explorer, Duplicate Finder, Trash, and Updates."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from purify.cleaners.scanner import _parse_size_to_bytes
from purify.core.inventory import InstalledApp, PackageInfo
from purify.core.leftovers import scan_leftovers
from purify.core.storage_explorer import find_duplicate_files, scan_directory
from purify.core.trash import move_to_trash
from purify.core.updates import scan_updates


class LeftoversTests(unittest.TestCase):
    def test_detects_residual_and_orphan_skips_protected_and_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            # Protected system dir (must NOT be flagged)
            (home / ".config" / "gtk-3.0").mkdir(parents=True)
            (home / ".config" / "gtk-3.0" / "big").write_bytes(b"g" * 100_000)
            # Known installed app dir (must NOT be flagged)
            (home / ".config" / "firefox").mkdir(parents=True)
            (home / ".config" / "firefox" / "data").write_bytes(b"f" * 100_000)
            # Orphaned dir >= 64 KB (MUST be flagged)
            orphan = home / ".config" / "old-removed-app"
            orphan.mkdir(parents=True)
            (orphan / "blob").write_bytes(b"o" * 90_000)
            # Excluded orphan (must NOT be flagged)
            ignored = home / ".config" / "ignored-app"
            ignored.mkdir(parents=True)
            (ignored / "blob").write_bytes(b"i" * 90_000)

            apps = [InstalledApp(app_id="firefox", name="Firefox", source="APT", package_name="firefox")]
            pkgs = [
                PackageInfo(
                    name="firefox",
                    version="1.0",
                    candidate_version="1.0",
                    architecture="amd64",
                    source="APT",
                    installed_size_bytes=1000,
                    status="installed",
                    is_auto_installed=False,
                    is_essential=False,
                    is_protected=False,
                    is_upgradable=False,
                    is_autoremove_candidate=False,
                ),
                PackageInfo(
                    name="some-removed-pkg",
                    version="—",
                    candidate_version="",
                    architecture="amd64",
                    source="APT",
                    installed_size_bytes=0,
                    status="residual-config",
                    is_auto_installed=False,
                    is_essential=False,
                    is_protected=False,
                    is_upgradable=False,
                    is_autoremove_candidate=False,
                ),
            ]
            res = scan_leftovers(
                apps=apps,
                packages=pkgs,
                excluded_paths=[str(ignored)],
                home=home,
                check_system_tools=False,
            )
            names = [c.name for c in res.candidates]
            self.assertIn("some-removed-pkg", names)
            self.assertIn("old-removed-app", names)
            self.assertNotIn("gtk-3.0", names)
            self.assertNotIn("firefox", names)
            self.assertNotIn("ignored-app", names)


class StorageAndDuplicatesTests(unittest.TestCase):
    def test_scan_directory_sizes_and_largest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sub = root / "videos"
            sub.mkdir()
            (sub / "movie.mp4").write_bytes(b"v" * 20_000)
            (root / "notes.txt").write_bytes(b"n" * 500)

            res = scan_directory(root)
            self.assertEqual(res.total_bytes, 20_500)
            self.assertEqual(res.children[0].name, "videos")
            self.assertEqual(res.largest_files[0].name, "movie.mp4")

    def test_find_duplicate_files_distinguishes_same_size_content(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = root / "a.bin"
            b = root / "b.bin"
            c = root / "c_diff.bin"
            a.write_bytes(b"SAME_CONTENT" * 100)
            b.write_bytes(b"SAME_CONTENT" * 100)
            c.write_bytes(b"DIFF_CONTENT" * 100)
            # Symlink should be ignored
            (root / "link.bin").symlink_to(a)

            res = find_duplicate_files(root, min_size_bytes=100)
            self.assertEqual(len(res.groups), 1)
            self.assertEqual(len(res.groups[0].paths), 2)
            self.assertEqual(res.total_wasted_bytes, a.stat().st_size)

    def test_duplicate_scan_respects_cancel_event(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "x.bin").write_bytes(b"x" * 200)
            ev = threading.Event()
            ev.set()
            res = find_duplicate_files(root, min_size_bytes=100, cancel_event=ev)
            self.assertTrue(res.cancelled)


class TrashAndUpdatesTests(unittest.TestCase):
    def test_move_to_trash_refuses_outside_home_and_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            home = Path(td1)
            outside = Path(td2) / "file.txt"
            outside.write_text("keep", encoding="utf-8")
            ok, msg = move_to_trash(outside, approved_root=home)
            self.assertFalse(ok)
            self.assertIn("Refused", msg)

            link = home / "sym"
            link.symlink_to(outside)
            ok2, msg2 = move_to_trash(link, approved_root=home)
            self.assertFalse(ok2)
            self.assertIn("symlink", msg2)

    def test_updates_offline_returns_apt_only(self) -> None:
        pkgs = [
            PackageInfo(
                name="curl",
                version="8.0",
                candidate_version="8.1",
                architecture="amd64",
                source="APT",
                installed_size_bytes=100,
                status="installed",
                is_auto_installed=False,
                is_essential=False,
                is_protected=False,
                is_upgradable=True,
                is_autoremove_candidate=False,
                summary="transfer data",
            )
        ]
        res = scan_updates(packages=pkgs, offline_mode=True)
        self.assertTrue(res.offline)
        self.assertEqual(len(res.items), 1)
        self.assertEqual(res.items[0].name, "curl")

    def test_journal_size_parser(self) -> None:
        self.assertEqual(_parse_size_to_bytes("Archived and active journals take up 1.5G in the file system."), int(1.5 * 1024**3))
        self.assertEqual(_parse_size_to_bytes("take up 256.0M"), 256 * 1024**2)


if __name__ == "__main__":
    unittest.main()
