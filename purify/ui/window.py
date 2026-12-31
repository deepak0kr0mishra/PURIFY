"""Main PURIFY application window."""

from __future__ import annotations

import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from purify import APP_NAME
from purify.cleaners.scanner import scan_cleanup_candidates
from purify.core.history import HistoryStore
from purify.core.inventory import collect_inventory
from purify.core.settings import PurifySettings, load_settings, save_settings
from purify.core.state_machine import OperationState, OperationStateMachine
from purify.core.system_metrics import (
    SystemOverviewSnapshot,
    compute_storage_breakdown,
    read_disk_stats,
)
from purify.ui.dashboard import DashboardPage
from purify.ui.feature_pages import LeftoversPage, StorageExplorerPage, UpdatesPage
from purify.ui.pages import (
    ApplicationsPage,
    CleanerPage,
    HistoryPage,
    PackagesPage,
    SettingsPage,
    SimplePlaceholderPage,
)
from purify.ui.sidebar import PurifySidebar


class PurifyWindow(Adw.ApplicationWindow):
    """Primary desktop window with compact sidebar and 10 native views."""

    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app)
        self.set_title(APP_NAME)
        self.set_default_size(1240, 780)
        self.set_size_request(920, 600)
        self.add_css_class("purify-window")

        self._settings = load_settings()
        self._history = HistoryStore()
        self._sm = OperationStateMachine()
        self._scan_lock = threading.Lock()

        # Root layout: Sidebar | Right pane (HeaderBar + Stack)
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.set_content(root)

        self._sidebar = PurifySidebar(on_navigate=self.navigate)
        root.append(self._sidebar)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        right.set_hexpand(True)
        root.append(right)

        header = Adw.HeaderBar()
        header.add_css_class("purify-headerbar")
        header.set_show_title(False)
        right.append(header)

        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(140)
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)
        right.append(self._stack)

        # Build pages
        self._dashboard = DashboardPage(
            on_scan=self.start_system_scan,
            on_review_cleanup=lambda: self.navigate("cleaner"),
            on_navigate=self.navigate,
            on_open_packages_filter=self._open_packages_with_filter,
        )
        self._apps_page = ApplicationsPage(
            history=self._history,
            on_refresh_needed=self.start_system_scan,
        )
        self._packages_page = PackagesPage(
            history=self._history,
            on_refresh_needed=self.start_system_scan,
        )
        self._cleaner_page = CleanerPage(
            on_scan=self.start_system_scan,
            history=self._history,
        )
        self._leftovers_page = LeftoversPage(
            settings=self._settings,
            history=self._history,
            on_refresh_needed=self.start_system_scan,
        )
        self._storage_page = StorageExplorerPage(history=self._history)
        self._updates_page = UpdatesPage(
            settings=self._settings,
            history=self._history,
            on_refresh_needed=self.start_system_scan,
        )
        self._protection_page = SimplePlaceholderPage(
            "System Protection",
            "Conservative protection rules preventing removal of essential Ubuntu packages and kernels.",
            "security-high-symbolic",
            "Protection engine active",
            "Essential Debian packages, Priority: required packages, active kernels, bootloaders, and core desktop metapackages are classified as protected and flagged in the Packages view.",
        )
        self._history_page = HistoryPage()
        self._settings_page = SettingsPage(
            self._settings,
            on_change=self._apply_settings,
            on_uninstall_complete=app.quit,
        )

        self._stack.add_named(self._dashboard, "overview")
        self._stack.add_named(self._apps_page, "applications")
        self._stack.add_named(self._packages_page, "packages")
        self._stack.add_named(self._cleaner_page, "cleaner")
        self._stack.add_named(self._leftovers_page, "leftovers")
        self._stack.add_named(self._storage_page, "storage")
        self._stack.add_named(self._updates_page, "updates")
        self._stack.add_named(self._protection_page, "protection")
        self._stack.add_named(self._history_page, "history")
        self._stack.add_named(self._settings_page, "settings")

        # Apply theme + load initial real disk metrics immediately (fast, non-blocking)
        self._apply_settings(self._settings, persist=False)
        try:
            self._dashboard.update_initial_disk(read_disk_stats("/"))
        except OSError:
            pass
        self._refresh_history()
        self._sidebar.select_page("overview")

        # Trigger initial read-only background scan shortly after window shows
        GLib.idle_add(self._schedule_initial_scan)

    def _schedule_initial_scan(self) -> bool:
        self.start_system_scan()
        return False

    def _open_packages_with_filter(self, filter_name: str) -> None:
        self._packages_page.set_filter(filter_name)
        self.navigate("packages")

    def navigate(self, page_id: str) -> None:
        if self._stack.get_child_by_name(page_id) is not None:
            self._stack.set_visible_child_name(page_id)
            self._sidebar.select_page(page_id)
            if page_id == "history":
                self._refresh_history()
            elif page_id == "storage":
                self._storage_page.ensure_initial_scan()

    def _apply_settings(self, settings: PurifySettings, *, persist: bool = True) -> None:
        self._settings = settings
        if persist:
            save_settings(settings)

        style_mgr = Adw.StyleManager.get_default()
        if settings.theme == "light":
            style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            self.add_css_class("purify-light")
            is_light = True
        elif settings.theme == "system":
            style_mgr.set_color_scheme(Adw.ColorScheme.DEFAULT)
            is_light = not style_mgr.get_dark()
            if is_light:
                self.add_css_class("purify-light")
            else:
                self.remove_css_class("purify-light")
        else:
            style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            self.remove_css_class("purify-light")
            is_light = False

        self._dashboard.set_light_mode(is_light)
        self._storage_page.set_light_mode(is_light)
        self._dashboard.set_reduced_motion(settings.reduced_motion)
        self._leftovers_page.set_settings(settings)
        self._updates_page.set_settings(settings)
        self._stack.set_transition_duration(0 if settings.reduced_motion else 140)

    def _refresh_history(self) -> None:
        try:
            self._history_page.set_entries(self._history.list_entries(limit=100))
        except Exception:
            pass

    def start_system_scan(self) -> None:
        if not self._scan_lock.acquire(blocking=False):
            return
        if not self._sm.can_transition(OperationState.SCANNING):
            self._scan_lock.release()
            return
        self._sm.transition(OperationState.SCANNING)
        self._dashboard.set_scanning(True, "Scanning installed software, caches, and storage (read-only)…")

        include_dev = self._settings.include_developer_caches
        worker = threading.Thread(target=self._run_scan_worker, args=(include_dev,), daemon=True)
        worker.start()

    def _run_scan_worker(self, include_dev: bool) -> None:
        started = time.monotonic()
        try:
            disk = read_disk_stats("/")
            inv = collect_inventory()
            cleaner = scan_cleanup_candidates(include_developer_caches=include_dev)
            breakdown = compute_storage_breakdown(
                disk,
                apt_cache_bytes=cleaner.apt_cache_bytes,
                dev_cache_bytes=cleaner.dev_cache_bytes,
                temp_cache_bytes=cleaner.temp_cache_bytes,
                user_cache_bytes=cleaner.user_cache_bytes,
            )
            warnings = list(inv.warnings) + list(cleaner.warnings)
            status_msg = (
                "Scan complete (some locations could not be scanned)."
                if warnings
                else "Scan complete. Read-only inspection finished with no changes made."
            )
            snap = SystemOverviewSnapshot(
                timestamp=time.time(),
                disk=disk,
                app_count=len(inv.apps),
                package_count=len(inv.packages),
                update_count=inv.update_count if inv.packages else None,
                autoremove_count=inv.autoremove_count if inv.packages else None,
                residual_config_count=inv.residual_config_count if inv.packages else None,
                duplicate_candidate_count=len(inv.duplicate_candidates),
                reclaimable_bytes=cleaner.total_reclaimable_bytes,
                largest_cache_name=cleaner.largest_cache_name,
                largest_cache_bytes=cleaner.largest_cache_bytes,
                breakdown=breakdown,
                partial_errors=warnings,
                status_message=status_msg,
            )
            duration = time.monotonic() - started
            self._history.record(
                operation_type="scan",
                target="System overview & caches",
                result="scan",
                estimated_bytes=cleaner.total_reclaimable_bytes,
                duration_seconds=duration,
                error_summary="; ".join(warnings[:2]) if warnings else "",
            )
            GLib.idle_add(self._on_scan_success, snap, inv, cleaner)
        except Exception as exc:
            duration = time.monotonic() - started
            try:
                self._history.record(
                    operation_type="scan",
                    target="System overview",
                    result="failed",
                    duration_seconds=duration,
                    error_summary=str(exc),
                )
            except Exception:
                pass
            GLib.idle_add(self._on_scan_error, str(exc))

    def _on_scan_success(self, snap: SystemOverviewSnapshot, inv, cleaner) -> bool:
        try:
            last_cleanup = self._history.last_cleanup()
            self._dashboard.set_scanning(False)
            self._dashboard.apply_snapshot(snap, last_cleanup=last_cleanup)
            self._apps_page.set_inventory(inv)
            self._packages_page.set_inventory(inv)
            self._cleaner_page.set_results(cleaner)
            self._storage_page.apply_snapshot(snap)
            self._leftovers_page.set_inventory(inv)
            self._updates_page.set_inventory(inv)
            self._refresh_history()
            self._sm.transition(OperationState.READY)
        finally:
            self._scan_lock.release()
        return False

    def _on_scan_error(self, message: str) -> bool:
        try:
            self._dashboard.set_scanning(False, f"Scan failed: {message}")
            self._sm.transition(OperationState.FAILED)
        finally:
            self._scan_lock.release()
        return False
