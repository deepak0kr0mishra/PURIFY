"""Interactive views for Leftover Hunter, Storage Explorer + Duplicates, and Update Center."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from purify.core.app_actions import open_in_file_manager
from purify.core.formatting import format_bytes
from purify.core.history import HistoryStore
from purify.core.inventory import InventorySnapshot
from purify.core.leftovers import (
    LeftoverCandidate,
    LeftoverScanResult,
    purge_apt_residual,
    scan_leftovers,
)
from purify.core.settings import PurifySettings, save_settings
from purify.core.storage_explorer import (
    DirectoryScanResult,
    DuplicateScanResult,
    find_duplicate_files,
    scan_directory,
)
from purify.core.system_metrics import SystemOverviewSnapshot
from purify.core.trash import move_to_trash
from purify.core.updates import UpdateItem, UpdateScanResult, apply_update, scan_updates
from purify.widgets.donut_chart import StorageDonutChart
from purify.widgets.empty_state import make_chip, make_empty_state, make_page_header


def _page_container() -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    box.set_margin_top(28)
    box.set_margin_bottom(32)
    box.set_margin_start(32)
    box.set_margin_end(32)
    return box


def _clear_box(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


# ---------------------------------------------------------------------------
# 1. LEFTOVER HUNTER PAGE
# ---------------------------------------------------------------------------
class LeftoversPage(Gtk.ScrolledWindow):
    """Leftover Hunter: APT residual configs and possible orphaned user folders."""

    def __init__(
        self,
        *,
        settings: PurifySettings,
        history: HistoryStore,
        on_refresh_needed: Callable[[], None],
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class("purify-scroll-clean")
        self._settings = settings
        self._history = history
        self._on_refresh_needed = on_refresh_needed
        self._inventory: InventorySnapshot | None = None
        self._scanning = False

        container = _page_container()
        self.set_child(container)

        self._chip = make_chip("Not scanned", "neutral")
        self._scan_btn = Gtk.Button(label="Scan leftovers")
        self._scan_btn.add_css_class("purify-btn-primary")
        self._scan_btn.connect("clicked", lambda _b: self.start_scan())
        trailing = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        trailing.append(self._chip)
        trailing.append(self._scan_btn)
        container.append(
            make_page_header(
                "Leftovers",
                "Detect residual APT configs and possible orphaned app folders. User folders move safely to Trash.",
                trailing=trailing,
            )
        )

        self._list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._list_box.add_css_class("purify-list-box")
        self._list_box.append(
            make_empty_state(
                "folder-symbolic",
                "No leftover scan run yet",
                "Click “Scan leftovers” to inspect residual APT package configs and unmatched user folders.",
                action_label="Scan leftovers",
                on_action=self.start_scan,
            )
        )
        container.append(self._list_box)

    def set_inventory(self, inv: InventorySnapshot) -> None:
        self._inventory = inv

    def set_settings(self, settings: PurifySettings) -> None:
        self._settings = settings

    def start_scan(self) -> None:
        if self._scanning:
            return
        self._scanning = True
        self._scan_btn.set_sensitive(False)
        self._chip.set_label("Scanning…")
        inv = self._inventory or InventorySnapshot()
        excluded = list(self._settings.excluded_paths)
        threading.Thread(
            target=self._scan_worker,
            args=(inv, excluded),
            daemon=True,
        ).start()

    def _scan_worker(self, inv: InventorySnapshot, excluded: list[str]) -> None:
        res = scan_leftovers(
            apps=inv.apps,
            packages=inv.packages,
            excluded_paths=excluded,
        )
        GLib.idle_add(self._on_scan_done, res)

    def _on_scan_done(self, res: LeftoverScanResult) -> bool:
        self._scanning = False
        self._scan_btn.set_sensitive(True)
        self._chip.set_label(f"{len(res.candidates)} items · {format_bytes(res.total_bytes)}")
        _clear_box(self._list_box)

        if not res.candidates:
            self._list_box.append(
                make_empty_state(
                    "emblem-ok-symbolic",
                    "Your selected directories contain no detectable application leftovers.",
                    "No residual APT configs or orphaned app folders were found.",
                )
            )
            return False

        for cand in res.candidates[:120]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.add_css_class("purify-row")

            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            col.set_hexpand(True)
            title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            title_row.append(Gtk.Label(label=cand.name, xalign=0))
            conf_var = "warn" if cand.kind == "apt-residual" else "info"
            title_row.append(make_chip(cand.confidence, conf_var))
            if cand.size_bytes > 0:
                title_row.append(make_chip(format_bytes(cand.size_bytes), "neutral"))
            col.append(title_row)

            reason = Gtk.Label(label=cand.reason, xalign=0)
            reason.add_css_class("purify-brand-tagline")
            reason.set_wrap(True)
            col.append(reason)

            p_lbl = Gtk.Label(label=cand.path, xalign=0)
            p_lbl.add_css_class("purify-mono")
            p_lbl.add_css_class("purify-muted")
            p_lbl.set_ellipsize(3)
            col.append(p_lbl)
            row.append(col)

            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            actions.set_valign(Gtk.Align.CENTER)

            if cand.kind != "apt-residual":
                open_btn = Gtk.Button(label="Open")
                open_btn.add_css_class("purify-btn-secondary")
                open_btn.connect("clicked", lambda _b, c=cand: open_in_file_manager(c.path))
                actions.append(open_btn)

            ignore_btn = Gtk.Button(label="Ignore")
            ignore_btn.add_css_class("purify-btn-secondary")
            ignore_btn.connect("clicked", lambda _b, c=cand: self._ignore_candidate(c))
            actions.append(ignore_btn)

            if cand.kind == "apt-residual":
                act_btn = Gtk.Button(label="Purge")
                act_btn.add_css_class("purify-btn-danger")
                act_btn.connect("clicked", lambda _b, c=cand: self._confirm_purge(c))
            else:
                act_btn = Gtk.Button(label="Move to Trash")
                act_btn.add_css_class("purify-btn-danger")
                act_btn.connect("clicked", lambda _b, c=cand: self._confirm_trash(c))
            actions.append(act_btn)

            row.append(actions)
            self._list_box.append(row)
        return False

    def _ignore_candidate(self, cand: LeftoverCandidate) -> None:
        key = cand.package_name if cand.kind == "apt-residual" else cand.path
        if key not in self._settings.excluded_paths:
            self._settings.excluded_paths.append(key)
            save_settings(self._settings)
        self.start_scan()

    def _confirm_trash(self, cand: LeftoverCandidate) -> None:
        dlg = Adw.AlertDialog.new(
            f"Move {cand.name} to Trash?",
            f"Path: {cand.path}\nEstimated size: {format_bytes(cand.size_bytes)}\n\n"
            "This is reversible — you can restore it from your desktop Trash.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("trash", "Move to Trash")
        dlg.set_response_appearance("trash", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "trash":
                return
            ok, msg = move_to_trash(Path(cand.path))
            self._history.record(
                operation_type="leftover-trash",
                target=cand.path,
                result="success" if ok else "failed",
                estimated_bytes=cand.size_bytes,
                actual_bytes=cand.size_bytes if ok else 0,
                error_summary="" if ok else msg,
            )
            res_dlg = Adw.AlertDialog.new("Moved to Trash" if ok else "Could not move to Trash", msg)
            res_dlg.add_response("ok", "OK")
            res_dlg.present(self.get_root())
            if ok:
                self.start_scan()

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())

    def _confirm_purge(self, cand: LeftoverCandidate) -> None:
        dlg = Adw.AlertDialog.new(
            f"Purge residual config for {cand.package_name}?",
            f"Command: pkexec dpkg --purge {cand.package_name}\n\n"
            "Administrator authentication will be requested. Only leftover config files for this already-removed package will be purged.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("purge", "Purge")
        dlg.set_response_appearance("purge", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "purge":
                return
            threading.Thread(target=self._purge_worker, args=(cand,), daemon=True).start()

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())

    def _purge_worker(self, cand: LeftoverCandidate) -> None:
        ok, cancelled, msg = purge_apt_residual(cand.package_name)
        self._history.record(
            operation_type="purge-residual",
            target=cand.package_name,
            result="success" if ok else ("cancelled" if cancelled else "failed"),
            error_summary="" if ok else msg,
        )
        GLib.idle_add(self._on_purge_done, ok, cancelled, msg)

    def _on_purge_done(self, ok: bool, cancelled: bool, msg: str) -> bool:
        title = "Purged" if ok else ("Cancelled" if cancelled else "Purge failed")
        dlg = Adw.AlertDialog.new(title, msg)
        dlg.add_response("ok", "OK")
        dlg.present(self.get_root())
        if ok:
            # Refresh leftovers immediately from live dpkg-query (never stale inventory!)
            self.start_scan()
            self._on_refresh_needed()
        return False


# ---------------------------------------------------------------------------
# 2 & 6. STORAGE EXPLORER + LARGEST FILES + DUPLICATE FILE FINDER
# ---------------------------------------------------------------------------
class StorageExplorerPage(Gtk.ScrolledWindow):
    """Storage donut chart, cancelable folder explorer, largest files, and duplicate finder."""

    def __init__(self, *, history: HistoryStore) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class("purify-scroll-clean")
        self._history = history
        self._current_root = Path.home()
        self._cancel_event: threading.Event | None = None
        self._dup_cancel: threading.Event | None = None
        self._has_auto_scanned = False
        self._min_dup_bytes = 100_000

        container = _page_container()
        self.set_child(container)
        container.append(
            make_page_header(
                "Storage",
                "Visual disk breakdown, interactive folder drill-down, largest files, and duplicate file finder.",
            )
        )

        # Top card: Donut chart + Legend
        chart_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=28)
        chart_card.add_css_class("purify-card")
        self._donut = StorageDonutChart(size=200)
        chart_card.append(self._donut)
        self._legend = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._legend.set_hexpand(True)
        self._legend.set_valign(Gtk.Align.CENTER)
        self._legend.append(
            make_empty_state(
                "drive-harddisk-symbolic",
                "Waiting for scan",
                "Run a system scan on Overview to populate the storage chart.",
            )
        )
        chart_card.append(self._legend)
        container.append(chart_card)

        # Explorer controls
        ctrl = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._path_lbl = Gtk.Label(label=str(self._current_root), xalign=0)
        self._path_lbl.add_css_class("purify-mono")
        self._path_lbl.set_hexpand(True)
        self._path_lbl.set_ellipsize(3)
        ctrl.append(self._path_lbl)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        ctrl.append(self._spinner)

        up_btn = Gtk.Button(label="Up")
        up_btn.add_css_class("purify-btn-secondary")
        up_btn.connect("clicked", lambda _b: self._go_up())
        ctrl.append(up_btn)

        for label, target in (
            ("Home", Path.home()),
            ("Downloads", Path.home() / "Downloads"),
            ("Pictures", Path.home() / "Pictures"),
            ("Videos", Path.home() / "Videos"),
        ):
            if target.is_dir():
                b = Gtk.Button(label=label)
                b.add_css_class("purify-btn-secondary")
                b.connect("clicked", lambda _b, p=target: self.scan_folder(p))
                ctrl.append(b)

        self._scan_dir_btn = Gtk.Button(label="Analyze folder")
        self._scan_dir_btn.add_css_class("purify-btn-primary")
        self._scan_dir_btn.connect("clicked", lambda _b: self.scan_folder(self._current_root))
        ctrl.append(self._scan_dir_btn)

        self._cancel_btn = Gtk.Button(label="Cancel")
        self._cancel_btn.add_css_class("purify-btn-secondary")
        self._cancel_btn.set_visible(False)
        self._cancel_btn.connect("clicked", lambda _b: self._cancel_scans())
        ctrl.append(self._cancel_btn)
        container.append(ctrl)

        self._status_lbl = Gtk.Label(label="Select a folder above or click Analyze folder.", xalign=0)
        self._status_lbl.add_css_class("purify-brand-tagline")
        container.append(self._status_lbl)

        # Sub-tabs: Folders | Largest files | Duplicate files
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        switcher = Gtk.StackSwitcher(stack=self._stack)
        switcher.set_halign(Gtk.Align.START)

        dup_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        dup_row.append(switcher)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        dup_row.append(spacer)

        self._dup_min_dd = Gtk.DropDown(
            model=Gtk.StringList.new(["≥ 10 KB", "≥ 100 KB", "≥ 1 MB", "≥ 10 MB"])
        )
        self._dup_min_dd.set_selected(1)  # default ≥ 100 KB
        self._dup_min_dd.connect("notify::selected", self._on_dup_min_changed)
        dup_row.append(self._dup_min_dd)

        self._dup_btn = Gtk.Button(label="Find duplicates")
        self._dup_btn.add_css_class("purify-btn-primary")
        self._dup_btn.connect("clicked", lambda _b: self.start_duplicate_scan())
        dup_row.append(self._dup_btn)
        container.append(dup_row)

        self._folders_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._folders_box.add_css_class("purify-list-box")
        self._folders_box.append(
            make_empty_state(
                "folder-symbolic",
                "Ready to analyze",
                "Click “Analyze folder” to inspect subfolders and file sizes inside this directory.",
            )
        )
        self._largest_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._largest_box.add_css_class("purify-list-box")
        self._largest_box.append(
            make_empty_state(
                "text-x-generic-symbolic",
                "No largest files scanned yet",
                "Click “Analyze folder” to locate the largest files in this directory.",
            )
        )
        self._dups_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._dups_box.add_css_class("purify-list-box")
        self._dups_box.append(
            make_empty_state(
                "edit-copy-symbolic",
                "Duplicate finder ready",
                "Click “Find duplicates (≥ 1 MB)” to scan the current folder with fast size + SHA-256 matching.",
            )
        )

        self._stack.add_titled(self._folders_box, "folders", "Folders & Files")
        self._stack.add_titled(self._largest_box, "largest", "Largest Files")
        self._stack.add_titled(self._dups_box, "duplicates", "Duplicates")
        container.append(self._stack)

    def set_light_mode(self, is_light: bool) -> None:
        self._donut.set_light_mode(is_light)

    def apply_snapshot(self, snap: SystemOverviewSnapshot) -> None:
        self._donut.set_data(
            [(s.size_bytes, s.color_hex) for s in snap.breakdown if s.size_bytes > 0],
            center_primary=f"{snap.disk.percent_used:.0f}%",
            center_secondary=f"{format_bytes(snap.disk.used_bytes)} used",
        )
        _clear_box(self._legend)
        for s in snap.breakdown:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("purify-row")
            dot = Gtk.Box()
            dot.add_css_class("purify-legend-dot")
            dot.set_valign(Gtk.Align.CENTER)
            prov = Gtk.CssProvider()
            prov.load_from_string(f"box {{ background-color: {s.color_hex}; }}")
            dot.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            row.append(dot)
            lbl = Gtk.Label(label=s.label, xalign=0)
            lbl.set_hexpand(True)
            row.append(lbl)
            sz = Gtk.Label(label=format_bytes(s.size_bytes), xalign=1)
            sz.add_css_class("purify-tabular")
            row.append(sz)
            self._legend.append(row)

    def _on_dup_min_changed(self, dd: Gtk.DropDown, _pspec) -> None:
        sizes = (10_000, 100_000, 1_000_000, 10_000_000)
        idx = dd.get_selected()
        self._min_dup_bytes = sizes[idx] if 0 <= idx < len(sizes) else 100_000

    def ensure_initial_scan(self) -> None:
        if not self._has_auto_scanned:
            self._has_auto_scanned = True
            default_dir = Path.home() / "Downloads"
            self.scan_folder(default_dir if default_dir.is_dir() else Path.home())

    def _go_up(self) -> None:
        parent = self._current_root.parent
        if parent != self._current_root:
            self.scan_folder(parent)

    def _cancel_scans(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        if self._dup_cancel is not None:
            self._dup_cancel.set()

    def scan_folder(self, path: Path) -> None:
        if not path.is_dir():
            return
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._current_root = path
        self._path_lbl.set_label(str(path))
        self._cancel_event = threading.Event()
        self._scan_dir_btn.set_sensitive(False)
        self._cancel_btn.set_visible(True)
        self._spinner.set_visible(True)
        self._spinner.start()
        self._status_lbl.set_label(f"Analyzing {path}…")
        ev = self._cancel_event
        threading.Thread(
            target=self._folder_worker,
            args=(path, ev),
            daemon=True,
        ).start()

    def _folder_worker(self, path: Path, ev: threading.Event) -> None:
        res = scan_directory(path, cancel_event=ev)
        GLib.idle_add(self._on_folder_done, res)

    def _on_folder_done(self, res: DirectoryScanResult) -> bool:
        self._scan_dir_btn.set_sensitive(True)
        self._cancel_btn.set_visible(False)
        self._spinner.stop()
        self._spinner.set_visible(False)
        status = (
            f"Cancelled scan of {res.root}"
            if res.cancelled
            else f"{len(res.children)} items · {format_bytes(res.total_bytes)} measured in {res.root}"
            + (" (partial)" if res.partial else "")
        )
        self._status_lbl.set_label(status)
        _clear_box(self._folders_box)
        _clear_box(self._largest_box)

        if not res.children:
            self._folders_box.append(
                make_empty_state(
                    "folder-symbolic",
                    "Scan cancelled" if res.cancelled else "Empty or unreadable folder",
                    str(res.root),
                )
            )
        else:
            for child in res.children[:100]:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                row.add_css_class("purify-row")
                icon = Gtk.Image.new_from_icon_name("folder-symbolic" if child.is_dir else "text-x-generic-symbolic")
                row.append(icon)

                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                col.set_hexpand(True)
                name_lbl = Gtk.Label(label=child.name + (" (partial)" if child.partial else ""), xalign=0)
                name_lbl.set_ellipsize(3)
                col.append(name_lbl)
                bar = Gtk.LevelBar()
                bar.set_min_value(0)
                bar.set_max_value(100)
                bar.set_value(min(100.0, child.percent_of_parent))
                col.append(bar)
                row.append(col)

                sz = Gtk.Label(label=f"{format_bytes(child.size_bytes)}  ({child.percent_of_parent:.1f}%)", xalign=1)
                sz.add_css_class("purify-tabular")
                row.append(sz)

                if child.is_dir:
                    drill = Gtk.Button(label="Open")
                    drill.add_css_class("purify-btn-secondary")
                    drill.connect("clicked", lambda _b, p=child.path: self.scan_folder(p))
                    row.append(drill)
                    gesture = Gtk.GestureClick.new()
                    gesture.connect("released", lambda _g, _n, _x, _y, p=child.path: self.scan_folder(p))
                    row.add_controller(gesture)
                else:
                    show = Gtk.Button(label="Show")
                    show.add_css_class("purify-btn-secondary")
                    show.connect("clicked", lambda _b, p=child.path: open_in_file_manager(p))
                    row.append(show)
                    gesture = Gtk.GestureClick.new()
                    gesture.connect("released", lambda _g, _n, _x, _y, p=child.path: open_in_file_manager(p))
                    row.add_controller(gesture)
                self._folders_box.append(row)

        if not res.largest_files:
            self._largest_box.append(
                make_empty_state("text-x-generic-symbolic", "No files found", str(res.root))
            )
        else:
            for lf in res.largest_files:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                row.add_css_class("purify-row")
                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                col.set_hexpand(True)
                col.append(Gtk.Label(label=lf.name, xalign=0))
                p_lbl = Gtk.Label(label=str(lf.path), xalign=0)
                p_lbl.add_css_class("purify-mono")
                p_lbl.add_css_class("purify-muted")
                p_lbl.set_ellipsize(3)
                col.append(p_lbl)
                row.append(col)

                sz = Gtk.Label(label=format_bytes(lf.size_bytes), xalign=1)
                sz.add_css_class("purify-tabular")
                row.append(sz)

                show = Gtk.Button(label="Open")
                show.add_css_class("purify-btn-secondary")
                show.connect("clicked", lambda _b, p=lf.path: open_in_file_manager(p))
                row.append(show)

                trash_btn = Gtk.Button(label="Trash")
                trash_btn.add_css_class("purify-btn-danger")
                trash_btn.connect("clicked", lambda _b, p=lf.path, s=lf.size_bytes: self._trash_file(p, s, refresh_dups=False))
                row.append(trash_btn)
                self._largest_box.append(row)
        return False

    def start_duplicate_scan(self) -> None:
        if self._dup_cancel is not None:
            self._dup_cancel.set()
        self._dup_cancel = threading.Event()
        self._dup_btn.set_sensitive(False)
        self._cancel_btn.set_visible(True)
        self._spinner.set_visible(True)
        self._spinner.start()
        self._status_lbl.set_label(
            f"Searching for duplicate files (≥ {format_bytes(self._min_dup_bytes)}) in {self._current_root}…"
        )
        self._stack.set_visible_child_name("duplicates")
        _clear_box(self._dups_box)
        self._dups_box.append(
            make_empty_state(
                "edit-find-symbolic",
                "Scanning for duplicates…",
                f"Comparing file sizes and SHA-256 hashes inside {self._current_root}",
            )
        )
        threading.Thread(
            target=self._dup_worker,
            args=(self._current_root, self._min_dup_bytes, self._dup_cancel),
            daemon=True,
        ).start()

    def _dup_worker(self, path: Path, min_bytes: int, ev: threading.Event) -> None:
        res = find_duplicate_files(path, min_size_bytes=min_bytes, cancel_event=ev)
        GLib.idle_add(self._on_dup_done, res)

    def _on_dup_done(self, res: DuplicateScanResult) -> bool:
        self._dup_btn.set_sensitive(True)
        self._cancel_btn.set_visible(False)
        self._spinner.stop()
        self._spinner.set_visible(False)
        self._status_lbl.set_label(
            f"Duplicate scan done: {len(res.groups)} groups · {format_bytes(res.total_wasted_bytes)} potentially wasted ({res.files_scanned:,} files checked)"
        )
        _clear_box(self._dups_box)

        if not res.groups:
            self._dups_box.append(
                make_empty_state(
                    "emblem-ok-symbolic",
                    "Scan cancelled" if res.cancelled else "No duplicate files found",
                    f"Scanned {res.files_scanned:,} files inside {res.root}.",
                )
            )
            return False

        summary = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        summary.add_css_class("purify-row")
        summary.append(make_chip(f"{len(res.groups)} groups", "warn"))
        summary.append(make_chip(f"{format_bytes(res.total_wasted_bytes)} potentially wasted", "info"))
        self._dups_box.append(summary)

        for grp in res.groups[:40]:
            for idx, p in enumerate(grp.paths):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                row.add_css_class("purify-row")
                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                col.set_hexpand(True)
                tag = "Original" if idx == 0 else f"Duplicate ({format_bytes(grp.size_bytes)})"
                hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                hdr.append(Gtk.Label(label=p.name, xalign=0))
                hdr.append(make_chip(tag, "ok" if idx == 0 else "warn"))
                col.append(hdr)
                p_lbl = Gtk.Label(label=str(p), xalign=0)
                p_lbl.add_css_class("purify-mono")
                p_lbl.add_css_class("purify-muted")
                p_lbl.set_ellipsize(3)
                col.append(p_lbl)
                row.append(col)

                open_btn = Gtk.Button(label="Open")
                open_btn.add_css_class("purify-btn-secondary")
                open_btn.connect("clicked", lambda _b, path=p: open_in_file_manager(path))
                row.append(open_btn)

                trash_btn = Gtk.Button(label="Trash")
                trash_btn.add_css_class("purify-btn-danger")
                trash_btn.connect("clicked", lambda _b, path=p, s=grp.size_bytes: self._trash_file(path, s, refresh_dups=True))
                row.append(trash_btn)
                self._dups_box.append(row)
        return False

    def _trash_file(self, path: Path, size_bytes: int, *, refresh_dups: bool) -> None:
        dlg = Adw.AlertDialog.new(
            f"Move {path.name} to Trash?",
            f"Path: {path}\nSize: {format_bytes(size_bytes)}\n\nReversible via your desktop Trash.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("trash", "Move to Trash")
        dlg.set_response_appearance("trash", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "trash":
                return
            ok, msg = move_to_trash(path)
            self._history.record(
                operation_type="trash-file",
                target=str(path),
                result="success" if ok else "failed",
                estimated_bytes=size_bytes,
                actual_bytes=size_bytes if ok else 0,
                error_summary="" if ok else msg,
            )
            if ok:
                if refresh_dups:
                    self.start_duplicate_scan()
                else:
                    self.scan_folder(self._current_root)
            else:
                err = Adw.AlertDialog.new("Could not move to Trash", msg)
                err.add_response("ok", "OK")
                err.present(self.get_root())

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())


# ---------------------------------------------------------------------------
# 4. UPDATE CENTER PAGE
# ---------------------------------------------------------------------------
class UpdatesPage(Gtk.ScrolledWindow):
    """Unified APT, Snap, and Flatpak Update Center with honest offline status."""

    def __init__(
        self,
        *,
        settings: PurifySettings,
        history: HistoryStore,
        on_refresh_needed: Callable[[], None],
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class("purify-scroll-clean")
        self._settings = settings
        self._history = history
        self._on_refresh_needed = on_refresh_needed
        self._inventory: InventorySnapshot | None = None

        container = _page_container()
        self.set_child(container)

        self._chip = make_chip("Offline mode", "neutral")
        self._check_btn = Gtk.Button(label="Check updates")
        self._check_btn.add_css_class("purify-btn-primary")
        self._check_btn.connect("clicked", lambda _b: self.start_check())
        trailing = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        trailing.append(self._chip)
        trailing.append(self._check_btn)

        container.append(
            make_page_header(
                "Updates",
                "Installed vs. available versions across APT (local cache), Snap, and Flatpak.",
                trailing=trailing,
            )
        )

        self._list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._list_box.add_css_class("purify-list-box")
        self._list_box.append(
            make_empty_state(
                "software-update-available-symbolic",
                "No update check run yet",
                "Click “Check updates” to inspect local APT metadata (and Snap/Flatpak when offline mode is disabled).",
            )
        )
        container.append(self._list_box)

    def set_settings(self, settings: PurifySettings) -> None:
        self._settings = settings

    def set_inventory(self, inv: InventorySnapshot) -> None:
        self._inventory = inv
        self.start_check()

    def start_check(self) -> None:
        self._check_btn.set_sensitive(False)
        self._chip.set_label("Checking…")
        pkgs = self._inventory.packages if self._inventory else []
        offline = self._settings.offline_mode
        threading.Thread(
            target=self._check_worker,
            args=(list(pkgs), offline),
            daemon=True,
        ).start()

    def _check_worker(self, pkgs, offline: bool) -> None:
        res = scan_updates(packages=pkgs, offline_mode=offline)
        GLib.idle_add(self._on_check_done, res)

    def _on_check_done(self, res: UpdateScanResult) -> bool:
        self._check_btn.set_sensitive(True)
        label = f"{len(res.items)} updates" + (" (Offline)" if res.offline else "")
        self._chip.set_label(label)
        _clear_box(self._list_box)

        if not res.items:
            sub = (
                "No cached APT updates found. Turn off Offline mode in Settings to also check Snap and Flatpak."
                if res.offline
                else "All checked APT, Snap, and Flatpak packages appear up to date."
            )
            self._list_box.append(
                make_empty_state("emblem-ok-symbolic", "Everything looks current", sub)
            )
            return False

        for item in res.items[:150]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.add_css_class("purify-row")

            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.set_hexpand(True)
            t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            t_row.append(Gtk.Label(label=item.name, xalign=0))
            t_row.append(make_chip(item.source, {"APT": "info", "Snap": "warn", "Flatpak": "ok"}.get(item.source, "neutral")))
            col.append(t_row)

            ver = Gtk.Label(
                label=f"{item.installed_version}  →  {item.available_version}" + (f" · {item.summary}" if item.summary else ""),
                xalign=0,
            )
            ver.add_css_class("purify-brand-tagline")
            ver.set_ellipsize(3)
            col.append(ver)
            row.append(col)

            upd_btn = Gtk.Button(label="Update")
            upd_btn.add_css_class("purify-btn-secondary")
            upd_btn.connect("clicked", lambda _b, u=item: self._confirm_update(u))
            row.append(upd_btn)

            gesture = Gtk.GestureClick.new()
            gesture.connect("released", lambda _g, _n, _x, _y, u=item: self._confirm_update(u))
            row.add_controller(gesture)
            self._list_box.append(row)
        return False

    def _confirm_update(self, item: UpdateItem) -> None:
        auth_note = "Administrator authentication (pkexec) will be requested." if item.requires_auth else "No password required."
        dlg = Adw.AlertDialog.new(
            f"Update {item.name}?",
            f"Source: {item.source}\nVersion: {item.installed_version} → {item.available_version}\n\n{auth_note}",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("update", "Update")
        dlg.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "update":
                return
            threading.Thread(target=self._apply_worker, args=(item,), daemon=True).start()

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())

    def _apply_worker(self, item: UpdateItem) -> None:
        ok, cancelled, msg = apply_update(item)
        self._history.record(
            operation_type="update",
            target=f"{item.name} ({item.source})",
            result="success" if ok else ("cancelled" if cancelled else "failed"),
            error_summary="" if ok else msg,
        )
        GLib.idle_add(self._on_apply_done, ok, cancelled, msg)

    def _on_apply_done(self, ok: bool, cancelled: bool, msg: str) -> bool:
        title = "Update complete" if ok else ("Cancelled" if cancelled else "Update failed")
        dlg = Adw.AlertDialog.new(title, msg)
        dlg.add_response("ok", "OK")
        dlg.present(self.get_root())
        if ok:
            self._on_refresh_needed()
        return False
