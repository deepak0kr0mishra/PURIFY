"""All secondary native pages for PURIFY (Applications, Packages, Cleaner, Storage, etc.)."""

from __future__ import annotations

import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, GObject, Gtk

from purify.cleaners.executor import (
    CleanupExecutionReport,
    clear_user_cache_dir,
    execute_cleanup,
)
from purify.cleaners.scanner import CleanerScanResult, CleanupCandidate
from purify.core.app_actions import (
    AppCacheInfo,
    RemovalPlan,
    execute_app_removal,
    find_app_caches,
    open_in_file_manager,
    preview_app_removal,
    resolve_apt_package_for_desktop,
)
from purify.core.dependencies import (
    PackageRelationships,
    build_package_to_app_names,
    get_package_relationships,
)
from purify.core.formatting import format_bytes, format_duration, format_timestamp
from purify.core.history import HistoryEntry, HistoryStore
from purify.core.installer import get_install_paths, is_installed, uninstall_self
from purify.core.inventory import InstalledApp, InventorySnapshot, PackageInfo
from purify.core.leftovers import purge_apt_residual
from purify.core.settings import PurifySettings
from purify.core.system_metrics import SystemOverviewSnapshot
from purify.core.updates import UpdateItem, apply_update
from purify.widgets.donut_chart import StorageDonutChart
from purify.widgets.empty_state import make_chip, make_empty_state, make_page_header


def _wrap_scroll(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    sw = Gtk.ScrolledWindow()
    sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    sw.add_css_class("purify-scroll-clean")
    sw.set_child(child)
    return sw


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


class ApplicationsPage(Gtk.Box):
    """Searchable inventory of installed apps with clickable details, cache clear, and uninstall."""

    def __init__(
        self,
        *,
        history: HistoryStore | None = None,
        on_refresh_needed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._history = history
        self._on_refresh_needed = on_refresh_needed
        self._apps: list[InstalledApp] = []
        self._query = ""
        self._source_filter = "All"
        self._selected_app: InstalledApp | None = None
        self._selected_caches: list[AppCacheInfo] = []
        self._selected_rels: PackageRelationships | None = None

        # Left pane: header, search, clickable list
        left_scroll = Gtk.ScrolledWindow()
        left_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        left_scroll.set_hexpand(True)
        left_scroll.add_css_class("purify-scroll-clean")

        container = _page_container()
        left_scroll.set_child(container)
        self.append(left_scroll)

        self._count_chip = make_chip("0 apps", "neutral")
        container.append(
            make_page_header(
                "Applications",
                "Click any application to inspect details, clear its cache, or uninstall it safely.",
                trailing=self._count_chip,
            )
        )

        # Toolbar: search + source filter
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        search = Gtk.SearchEntry()
        search.set_placeholder_text("Search applications by name or description…")
        search.add_css_class("purify-search")
        search.set_hexpand(True)
        search.connect("search-changed", self._on_search)
        bar.append(search)

        sources = Gtk.StringList.new(["All", "APT", "Snap", "Flatpak", "AppImage", "Manual"])
        dd = Gtk.DropDown(model=sources)
        dd.connect("notify::selected", self._on_filter)
        bar.append(dd)
        container.append(bar)

        self._listbox = Gtk.ListBox()
        self._listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._listbox.add_css_class("purify-list-box")
        self._listbox.connect("row-selected", self._on_row_selected)
        container.append(self._listbox)

        self._empty_box = make_empty_state(
            "view-app-grid-symbolic",
            "No scan data yet",
            "Run a system scan from Overview to discover installed applications.",
        )
        container.append(self._empty_box)

        # Right pane: App details panel
        self._details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self._details.set_size_request(330, -1)
        self._details.add_css_class("purify-sidebar")
        self._details.set_margin_top(0)
        self._details.set_margin_bottom(0)
        self._show_empty_details()
        self.append(self._details)

    def _show_empty_details(self) -> None:
        _clear_box(self._details)
        self._details.append(
            make_empty_state(
                "dialog-information-symbolic",
                "Select an app",
                "Click any application on the left to inspect its source, cache usage, and actions.",
            )
        )

    def set_filter(self, filter_name: str) -> None:
        options = ["All", "Protected", "Essential", "Upgradable", "Dependency candidates", "Residual config"]
        if filter_name in options:
            self._filter_dd.set_selected(options.index(filter_name))
            self._filter = filter_name
            self._render()

    def set_inventory(self, inv: InventorySnapshot) -> None:
        self._apps = list(inv.apps)
        self._render()

    def _on_search(self, entry: Gtk.SearchEntry) -> None:
        self._query = entry.get_text().strip().lower()
        self._render()

    def _on_filter(self, dd: Gtk.DropDown, _pspec) -> None:
        item = dd.get_selected_item()
        self._source_filter = item.get_string() if item else "All"
        self._render()

    def _clear_listbox(self) -> None:
        row = self._listbox.get_first_child()
        while row is not None:
            nxt = row.get_next_sibling()
            self._listbox.remove(row)
            row = nxt

    def _render(self) -> None:
        self._clear_listbox()
        filtered = [
            a
            for a in self._apps
            if (self._source_filter == "All" or a.source == self._source_filter)
            and (
                not self._query
                or self._query in a.name.lower()
                or self._query in a.description.lower()
                or self._query in a.app_id.lower()
            )
        ]
        self._count_chip.set_label(f"{len(filtered)} apps")

        if not filtered:
            self._listbox.set_visible(False)
            self._empty_box.set_visible(True)
            self._show_empty_details()
            return

        self._empty_box.set_visible(False)
        self._listbox.set_visible(True)

        for app in filtered[:250]:
            lb_row = Gtk.ListBoxRow()
            lb_row._purify_app = app  # type: ignore[attr-defined]
            lb_row.add_css_class("purify-row")

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            icon = Gtk.Image.new_from_icon_name(app.icon_name)
            icon.set_pixel_size(28)
            row.append(icon)

            text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text_col.set_hexpand(True)
            name = Gtk.Label(label=app.name, xalign=0)
            sub_text = app.description or app.install_path
            sub = Gtk.Label(label=sub_text, xalign=0)
            sub.add_css_class("purify-brand-tagline")
            sub.set_ellipsize(3)
            text_col.append(name)
            text_col.append(sub)
            row.append(text_col)

            variant = {"APT": "info", "Snap": "warn", "Flatpak": "ok"}.get(app.source, "neutral")
            row.append(make_chip(app.source, variant))

            chevron = Gtk.Image.new_from_icon_name("go-next-symbolic")
            chevron.set_pixel_size(14)
            chevron.add_css_class("purify-muted")
            row.append(chevron)

            lb_row.set_child(row)
            self._listbox.append(lb_row)

    def _on_row_selected(self, _lb: Gtk.ListBox, lb_row: Gtk.ListBoxRow | None) -> None:
        if lb_row is None:
            return
        app = getattr(lb_row, "_purify_app", None)
        if app is None:
            return
        self._selected_app = app
        self._selected_caches = []
        self._selected_rels = None
        self._render_details(app, caches=None, rels=None)
        threading.Thread(target=self._load_app_meta_worker, args=(app,), daemon=True).start()

    def _load_app_caches_worker(self, app: InstalledApp) -> None:
        caches = find_app_caches(app)
        GLib.idle_add(self._on_app_caches_loaded, app, caches)

    def _load_app_meta_worker(self, app: InstalledApp) -> None:
        caches = find_app_caches(app)
        rels: PackageRelationships | None = None
        if app.source == "APT":
            pkg = app.package_name or resolve_apt_package_for_desktop(app.install_path)
            if pkg:
                rels = get_package_relationships(pkg, max_items=24)
        GLib.idle_add(self._on_app_meta_loaded, app, caches, rels)

    def _on_app_meta_loaded(
        self,
        app: InstalledApp,
        caches: list[AppCacheInfo],
        rels: PackageRelationships | None,
    ) -> bool:
        if self._selected_app is not None and self._selected_app.app_id == app.app_id:
            self._selected_caches = caches
            self._selected_rels = rels
            self._render_details(app, caches=caches, rels=rels)
        return False

    def _on_app_caches_loaded(self, app: InstalledApp, caches: list[AppCacheInfo]) -> bool:
        if self._selected_app is not None and self._selected_app.app_id == app.app_id:
            self._selected_caches = caches
            self._render_details(app, caches=caches, rels=self._selected_rels)
        return False

    def _render_details(
        self,
        app: InstalledApp,
        *,
        caches: list[AppCacheInfo] | None,
        rels: PackageRelationships | None = None,
    ) -> None:
        _clear_box(self._details)

        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        wrap.set_margin_top(24)
        wrap.set_margin_bottom(24)
        wrap.set_margin_start(20)
        wrap.set_margin_end(20)

        # Header
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        icon = Gtk.Image.new_from_icon_name(app.icon_name)
        icon.set_pixel_size(48)
        top.append(icon)

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title_col.set_hexpand(True)
        name_lbl = Gtk.Label(label=app.name, xalign=0)
        name_lbl.add_css_class("purify-stat-value")
        name_lbl.set_wrap(True)
        variant = {"APT": "info", "Snap": "warn", "Flatpak": "ok"}.get(app.source, "neutral")
        chip_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        chip_row.append(make_chip(app.source, variant))
        if app.is_system:
            chip_row.append(make_chip("System", "neutral"))
        title_col.append(name_lbl)
        title_col.append(chip_row)
        top.append(title_col)
        wrap.append(top)

        if app.description:
            desc = Gtk.Label(label=app.description, xalign=0)
            desc.add_css_class("purify-page-subtitle")
            desc.set_wrap(True)
            wrap.append(desc)

        # Technical info card
        info_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        info_card.add_css_class("purify-card")
        for label, val in (
            ("APP ID", app.app_id),
            ("SOURCE", app.source),
            ("LOCATION", app.install_path or "Unknown"),
        ):
            lbl = Gtk.Label(label=label, xalign=0)
            lbl.add_css_class("purify-nav-section-label")
            lbl.set_margin_start(0)
            lbl.set_margin_top(2)
            v = Gtk.Label(label=val, xalign=0)
            v.add_css_class("purify-mono")
            v.set_wrap(True)
            v.set_selectable(True)
            info_card.append(lbl)
            info_card.append(v)
        wrap.append(info_card)

        # Cache card
        cache_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        cache_card.add_css_class("purify-card")
        c_title = Gtk.Label(label="DETECTED CACHE", xalign=0)
        c_title.add_css_class("purify-nav-section-label")
        c_title.set_margin_start(0)
        c_title.set_margin_top(0)
        cache_card.append(c_title)

        total_cache = sum(c.size_bytes for c in caches) if caches else 0
        if caches is None:
            cache_lbl = Gtk.Label(label="Scanning user cache folders…", xalign=0)
            cache_lbl.add_css_class("purify-brand-tagline")
            cache_card.append(cache_lbl)
        elif not caches:
            cache_lbl = Gtk.Label(label="No matching user cache folder found.", xalign=0)
            cache_lbl.add_css_class("purify-brand-tagline")
            cache_card.append(cache_lbl)
        else:
            sz_lbl = Gtk.Label(label=format_bytes(total_cache), xalign=0)
            sz_lbl.add_css_class("purify-stat-value")
            sz_lbl.add_css_class("purify-accent")
            cache_card.append(sz_lbl)
            for c in caches:
                p_lbl = Gtk.Label(label=f"{c.path} ({format_bytes(c.size_bytes)})", xalign=0)
                p_lbl.add_css_class("purify-mono")
                p_lbl.add_css_class("purify-muted")
                p_lbl.set_wrap(True)
                cache_card.append(p_lbl)

        clear_btn = Gtk.Button(
            label=f"Clear cache ({format_bytes(total_cache)})" if total_cache > 0 else "Clear cache"
        )
        clear_btn.add_css_class("purify-btn-secondary")
        clear_btn.set_sensitive(bool(caches))
        clear_btn.connect("clicked", lambda _b: self._confirm_clear_cache(app, list(caches or [])))
        cache_card.append(clear_btn)
        wrap.append(cache_card)

        # Dependencies card (APT apps)
        if app.source == "APT":
            dep_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            dep_card.add_css_class("purify-card")
            d_title = Gtk.Label(label="USES PACKAGES (DEPENDENCIES)", xalign=0)
            d_title.add_css_class("purify-nav-section-label")
            d_title.set_margin_start(0)
            d_title.set_margin_top(0)
            dep_card.append(d_title)

            if rels is None:
                loading_lbl = Gtk.Label(label="Checking package dependencies…", xalign=0)
                loading_lbl.add_css_class("purify-brand-tagline")
                dep_card.append(loading_lbl)
            else:
                owner_lbl = Gtk.Label(label=f"Package: {rels.package_name}", xalign=0)
                owner_lbl.add_css_class("purify-mono")
                owner_lbl.set_selectable(True)
                dep_card.append(owner_lbl)
                if rels.depends_on_packages:
                    deps_text = ", ".join(rels.depends_on_packages[:20])
                    if len(rels.depends_on_packages) > 20:
                        deps_text += f" (+{len(rels.depends_on_packages) - 20} more)"
                    dl = Gtk.Label(label=deps_text, xalign=0)
                    dl.add_css_class("purify-brand-tagline")
                    dl.set_wrap(True)
                    dl.set_selectable(True)
                    dep_card.append(dl)
                else:
                    empty_dl = Gtk.Label(label="No direct installed dependencies reported.", xalign=0)
                    empty_dl.add_css_class("purify-brand-tagline")
                    dep_card.append(empty_dl)
            wrap.append(dep_card)

        # Actions
        open_btn = Gtk.Button(label="Open location")
        open_btn.add_css_class("purify-btn-secondary")
        open_btn.set_sensitive(bool(app.install_path))
        open_btn.connect("clicked", lambda _b: open_in_file_manager(app.install_path))
        wrap.append(open_btn)

        uninstall_btn = Gtk.Button(label="Uninstall app…")
        uninstall_btn.add_css_class("purify-btn-danger")
        uninstall_btn.connect("clicked", lambda _b: self._start_uninstall_preview(app))
        wrap.append(uninstall_btn)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_child(wrap)
        self._details.append(scroll)

    def _confirm_clear_cache(self, app: InstalledApp, caches: list[AppCacheInfo]) -> None:
        total = sum(c.size_bytes for c in caches)
        paths_text = "\n".join(f"• {c.path} ({format_bytes(c.size_bytes)})" for c in caches)
        dlg = Adw.AlertDialog.new(
            f"Clear cache for {app.name}?",
            f"Estimated reclaimable: {format_bytes(total)}\n\n"
            f"The following cache directories will be emptied (app settings and logins stay untouched):\n{paths_text}",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("clear", "Clear cache")
        dlg.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "clear":
                return
            threading.Thread(
                target=self._clear_cache_worker, args=(app, caches), daemon=True
            ).start()

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())

    def _clear_cache_worker(self, app: InstalledApp, caches: list[AppCacheInfo]) -> None:
        total_reclaimed = 0
        errors: list[str] = []
        for c in caches:
            _b, rec, err = clear_user_cache_dir(c.path)
            total_reclaimed += rec
            if err:
                errors.append(err)
        if self._history is not None:
            self._history.record(
                operation_type="clean-app-cache",
                target=app.name,
                result="failed" if errors else "success",
                estimated_bytes=sum(c.size_bytes for c in caches),
                actual_bytes=total_reclaimed,
                error_summary="; ".join(errors[:2]),
            )
        GLib.idle_add(self._on_clear_cache_done, app, total_reclaimed, errors)

    def _on_clear_cache_done(self, app: InstalledApp, reclaimed: int, errors: list[str]) -> bool:
        msg = f"Reclaimed {format_bytes(reclaimed)} from {app.name} cache."
        if errors:
            msg += f"\n\nSome items could not be removed:\n" + "\n".join(errors[:3])
        res_dlg = Adw.AlertDialog.new("Cache cleared" if not errors else "Completed with warnings", msg)
        res_dlg.add_response("ok", "OK")
        res_dlg.present(self.get_root())
        self._load_app_caches_worker(app)
        if self._on_refresh_needed is not None:
            self._on_refresh_needed()
        return False

    def _start_uninstall_preview(self, app: InstalledApp) -> None:
        threading.Thread(target=self._preview_worker, args=(app,), daemon=True).start()

    def _preview_worker(self, app: InstalledApp) -> None:
        plan = preview_app_removal(app)
        GLib.idle_add(self._show_uninstall_dialog, plan)

    def _show_uninstall_dialog(self, plan: RemovalPlan) -> bool:
        if plan.blocked:
            dlg = Adw.AlertDialog.new(
                f"Cannot uninstall {plan.app.name}",
                plan.block_reason or "This application is protected or unsupported.",
            )
            dlg.add_response("ok", "Close")
            dlg.present(self.get_root())
            return False

        affected = ", ".join(plan.affected_packages[:12])
        if len(plan.affected_packages) > 12:
            affected += f" (+{len(plan.affected_packages) - 12} more)"
        auth_note = "Administrator authentication (pkexec) will be requested." if plan.requires_auth else "No administrator password required."
        dlg = Adw.AlertDialog.new(
            f"Uninstall {plan.app.name}?",
            f"Source: {plan.app.source}\n"
            f"Package: {plan.package_id}\n"
            f"Command: {plan.command_preview}\n"
            f"Affected packages: {affected}\n\n"
            f"{auth_note}",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("uninstall", "Uninstall")
        dlg.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "uninstall":
                return
            threading.Thread(target=self._uninstall_worker, args=(plan,), daemon=True).start()

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())
        return False

    def _uninstall_worker(self, plan: RemovalPlan) -> None:
        result = execute_app_removal(plan)
        if self._history is not None:
            self._history.record(
                operation_type="uninstall-app",
                target=f"{plan.app.name} ({plan.package_id})",
                result="success" if result.success else ("cancelled" if result.cancelled else "failed"),
                error_summary="" if result.success else result.message,
            )
        GLib.idle_add(self._on_uninstall_done, plan, result)

    def _on_uninstall_done(self, plan: RemovalPlan, result) -> bool:
        title = "Application uninstalled" if result.success else ("Cancelled" if result.cancelled else "Uninstall failed")
        dlg = Adw.AlertDialog.new(title, result.message)
        dlg.add_response("ok", "OK")
        dlg.present(self.get_root())
        if result.success:
            self._selected_app = None
            self._selected_caches = []
            self._show_empty_details()
            if self._on_refresh_needed is not None:
                self._on_refresh_needed()
        return False


class _PackageRowItem(GObject.Object):
    """Lightweight GObject wrapper so Gio.ListStore can virtualize 2,600+ packages."""

    def __init__(self, pkg: PackageInfo) -> None:
        super().__init__()
        self.pkg = pkg


class PackagesPage(Gtk.Box):
    """Virtualized technical APT package inventory with clickable details and actions."""

    def __init__(
        self,
        *,
        history: HistoryStore | None = None,
        on_refresh_needed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._history = history
        self._on_refresh_needed = on_refresh_needed
        self._packages: list[PackageInfo] = []
        self._apps: list[InstalledApp] = []
        self._pkg_to_apps: dict[str, list[str]] = {}
        self._query = ""
        self._filter = "All"
        self._selected_pkg: PackageInfo | None = None
        self._selected_rels: PackageRelationships | None = None

        # Left pane: header, search/filter, virtualized ListView
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        left.set_margin_top(28)
        left.set_margin_bottom(16)
        left.set_margin_start(32)
        left.set_margin_end(24)
        left.set_hexpand(True)
        self.append(left)

        self._count_chip = make_chip("0 packages", "neutral")
        left.append(
            make_page_header(
                "Packages",
                "All installed APT packages and residual configs. Click any package for details and actions.",
                trailing=self._count_chip,
            )
        )

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        search = Gtk.SearchEntry()
        search.set_placeholder_text("Filter packages by name or summary…")
        search.add_css_class("purify-search")
        search.set_hexpand(True)
        search.connect("search-changed", self._on_search)
        bar.append(search)

        dd = Gtk.DropDown(
            model=Gtk.StringList.new(
                ["All", "Protected", "Essential", "Upgradable", "Dependency candidates", "Residual config"]
            )
        )
        dd.connect("notify::selected", self._on_filter)
        self._filter_dd = dd
        bar.append(dd)
        left.append(bar)

        self._store = Gio.ListStore.new(_PackageRowItem)
        self._selection = Gtk.SingleSelection.new(self._store)
        self._selection.set_autoselect(False)
        self._selection.set_can_unselect(True)
        self._selection.connect("selection-changed", self._on_selection_changed)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_row_setup)
        factory.connect("bind", self._on_row_bind)

        self._list_view = Gtk.ListView.new(self._selection, factory)
        self._list_view.add_css_class("purify-list-box")

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.add_css_class("purify-scroll-clean")
        scroll.set_child(self._list_view)
        self._scroll = scroll
        left.append(scroll)

        self._empty_box = make_empty_state(
            "application-x-addon-symbolic",
            "No package inventory loaded",
            "Run a system scan from Overview to inspect all APT packages safely.",
        )
        left.append(self._empty_box)
        self._scroll.set_visible(False)

        # Right pane: Details & Actions panel
        self._details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self._details.set_size_request(330, -1)
        self._details.add_css_class("purify-sidebar")
        self._show_empty_details()
        self.append(self._details)

    def _show_empty_details(self) -> None:
        _clear_box(self._details)
        self._details.append(
            make_empty_state(
                "dialog-information-symbolic",
                "Select a package",
                "Click any package on the left to view version, size, protection status, and actions.",
            )
        )

    def _on_row_setup(self, _factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.add_css_class("purify-row")

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col.set_hexpand(True)
        name_lbl = Gtk.Label(xalign=0)
        name_lbl.add_css_class("purify-mono")
        name_lbl.set_ellipsize(3)
        sum_lbl = Gtk.Label(xalign=0)
        sum_lbl.add_css_class("purify-brand-tagline")
        sum_lbl.set_ellipsize(3)
        col.append(name_lbl)
        col.append(sum_lbl)
        row.append(col)

        ver_lbl = Gtk.Label(xalign=1)
        ver_lbl.add_css_class("purify-tabular")
        ver_lbl.add_css_class("purify-muted")
        ver_lbl.set_ellipsize(3)
        ver_lbl.set_max_width_chars(18)
        row.append(ver_lbl)

        chip = make_chip("", "neutral")
        row.append(chip)

        row._widgets = (name_lbl, sum_lbl, ver_lbl, chip)  # type: ignore[attr-defined]
        list_item.set_child(row)

    def _on_row_bind(self, _factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
        item = list_item.get_item()
        row = list_item.get_child()
        if item is None or row is None:
            return
        pkg: PackageInfo = item.pkg
        name_lbl, sum_lbl, ver_lbl, chip = row._widgets  # type: ignore[attr-defined]
        name_lbl.set_label(f"{pkg.name} ({pkg.architecture})")
        sum_lbl.set_label(pkg.summary or pkg.section or "—")
        ver_lbl.set_label(pkg.version)

        for v in ("ok", "info", "warn", "danger", "neutral"):
            chip.remove_css_class(f"purify-chip-{v}")
        if pkg.is_essential:
            chip.set_label("Essential")
            chip.add_css_class("purify-chip-danger")
        elif pkg.is_protected:
            chip.set_label("Protected")
            chip.add_css_class("purify-chip-warn")
        elif pkg.is_upgradable:
            chip.set_label("Upgradable")
            chip.add_css_class("purify-chip-info")
        elif pkg.status == "residual-config":
            chip.set_label("Residual")
            chip.add_css_class("purify-chip-warn")
        elif pkg.is_autoremove_candidate:
            chip.set_label("Review")
            chip.add_css_class("purify-chip-neutral")
        else:
            chip.set_label(format_bytes(pkg.installed_size_bytes))
            chip.add_css_class("purify-chip-neutral")

    def set_filter(self, filter_name: str) -> None:
        options = ["All", "Protected", "Essential", "Upgradable", "Dependency candidates", "Residual config"]
        if filter_name in options:
            self._filter_dd.set_selected(options.index(filter_name))
            self._filter = filter_name
            self._render()

    def set_inventory(self, inv: InventorySnapshot) -> None:
        self._packages = list(inv.packages)
        self._apps = list(inv.apps)
        self._render()
        threading.Thread(target=self._build_app_map_worker, args=(list(inv.apps),), daemon=True).start()

    def _build_app_map_worker(self, apps: list[InstalledApp]) -> None:
        mapping = build_package_to_app_names(apps)
        GLib.idle_add(self._set_app_map, mapping)

    def _set_app_map(self, mapping: dict[str, list[str]]) -> bool:
        self._pkg_to_apps = mapping
        return False

    def _on_search(self, entry: Gtk.SearchEntry) -> None:
        self._query = entry.get_text().strip().lower()
        self._render()

    def _on_filter(self, dd: Gtk.DropDown, _pspec) -> None:
        item = dd.get_selected_item()
        self._filter = item.get_string() if item else "All"
        self._render()

    def _matches(self, pkg: PackageInfo) -> bool:
        if self._query and self._query not in pkg.name.lower() and self._query not in pkg.summary.lower():
            return False
        if self._filter == "Protected":
            return pkg.is_protected
        if self._filter == "Essential":
            return pkg.is_essential
        if self._filter == "Upgradable":
            return pkg.is_upgradable
        if self._filter == "Dependency candidates":
            return pkg.is_autoremove_candidate
        if self._filter == "Residual config":
            return pkg.status == "residual-config"
        return True

    def _render(self) -> None:
        filtered = [p for p in self._packages if self._matches(p)]
        self._store.remove_all()
        if filtered:
            self._store.splice(0, 0, [_PackageRowItem(p) for p in filtered])
            self._scroll.set_visible(True)
            self._empty_box.set_visible(False)
        else:
            self._scroll.set_visible(False)
            self._empty_box.set_visible(True)
            self._show_empty_details()
        self._count_chip.set_label(f"{len(filtered):,} packages")

    def _on_selection_changed(self, _sel: Gtk.SingleSelection, _pos: int, _n: int) -> None:
        item = self._selection.get_selected_item()
        if item is None:
            return
        self._selected_pkg = item.pkg
        self._selected_rels = None
        self._render_details(item.pkg, rels=None)
        pkg_id = self._pkg_id(item.pkg)
        threading.Thread(
            target=self._load_pkg_rels_worker,
            args=(item.pkg, pkg_id, dict(self._pkg_to_apps)),
            daemon=True,
        ).start()

    def _load_pkg_rels_worker(
        self,
        pkg: PackageInfo,
        pkg_id: str,
        pkg_to_apps: dict[str, list[str]],
    ) -> None:
        rels = get_package_relationships(pkg_id, pkg_to_apps=pkg_to_apps, max_items=24)
        GLib.idle_add(self._on_pkg_rels_loaded, pkg, rels)

    def _on_pkg_rels_loaded(self, pkg: PackageInfo, rels: PackageRelationships) -> bool:
        if self._selected_pkg is not None and self._selected_pkg.name == pkg.name and self._selected_pkg.architecture == pkg.architecture:
            self._selected_rels = rels
            self._render_details(pkg, rels=rels)
        return False

    def _render_details(self, pkg: PackageInfo, *, rels: PackageRelationships | None = None) -> None:
        _clear_box(self._details)
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        wrap.set_margin_top(24)
        wrap.set_margin_bottom(24)
        wrap.set_margin_start(20)
        wrap.set_margin_end(20)

        name_lbl = Gtk.Label(label=pkg.name, xalign=0)
        name_lbl.add_css_class("purify-stat-value")
        name_lbl.set_wrap(True)
        name_lbl.set_selectable(True)
        wrap.append(name_lbl)

        chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        chips.append(make_chip(pkg.architecture, "neutral"))
        chips.append(make_chip(pkg.status, "warn" if pkg.status == "residual-config" else "ok"))
        if pkg.is_essential:
            chips.append(make_chip("Essential", "danger"))
        elif pkg.is_protected:
            chips.append(make_chip("Protected", "warn"))
        wrap.append(chips)

        if pkg.summary:
            s_lbl = Gtk.Label(label=pkg.summary, xalign=0)
            s_lbl.add_css_class("purify-page-subtitle")
            s_lbl.set_wrap(True)
            wrap.append(s_lbl)

        info_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        info_card.add_css_class("purify-card")
        fields = [
            ("INSTALLED VERSION", pkg.version),
            ("CANDIDATE VERSION", pkg.candidate_version or "—"),
            ("INSTALLED SIZE", format_bytes(pkg.installed_size_bytes)),
            ("SECTION", pkg.section or "—"),
            ("PRIORITY", pkg.priority or "—"),
            ("INSTALL TYPE", "Automatic dependency" if pkg.is_auto_installed else "Manually marked"),
        ]
        if pkg.protection_reason:
            fields.append(("PROTECTION REASON", pkg.protection_reason))
        for k, v in fields:
            kl = Gtk.Label(label=k, xalign=0)
            kl.add_css_class("purify-nav-section-label")
            kl.set_margin_start(0)
            kl.set_margin_top(2)
            vl = Gtk.Label(label=v, xalign=0)
            vl.add_css_class("purify-mono")
            vl.set_wrap(True)
            vl.set_selectable(True)
            info_card.append(kl)
            info_card.append(vl)
        wrap.append(info_card)

        # Relationships card: Who uses this package & what it depends on
        rel_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        rel_card.add_css_class("purify-card")

        used_title = Gtk.Label(label="USED BY (APPS & PACKAGES)", xalign=0)
        used_title.add_css_class("purify-nav-section-label")
        used_title.set_margin_start(0)
        used_title.set_margin_top(0)
        rel_card.append(used_title)

        if rels is None:
            rl = Gtk.Label(label="Checking reverse dependencies…", xalign=0)
            rl.add_css_class("purify-brand-tagline")
            rel_card.append(rl)
        else:
            if rels.used_by_apps:
                apps_lbl = Gtk.Label(label="Apps: " + ", ".join(rels.used_by_apps), xalign=0)
                apps_lbl.add_css_class("purify-accent")
                apps_lbl.set_wrap(True)
                apps_lbl.set_selectable(True)
                rel_card.append(apps_lbl)
            if rels.used_by_packages:
                pkgs_lbl = Gtk.Label(label="Packages: " + ", ".join(rels.used_by_packages[:20]), xalign=0)
                pkgs_lbl.add_css_class("purify-mono")
                pkgs_lbl.set_wrap(True)
                pkgs_lbl.set_selectable(True)
                rel_card.append(pkgs_lbl)
            if not rels.used_by_apps and not rels.used_by_packages:
                none_lbl = Gtk.Label(label="No installed package directly requires this.", xalign=0)
                none_lbl.add_css_class("purify-brand-tagline")
                rel_card.append(none_lbl)

            dep_title = Gtk.Label(label="DEPENDS ON", xalign=0)
            dep_title.add_css_class("purify-nav-section-label")
            dep_title.set_margin_start(0)
            dep_title.set_margin_top(6)
            rel_card.append(dep_title)
            if rels.depends_on_packages:
                dl = Gtk.Label(label=", ".join(rels.depends_on_packages[:20]), xalign=0)
                dl.add_css_class("purify-mono")
                dl.add_css_class("purify-muted")
                dl.set_wrap(True)
                dl.set_selectable(True)
                rel_card.append(dl)
            else:
                dl_none = Gtk.Label(label="None reported.", xalign=0)
                dl_none.add_css_class("purify-brand-tagline")
                rel_card.append(dl_none)
        wrap.append(rel_card)

        # Actions
        if pkg.is_upgradable and pkg.status == "installed":
            upd_btn = Gtk.Button(label=f"Update to {pkg.candidate_version}")
            upd_btn.add_css_class("purify-btn-primary")
            upd_btn.connect("clicked", lambda _b, p=pkg: self._confirm_update(p))
            wrap.append(upd_btn)

        if pkg.status == "residual-config":
            purge_btn = Gtk.Button(label="Purge residual config…")
            purge_btn.add_css_class("purify-btn-danger")
            purge_btn.connect("clicked", lambda _b, p=pkg: self._confirm_purge(p))
            wrap.append(purge_btn)
        elif pkg.is_protected or pkg.is_essential:
            note = Gtk.Label(
                label=f"Protected: {pkg.protection_reason or 'Core system package.'} Removal is blocked.",
                xalign=0,
            )
            note.add_css_class("purify-brand-tagline")
            note.set_wrap(True)
            wrap.append(note)
        else:
            rm_btn = Gtk.Button(label="Remove package…")
            rm_btn.add_css_class("purify-btn-danger")
            rm_btn.connect("clicked", lambda _b, p=pkg: self._start_remove_preview(p))
            wrap.append(rm_btn)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_child(wrap)
        self._details.append(scroll)

    def _pkg_id(self, pkg: PackageInfo) -> str:
        return f"{pkg.name}:{pkg.architecture}" if pkg.architecture and pkg.architecture != "all" else pkg.name

    def _confirm_update(self, pkg: PackageInfo) -> None:
        item = UpdateItem(
            item_id=pkg.name,
            name=pkg.name,
            source="APT",
            installed_version=pkg.version,
            available_version=pkg.candidate_version or "Newer",
            requires_auth=True,
            summary=pkg.summary,
        )
        dlg = Adw.AlertDialog.new(
            f"Update {pkg.name}?",
            f"Version: {pkg.version} → {pkg.candidate_version}\n\nAdministrator authentication (pkexec) will be requested.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("update", "Update")
        dlg.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "update":
                return
            threading.Thread(target=self._update_worker, args=(item,), daemon=True).start()

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())

    def _update_worker(self, item: UpdateItem) -> None:
        ok, cancelled, msg = apply_update(item)
        if self._history is not None:
            self._history.record(
                operation_type="update-package",
                target=item.name,
                result="success" if ok else ("cancelled" if cancelled else "failed"),
                error_summary="" if ok else msg,
            )
        GLib.idle_add(self._on_action_done, "Update complete" if ok else ("Cancelled" if cancelled else "Update failed"), msg, ok)

    def _confirm_purge(self, pkg: PackageInfo) -> None:
        dlg = Adw.AlertDialog.new(
            f"Purge residual config for {pkg.name}?",
            f"Command: pkexec dpkg --purge {pkg.name}\n\nOnly leftover config files for this removed package will be deleted.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("purge", "Purge")
        dlg.set_response_appearance("purge", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "purge":
                return
            threading.Thread(target=self._purge_worker, args=(pkg.name,), daemon=True).start()

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())

    def _purge_worker(self, pkg_name: str) -> None:
        ok, cancelled, msg = purge_apt_residual(pkg_name)
        if self._history is not None:
            self._history.record(
                operation_type="purge-residual",
                target=pkg_name,
                result="success" if ok else ("cancelled" if cancelled else "failed"),
                error_summary="" if ok else msg,
            )
        GLib.idle_add(self._on_action_done, "Purged" if ok else ("Cancelled" if cancelled else "Purge failed"), msg, ok)

    def _start_remove_preview(self, pkg: PackageInfo) -> None:
        app = InstalledApp(
            app_id=pkg.name,
            name=pkg.name,
            source="APT",
            package_name=self._pkg_id(pkg),
            description=pkg.summary,
        )
        threading.Thread(target=self._remove_preview_worker, args=(app,), daemon=True).start()

    def _remove_preview_worker(self, app: InstalledApp) -> None:
        plan = preview_app_removal(app)
        GLib.idle_add(self._show_remove_dialog, plan)

    def _show_remove_dialog(self, plan: RemovalPlan) -> bool:
        if plan.blocked:
            dlg = Adw.AlertDialog.new(f"Cannot remove {plan.app.name}", plan.block_reason)
            dlg.add_response("ok", "Close")
            dlg.present(self.get_root())
            return False
        affected = ", ".join(plan.affected_packages[:12])
        if len(plan.affected_packages) > 12:
            affected += f" (+{len(plan.affected_packages) - 12} more)"
        dlg = Adw.AlertDialog.new(
            f"Remove {plan.package_id}?",
            f"Command: {plan.command_preview}\nAffected packages: {affected}\n\n"
            "Administrator authentication (pkexec) will be requested.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("remove", "Remove")
        dlg.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "remove":
                return
            threading.Thread(target=self._remove_worker, args=(plan,), daemon=True).start()

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())
        return False

    def _remove_worker(self, plan: RemovalPlan) -> None:
        res = execute_app_removal(plan)
        if self._history is not None:
            self._history.record(
                operation_type="remove-package",
                target=plan.package_id,
                result="success" if res.success else ("cancelled" if res.cancelled else "failed"),
                error_summary="" if res.success else res.message,
            )
        GLib.idle_add(self._on_action_done, "Removed" if res.success else ("Cancelled" if res.cancelled else "Remove failed"), res.message, res.success)

    def _on_action_done(self, title: str, msg: str, ok: bool) -> bool:
        dlg = Adw.AlertDialog.new(title, msg)
        dlg.add_response("ok", "OK")
        dlg.present(self.get_root())
        if ok:
            self._selected_pkg = None
            self._show_empty_details()
            if self._on_refresh_needed is not None:
                self._on_refresh_needed()
        return False


class CleanerPage(Gtk.Box):
    """Interactive cleaner page with selection bar, preview dialog, and safe async execution."""

    def __init__(
        self,
        *,
        on_scan: Callable[[], None],
        history: HistoryStore | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._on_scan = on_scan
        self._history = history
        self._candidates: list[CleanupCandidate] = []
        self._checks: dict[str, Gtk.CheckButton] = {}
        self._cleaning = False

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.add_css_class("purify-scroll-clean")

        container = _page_container()
        scroll.set_child(container)
        self.append(scroll)

        self._total_chip = make_chip("Not scanned", "neutral")
        scan_btn = Gtk.Button(label="Rescan")
        scan_btn.add_css_class("purify-btn-secondary")
        scan_btn.connect("clicked", lambda _b: self._on_scan())
        hdr_trailing = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        hdr_trailing.append(self._total_chip)
        hdr_trailing.append(scan_btn)

        container.append(
            make_page_header(
                "Cleaner",
                "Select caches to clean. Every action shows a preview and requires confirmation before deleting anything.",
                trailing=hdr_trailing,
            )
        )

        # Quick selection toolbar
        sel_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sel_safe = Gtk.Button(label="Select low-risk")
        sel_safe.add_css_class("purify-btn-secondary")
        sel_safe.connect("clicked", lambda _b: self._select_low_risk())
        sel_none = Gtk.Button(label="Clear selection")
        sel_none.add_css_class("purify-btn-secondary")
        sel_none.connect("clicked", lambda _b: self._clear_selection())
        sel_bar.append(sel_safe)
        sel_bar.append(sel_none)
        container.append(sel_bar)

        self._list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._list_box.add_css_class("purify-list-box")
        self._list_box.append(
            make_empty_state(
                "edit-clear-all-symbolic",
                "No cleanup scan run yet",
                "Click “Rescan” to inspect APT archives, thumbnails, developer caches, and browser caches.",
                action_label="Scan caches",
                on_action=self._on_scan,
            )
        )
        container.append(self._list_box)

        # Sticky bottom action bar
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.add_css_class("purify-footer-bar")

        self._selection_lbl = Gtk.Label(label="0 items selected · 0 B estimated", xalign=0)
        self._selection_lbl.add_css_class("purify-tabular")
        self._selection_lbl.set_hexpand(True)
        footer.append(self._selection_lbl)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        footer.append(self._spinner)

        self._preview_btn = Gtk.Button(label="Preview")
        self._preview_btn.add_css_class("purify-btn-secondary")
        self._preview_btn.set_sensitive(False)
        self._preview_btn.connect("clicked", lambda _b: self._show_preview(execute_action=False))
        footer.append(self._preview_btn)

        self._clean_btn = Gtk.Button(label="Clean selected")
        self._clean_btn.add_css_class("purify-btn-danger")
        self._clean_btn.set_sensitive(False)
        self._clean_btn.connect("clicked", lambda _b: self._show_preview(execute_action=True))
        footer.append(self._clean_btn)

        self.append(footer)

    def _selected_candidates(self) -> list[CleanupCandidate]:
        return [
            c
            for c in self._candidates
            if c.rule_id in self._checks and self._checks[c.rule_id].get_active()
        ]

    def _update_footer(self) -> None:
        sel = self._selected_candidates()
        est = sum(c.size_bytes for c in sel)
        self._selection_lbl.set_label(
            f"{len(sel)} item{'s' if len(sel) != 1 else ''} selected · {format_bytes(est)} estimated"
        )
        can_act = bool(sel) and not self._cleaning
        self._preview_btn.set_sensitive(can_act)
        self._clean_btn.set_sensitive(can_act)

    def _select_low_risk(self) -> None:
        for c in self._candidates:
            chk = self._checks.get(c.rule_id)
            if chk is not None:
                chk.set_active(c.risk == "Low")
        self._update_footer()

    def _clear_selection(self) -> None:
        for chk in self._checks.values():
            chk.set_active(False)
        self._update_footer()

    def set_results(self, res: CleanerScanResult) -> None:
        _clear_box(self._list_box)
        self._candidates = list(res.candidates)
        self._checks = {}
        self._total_chip.set_label(f"{format_bytes(res.total_reclaimable_bytes)} detected")

        if not res.candidates:
            self._list_box.append(
                make_empty_state(
                    "emblem-ok-symbolic",
                    "No cleanup candidates found.",
                    "Approved cache directories are currently empty or absent.",
                )
            )
            self._update_footer()
            return

        for cand in res.candidates:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.add_css_class("purify-row")

            check = Gtk.CheckButton()
            check.set_active(cand.selected_by_default)
            check.set_valign(Gtk.Align.CENTER)
            check.connect("toggled", lambda _c: self._update_footer())
            self._checks[cand.rule_id] = check
            row.append(check)

            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            col.set_hexpand(True)
            title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            name = Gtk.Label(label=cand.name, xalign=0)
            title_row.append(name)
            risk_variant = {"Low": "ok", "Moderate": "warn", "Review": "danger"}.get(cand.risk, "neutral")
            title_row.append(make_chip(f"Risk: {cand.risk}", risk_variant))
            if cand.requires_auth:
                title_row.append(make_chip("Auth required", "info"))
            col.append(title_row)

            desc = Gtk.Label(label=f"{cand.description} {cand.consequence}", xalign=0)
            desc.add_css_class("purify-brand-tagline")
            desc.set_wrap(True)
            col.append(desc)

            path_lbl = Gtk.Label(label=f"{cand.path} · {cand.file_count:,} files", xalign=0)
            path_lbl.add_css_class("purify-mono")
            path_lbl.add_css_class("purify-muted")
            col.append(path_lbl)
            row.append(col)

            size_lbl = Gtk.Label(label=format_bytes(cand.size_bytes), xalign=1)
            size_lbl.add_css_class("purify-stat-value")
            size_lbl.set_valign(Gtk.Align.CENTER)
            row.append(size_lbl)

            # Clicking anywhere on the row toggles its checkbox.
            gesture = Gtk.GestureClick.new()
            gesture.connect("released", lambda _g, _n, _x, _y, c=check: c.set_active(not c.get_active()))
            row.add_controller(gesture)

            self._list_box.append(row)

        self._update_footer()

    def _show_preview(self, *, execute_action: bool) -> None:
        selected = self._selected_candidates()
        if not selected:
            return
        total = sum(c.size_bytes for c in selected)
        needs_auth = any(c.requires_auth for c in selected)
        lines = []
        for c in selected:
            auth_tag = " [auth required]" if c.requires_auth else ""
            lines.append(f"• {c.name} ({format_bytes(c.size_bytes)}, Risk: {c.risk}){auth_tag}\n  {c.path}")
        auth_note = (
            "\n\nAdministrator authentication (pkexec) will be requested for system caches."
            if needs_auth
            else "\n\nRuns as your normal user account (no password required)."
        )
        dlg = Adw.AlertDialog.new(
            f"{'Confirm cleanup' if execute_action else 'Cleanup preview'} — {format_bytes(total)}",
            "\n".join(lines) + auth_note + "\n\nInstalled applications will remain installed.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("clean", f"Clean {len(selected)} item{'s' if len(selected) != 1 else ''}")
        dlg.set_response_appearance("clean", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp == "clean":
                self._start_cleanup(selected)

        dlg.connect("response", _on_resp)
        dlg.present(self.get_root())

    def _start_cleanup(self, selected: list[CleanupCandidate]) -> None:
        self._cleaning = True
        self._spinner.set_visible(True)
        self._spinner.start()
        self._update_footer()
        self._selection_lbl.set_label(f"Cleaning {len(selected)} item{'s' if len(selected) != 1 else ''}…")
        threading.Thread(target=self._cleanup_worker, args=(selected,), daemon=True).start()

    def _cleanup_worker(self, selected: list[CleanupCandidate]) -> None:
        report = execute_cleanup(selected)
        if self._history is not None:
            res_label = (
                "success"
                if report.failed == 0 and report.cancelled == 0
                else ("cancelled" if report.cancelled > 0 and report.succeeded == 0 else "failed")
            )
            errs = [i.error for i in report.items if i.error]
            self._history.record(
                operation_type="cleanup",
                target=f"{len(report.items)} selected cache(s)",
                result=res_label,
                estimated_bytes=report.total_estimated_bytes,
                actual_bytes=report.total_actual_bytes,
                duration_seconds=report.duration_seconds,
                error_summary="; ".join(errs[:2]),
            )
        GLib.idle_add(self._on_cleanup_done, report)

    def _on_cleanup_done(self, report: CleanupExecutionReport) -> bool:
        self._cleaning = False
        self._spinner.stop()
        self._spinner.set_visible(False)

        lines = [
            f"Actual space reclaimed: {format_bytes(report.total_actual_bytes)}",
            f"Estimated: {format_bytes(report.total_estimated_bytes)}",
            f"Duration: {format_duration(report.duration_seconds)}",
            f"Succeeded: {report.succeeded} · Failed: {report.failed} · Skipped: {report.skipped} · Cancelled: {report.cancelled}",
        ]
        for item in report.items:
            if item.error:
                lines.append(f"\n• {item.name}: {item.status} — {item.error}")
            else:
                lines.append(f"\n• {item.name}: {format_bytes(item.actual_bytes)} reclaimed")

        dlg = Adw.AlertDialog.new("Cleanup complete", "\n".join(lines))
        dlg.add_response("ok", "Done")
        dlg.present(self.get_root())
        self._on_scan()
        return False


class StoragePage(Gtk.ScrolledWindow):
    """Storage breakdown with Cairo donut chart and folder summary."""

    def __init__(self) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class("purify-scroll-clean")

        container = _page_container()
        self.set_child(container)
        container.append(
            make_page_header(
                "Storage",
                "Visual breakdown of your root filesystem using non-overlapping read-only measurements.",
            )
        )

        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=28)
        card.add_css_class("purify-card")

        self._donut = StorageDonutChart(size=220)
        card.append(self._donut)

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
        card.append(self._legend)
        container.append(card)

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


class SimplePlaceholderPage(Gtk.ScrolledWindow):
    """Honest, clean empty-state page for milestones still in progress."""

    def __init__(self, title: str, subtitle: str, icon_name: str, empty_title: str, empty_body: str) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class("purify-scroll-clean")

        container = _page_container()
        self.set_child(container)
        container.append(make_page_header(title, subtitle))

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("purify-card")
        card.append(make_empty_state(icon_name, empty_title, empty_body))
        container.append(card)


class HistoryPage(Gtk.ScrolledWindow):
    """Local SQLite operation history timeline."""

    def __init__(self) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class("purify-scroll-clean")

        container = _page_container()
        self.set_child(container)
        container.append(
            make_page_header(
                "History",
                "Privacy-respecting local log of scans and cleanup operations stored in SQLite.",
            )
        )
        self._list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._list_box.add_css_class("purify-list-box")
        container.append(self._list_box)

    def set_entries(self, entries: list[HistoryEntry]) -> None:
        _clear_box(self._list_box)
        if not entries:
            self._list_box.append(
                make_empty_state(
                    "document-open-recent-symbolic",
                    "No operations recorded yet",
                    "Completed scans and cleanup actions will appear here.",
                )
            )
            return
        for e in entries:
            row_btn = Gtk.Button()
            row_btn.add_css_class("purify-row-btn")
            row_btn.set_hexpand(True)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.set_hexpand(True)
            title = Gtk.Label(label=f"{e.operation_type.capitalize()} · {e.target}", xalign=0)
            sub = Gtk.Label(label=format_timestamp(e.timestamp) + (f" · {e.error_summary}" if e.error_summary else ""), xalign=0)
            sub.add_css_class("purify-brand-tagline")
            sub.set_ellipsize(3)
            col.append(title)
            col.append(sub)
            row.append(col)

            variant = {"success": "ok", "scan": "info", "failed": "danger", "cancelled": "warn"}.get(e.result, "neutral")
            row.append(make_chip(e.result.capitalize(), variant))
            row_btn.set_child(row)
            row_btn.connect("clicked", lambda _b, entry=e: self._show_entry_details(entry))
            self._list_box.append(row_btn)

    def _show_entry_details(self, e: HistoryEntry) -> None:
        actual = format_bytes(e.actual_bytes) if e.actual_bytes is not None else "—"
        body = (
            f"Operation ID: {e.operation_id}\n"
            f"Type: {e.operation_type}\n"
            f"Target: {e.target}\n"
            f"Result: {e.result}\n"
            f"Timestamp: {format_timestamp(e.timestamp)}\n"
            f"Estimated: {format_bytes(e.estimated_bytes)}\n"
            f"Actual reclaimed: {actual}\n"
            f"Duration: {format_duration(e.duration_seconds)}"
        )
        if e.error_summary:
            body += f"\n\nDetails:\n{e.error_summary}"
        dlg = Adw.AlertDialog.new("Operation Details", body)
        dlg.add_response("ok", "Close")
        dlg.present(self.get_root())


class SettingsPage(Gtk.ScrolledWindow):
    """Settings page wired to live JSON preferences."""

    def __init__(
        self,
        settings: PurifySettings,
        *,
        on_change: Callable[[PurifySettings], None],
        on_uninstall_complete: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class("purify-scroll-clean")

        self._settings = settings
        self._on_change = on_change
        self._on_uninstall_complete = on_uninstall_complete

        container = _page_container()
        self.set_child(container)
        container.append(
            make_page_header(
                "Settings",
                "Appearance, offline behavior, scanning scope, and local safety preferences.",
            )
        )

        # Appearance group
        app_group = Adw.PreferencesGroup(title="Appearance")
        theme_row = Adw.ComboRow(title="Theme", subtitle="Switch between dark, light, or system theme")
        theme_row.set_model(Gtk.StringList.new(["Dark", "Light", "System"]))
        theme_map = {"dark": 0, "light": 1, "system": 2}
        theme_row.set_selected(theme_map.get(settings.theme, 0))
        theme_row.connect("notify::selected", self._on_theme_changed)
        app_group.add(theme_row)

        motion_row = Adw.SwitchRow(title="Reduced motion", subtitle="Disable smooth storage-bar animations")
        motion_row.set_active(settings.reduced_motion)
        motion_row.connect("notify::active", self._on_bool("reduced_motion"))
        app_group.add(motion_row)
        container.append(app_group)

        # Scanning & Offline group
        scan_group = Adw.PreferencesGroup(title="Scanning and Privacy")
        offline_row = Adw.SwitchRow(title="Offline mode", subtitle="Never make network requests during scans or checks")
        offline_row.set_active(settings.offline_mode)
        offline_row.connect("notify::active", self._on_bool("offline_mode"))
        scan_group.add(offline_row)

        dev_row = Adw.SwitchRow(title="Include developer caches", subtitle="Scan npm, pip, Cargo, Gradle, Maven, and Playwright caches")
        dev_row.set_active(settings.include_developer_caches)
        dev_row.connect("notify::active", self._on_bool("include_developer_caches"))
        scan_group.add(dev_row)

        confirm_row = Adw.SwitchRow(title="Confirm all destructive actions", subtitle="Require preview and explicit confirmation before cleaning")
        confirm_row.set_active(settings.confirm_destructive)
        confirm_row.connect("notify::active", self._on_bool("confirm_destructive"))
        scan_group.add(confirm_row)

        trash_row = Adw.SwitchRow(title="Default to Trash", subtitle="Move user-level leftovers to Trash instead of deleting permanently")
        trash_row.set_active(settings.default_to_trash)
        trash_row.connect("notify::active", self._on_bool("default_to_trash"))
        scan_group.add(trash_row)
        container.append(scan_group)

        # Uninstall group
        app_manage_group = Adw.PreferencesGroup(title="Application")
        paths = get_install_paths()
        installed = is_installed(paths=paths)
        subtitle = (
            f"Installed standalone in {paths.app_dir}"
            if installed
            else "Running from source folder (no standalone install detected)"
        )
        self._uninstall_row = Adw.ActionRow(title="Uninstall PURIFY", subtitle=subtitle)
        self._uninstall_btn = Gtk.Button(label="Uninstall…")
        self._uninstall_btn.add_css_class("purify-btn-danger")
        self._uninstall_btn.set_valign(Gtk.Align.CENTER)
        self._uninstall_btn.set_sensitive(installed)
        self._uninstall_btn.connect("clicked", self._confirm_uninstall)
        self._uninstall_row.add_suffix(self._uninstall_btn)
        app_manage_group.add(self._uninstall_row)
        container.append(app_manage_group)

    def _confirm_uninstall(self, _btn: Gtk.Button) -> None:
        paths = get_install_paths()
        dialog = Adw.AlertDialog.new(
            "Uninstall PURIFY?",
            "This removes the standalone PURIFY application, launcher, icon, and app-menu entry from your user profile:\n\n"
            f"• {paths.app_dir}\n"
            f"• {paths.launcher}\n"
            f"• {paths.desktop_entry}\n"
            f"• {paths.icon_file}",
        )
        check = Gtk.CheckButton(label="Also remove local settings and operation history")
        check.set_margin_top(6)
        dialog.set_extra_child(check)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("uninstall", "Uninstall")
        dialog.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def _on_response(dlg: Adw.AlertDialog, response: str) -> None:
            if response != "uninstall":
                return
            remove_data = check.get_active()
            removed, errors = uninstall_self(remove_user_data=remove_data, paths=paths)
            if errors:
                err_dlg = Adw.AlertDialog.new(
                    "Uninstall completed with errors",
                    "\n".join(errors),
                )
                err_dlg.add_response("ok", "Close")
                err_dlg.present(self.get_root())
                return
            self._uninstall_btn.set_sensitive(False)
            self._uninstall_row.set_subtitle(f"Uninstalled ({len(removed)} items removed). Closing…")
            if self._on_uninstall_complete is not None:
                self._on_uninstall_complete()

        dialog.connect("response", _on_response)
        dialog.present(self.get_root())

    def _on_theme_changed(self, row: Adw.ComboRow, _pspec) -> None:
        idx = row.get_selected()
        self._settings.theme = ("dark", "light", "system")[idx]
        self._on_change(self._settings)

    def _on_bool(self, field_name: str):
        def _handler(row: Adw.SwitchRow, _pspec) -> None:
            setattr(self._settings, field_name, row.get_active())
            self._on_change(self._settings)
        return _handler
