"""Thorough unit and safety tests for PURIFY cleaner execution and app actions."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from purify.cleaners.executor import clear_user_cache_dir, execute_cleanup
from purify.cleaners.scanner import CleanupCandidate
from purify.core.app_actions import (
    execute_app_removal,
    find_app_caches,
    parse_dpkg_search_line,
    preview_app_removal,
    resolve_opt_app_dir,
    verify_removal_output,
)
from purify.core.inventory import InstalledApp


class CleanerExecutorTests(unittest.TestCase):
    def test_clear_user_cache_dir_empties_contents_and_keeps_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cache_dir = home / ".cache" / "thumbnails"
            nested = cache_dir / "normal"
            nested.mkdir(parents=True)
            (cache_dir / "a.png").write_bytes(b"1" * 200)
            (nested / "b.png").write_bytes(b"2" * 300)

            before, reclaimed, err = clear_user_cache_dir(cache_dir, approved_root=home)
            self.assertEqual(err, "")
            self.assertEqual(before, 500)
            self.assertEqual(reclaimed, 500)
            self.assertTrue(cache_dir.is_dir())
            self.assertEqual(list(cache_dir.iterdir()), [])

    def test_clear_user_cache_dir_refuses_outside_home(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            home = Path(td1)
            outside = Path(td2) / "victim"
            outside.mkdir()
            secret = outside / "keep.txt"
            secret.write_text("do not delete", encoding="utf-8")

            before, reclaimed, err = clear_user_cache_dir(outside, approved_root=home)
            self.assertIn("Refused", err)
            self.assertEqual(before, 0)
            self.assertEqual(reclaimed, 0)
            self.assertTrue(secret.is_file())

    def test_clear_user_cache_dir_does_not_follow_symlink_to_outside(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            home = Path(td1)
            outside_dir = Path(td2) / "real_data"
            outside_dir.mkdir()
            outside_file = outside_dir / "precious.bin"
            outside_file.write_bytes(b"X" * 1024)

            cache_dir = home / ".cache" / "demo"
            cache_dir.mkdir(parents=True)
            (cache_dir / "link_dir").symlink_to(outside_dir)
            (cache_dir / "local.tmp").write_bytes(b"A" * 128)

            before, reclaimed, err = clear_user_cache_dir(cache_dir, approved_root=home)
            self.assertEqual(err, "")
            self.assertEqual(before, 128)
            self.assertEqual(reclaimed, 128)
            # Symlink removed, but outside target directory & file are completely intact!
            self.assertFalse((cache_dir / "link_dir").exists())
            self.assertTrue(outside_file.is_file())
            self.assertEqual(outside_file.stat().st_size, 1024)

    def test_clear_user_cache_dir_refuses_symlink_root(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            home = Path(td1)
            outside_dir = Path(td2) / "real"
            outside_dir.mkdir()
            (outside_dir / "keep").write_bytes(b"Z" * 50)
            cache_parent = home / ".cache"
            cache_parent.mkdir(parents=True)
            sym_cache = cache_parent / "thumbnails"
            sym_cache.symlink_to(outside_dir)

            _b, reclaimed, err = clear_user_cache_dir(sym_cache, approved_root=home)
            self.assertIn("Refused", err)
            self.assertEqual(reclaimed, 0)
            self.assertTrue((outside_dir / "keep").is_file())

    def test_execute_cleanup_skips_unapproved_rule_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            evil = home / "important"
            evil.mkdir()
            (evil / "doc.txt").write_text("important", encoding="utf-8")

            cand = CleanupCandidate(
                rule_id="arbitrary-evil-rule",
                name="Evil",
                category="advanced",
                description="bad",
                path=str(evil),
                size_bytes=9,
                file_count=1,
                risk="Review",
                requires_auth=False,
                reversible=False,
                consequence="none",
            )
            report = execute_cleanup([cand], approved_home=home)
            self.assertEqual(report.skipped, 1)
            self.assertEqual(report.succeeded, 0)
            self.assertTrue((evil / "doc.txt").is_file())

    def test_execute_cleanup_trash_also_clears_trashinfo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            trash_files = home / ".local" / "share" / "Trash" / "files"
            trash_info = home / ".local" / "share" / "Trash" / "info"
            trash_files.mkdir(parents=True)
            trash_info.mkdir(parents=True)
            (trash_files / "old.zip").write_bytes(b"0" * 400)
            (trash_info / "old.zip.trashinfo").write_text("[Trash Info]\n", encoding="utf-8")

            cand = CleanupCandidate(
                rule_id="user-trash",
                name="User Trash",
                category="advanced",
                description="trash",
                path=str(trash_files),
                size_bytes=400,
                file_count=1,
                risk="Review",
                requires_auth=False,
                reversible=False,
                consequence="permanent",
            )
            report = execute_cleanup([cand], approved_home=home)
            self.assertEqual(report.succeeded, 1)
            self.assertEqual(report.total_actual_bytes, 400)
            self.assertEqual(list(trash_files.iterdir()), [])
            self.assertEqual(list(trash_info.iterdir()), [])


class AppActionsTests(unittest.TestCase):
    def test_find_app_caches_matches_exact_name_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / ".cache" / "firefox").mkdir(parents=True)
            (home / ".cache" / "firefox" / "cache.bin").write_bytes(b"f" * 256)
            (home / ".cache" / "firefox-unrelated-app").mkdir(parents=True)
            (home / ".cache" / "firefox-unrelated-app" / "x.bin").write_bytes(b"u" * 512)

            app = InstalledApp(
                app_id="firefox_firefox",
                name="Firefox",
                source="Snap",
                package_name="firefox",
            )
            caches = find_app_caches(app, home=home)
            self.assertEqual(len(caches), 1)
            self.assertEqual(caches[0].path, home / ".cache" / "firefox")
            self.assertEqual(caches[0].size_bytes, 256)

    def test_preview_blocks_protected_apt_packages(self) -> None:
        for pkg in ("apt", "systemd", "ubuntu-desktop", "linux-image-6.8.0-generic"):
            app = InstalledApp(app_id=pkg, name=pkg, source="APT", package_name=pkg)
            plan = preview_app_removal(app)
            self.assertTrue(plan.blocked, f"Expected {pkg} to be blocked")
            res = execute_app_removal(plan)
            self.assertFalse(res.success)

    def test_preview_snap_and_flatpak_and_invalid_ids(self) -> None:
        snap_app = InstalledApp(app_id="vlc_vlc", name="VLC", source="Snap", package_name="vlc")
        snap_plan = preview_app_removal(snap_app)
        self.assertTrue(snap_plan.supported)
        self.assertFalse(snap_plan.blocked)
        self.assertEqual(snap_plan.package_id, "vlc")
        self.assertTrue(snap_plan.requires_auth)

        fp_app = InstalledApp(
            app_id="org.mozilla.firefox", name="Firefox", source="Flatpak", package_name="org.mozilla.firefox"
        )
        fp_plan = preview_app_removal(fp_app)
        self.assertTrue(fp_plan.supported)
        self.assertFalse(fp_plan.blocked)
        self.assertEqual(fp_plan.package_id, "org.mozilla.firefox")

        bad_fp = InstalledApp(app_id="bad..id", name="Bad", source="Flatpak", package_name="bad..id")
        bad_plan = preview_app_removal(bad_fp)
        self.assertTrue(bad_plan.blocked)

    def test_preview_manual_app_is_honestly_blocked(self) -> None:
        manual = InstalledApp(app_id="custom", name="Custom Tool", source="Manual")
        plan = preview_app_removal(manual)
        self.assertFalse(plan.supported)
        self.assertTrue(plan.blocked)

    def test_parse_dpkg_search_line_preserves_multiarch(self) -> None:
        self.assertEqual(
            parse_dpkg_search_line("xterm:i386: /usr/share/applications/debian-xterm.desktop"),
            "xterm:i386",
        )
        self.assertEqual(
            parse_dpkg_search_line("firefox: /usr/share/applications/firefox.desktop"),
            "firefox",
        )
        self.assertEqual(
            parse_dpkg_search_line("libfoo:amd64, libfoo:i386: /usr/share/doc/libfoo"),
            "libfoo:amd64",
        )

    def test_verify_removal_output_catches_noop_apt_exit_zero(self) -> None:
        app = InstalledApp(app_id="debian-xterm", name="XTerm", source="APT", package_name="xterm")
        plan = preview_app_removal(app)
        ok, msg = verify_removal_output(plan, "Package 'xterm' is not installed, so not removed\n", "")
        self.assertFalse(ok)
        self.assertIn("nothing was removed", msg.lower())

    def test_resolve_opt_app_dir_safety(self) -> None:
        self.assertEqual(resolve_opt_app_dir("/opt/balena-etcher/balena-etcher"), Path("/opt/balena-etcher"))
        self.assertIsNone(resolve_opt_app_dir("/opt/"))
        self.assertIsNone(resolve_opt_app_dir("/usr/bin/python3"))
        self.assertIsNone(resolve_opt_app_dir("/opt/../etc/passwd"))


if __name__ == "__main__":
    unittest.main()
