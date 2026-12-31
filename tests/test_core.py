"""Unit tests for PURIFY core backend (GTK-free)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from purify.core.formatting import format_bytes, format_duration
from purify.core.history import HistoryStore
from purify.core.installer import get_install_paths, is_installed, uninstall_self
from purify.core.inventory import InstalledApp, detect_duplicate_candidates
from purify.core.settings import PurifySettings, load_settings, save_settings
from purify.core.state_machine import (
    InvalidStateTransition,
    OperationState,
    OperationStateMachine,
)
from purify.core.system_metrics import read_disk_stats
from purify.core.validation import (
    is_symlink_or_escapes,
    is_valid_flatpak_id,
    is_valid_package_name,
    is_within_root,
    safe_dir_size,
)


class FormattingTests(unittest.TestCase):
    def test_format_bytes(self) -> None:
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1_500), "1.5 KB")
        self.assertEqual(format_bytes(2_400_000_000), "2.4 GB")
        self.assertEqual(format_bytes(None), "Unknown")
        self.assertEqual(format_bytes(-10), "Unknown")

    def test_format_duration(self) -> None:
        self.assertEqual(format_duration(0.25), "250 ms")
        self.assertEqual(format_duration(2.5), "2.5 s")
        self.assertEqual(format_duration(125), "2m 5s")


class ValidationTests(unittest.TestCase):
    def test_package_name_validation(self) -> None:
        self.assertTrue(is_valid_package_name("firefox"))
        self.assertTrue(is_valid_package_name("libstdc++6:amd64"))
        self.assertFalse(is_valid_package_name(""))
        self.assertFalse(is_valid_package_name("pkg; rm -rf /"))
        self.assertFalse(is_valid_package_name("../etc/passwd"))

    def test_flatpak_id_validation(self) -> None:
        self.assertTrue(is_valid_flatpak_id("org.mozilla.firefox"))
        self.assertFalse(is_valid_flatpak_id("org..bad"))
        self.assertFalse(is_valid_flatpak_id("bad id"))

    def test_symlink_escape_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            root = Path(td1)
            outside = Path(td2) / "secret.txt"
            outside.write_text("secret", encoding="utf-8")
            link = root / "escape"
            link.symlink_to(outside)

            self.assertTrue(is_symlink_or_escapes(link, root))
            self.assertFalse(is_within_root(link, root))

            safe_file = root / "ok.txt"
            safe_file.write_text("hello", encoding="utf-8")
            self.assertFalse(is_symlink_or_escapes(safe_file, root))
            self.assertTrue(is_within_root(safe_file, root))

    def test_safe_dir_size_skips_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            root = Path(td1)
            (root / "a.bin").write_bytes(b"x" * 100)
            outside = Path(td2) / "big.bin"
            outside.write_bytes(b"y" * 5000)
            (root / "link.bin").symlink_to(outside)
            total, count, _partial = safe_dir_size(root)
            self.assertEqual(total, 100)
            self.assertEqual(count, 1)


class StateMachineTests(unittest.TestCase):
    def test_valid_and_invalid_transitions(self) -> None:
        sm = OperationStateMachine()
        self.assertEqual(sm.state, OperationState.IDLE)
        sm.transition(OperationState.SCANNING)
        self.assertTrue(sm.is_busy)
        with self.assertRaises(InvalidStateTransition):
            sm.transition(OperationState.EXECUTING)
        sm.transition(OperationState.READY)
        self.assertFalse(sm.is_busy)


class SettingsAndHistoryTests(unittest.TestCase):
    def test_settings_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            s = PurifySettings(theme="light", reduced_motion=True)
            save_settings(s, p)
            loaded = load_settings(p)
            self.assertEqual(loaded.theme, "light")
            self.assertTrue(loaded.reduced_motion)

    def test_history_store(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "history.db"
            store = HistoryStore(db)
            store.record(operation_type="scan", target="System", result="scan", estimated_bytes=1234)
            entries = store.list_entries()
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].estimated_bytes, 1234)
            self.assertIsNone(store.last_cleanup())
            store.clear()
            self.assertEqual(len(store.list_entries()), 0)


class MetricsAndDuplicatesTests(unittest.TestCase):
    def test_read_disk_stats(self) -> None:
        stats = read_disk_stats("/")
        self.assertGreater(stats.total_bytes, 0)
        self.assertGreaterEqual(stats.percent_used, 0.0)
        self.assertLessEqual(stats.percent_used, 100.0)

    def test_duplicate_detection(self) -> None:
        apps = [
            InstalledApp(app_id="firefox", name="Firefox", source="APT"),
            InstalledApp(app_id="firefox_firefox", name="Firefox", source="Snap"),
            InstalledApp(app_id="gedit", name="Text Editor", source="APT"),
        ]
        dups = detect_duplicate_candidates(apps)
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0][0], "Firefox")


class InstallerTests(unittest.TestCase):
    def test_uninstall_self_keeps_or_removes_user_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            paths = get_install_paths(home=home)
            (paths.app_dir / "purify").mkdir(parents=True)
            (paths.app_dir / "purify" / "__init__.py").write_text("", encoding="utf-8")
            paths.launcher.parent.mkdir(parents=True, exist_ok=True)
            paths.launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            paths.desktop_entry.parent.mkdir(parents=True, exist_ok=True)
            paths.desktop_entry.write_text("[Desktop Entry]\n", encoding="utf-8")
            paths.icon_file.parent.mkdir(parents=True, exist_ok=True)
            paths.icon_file.write_text("<svg/>", encoding="utf-8")
            paths.config_dir.mkdir(parents=True, exist_ok=True)
            (paths.config_dir / "settings.json").write_text("{}", encoding="utf-8")
            paths.history_db.write_bytes(b"sqlite")

            self.assertTrue(is_installed(paths=paths))
            removed, errors = uninstall_self(
                remove_user_data=False, paths=paths, refresh_desktop_db=False
            )
            self.assertEqual(errors, [])
            self.assertGreaterEqual(len(removed), 4)
            self.assertFalse(is_installed(paths=paths))
            self.assertTrue((paths.config_dir / "settings.json").is_file())
            self.assertTrue(paths.history_db.is_file())

            # Full purge removes settings and history too
            removed2, errors2 = uninstall_self(
                remove_user_data=True, paths=paths, refresh_desktop_db=False
            )
            self.assertEqual(errors2, [])
            self.assertGreaterEqual(len(removed2), 2)
            self.assertFalse(paths.config_dir.exists())
            self.assertFalse(paths.history_db.exists())


if __name__ == "__main__":
    unittest.main()
