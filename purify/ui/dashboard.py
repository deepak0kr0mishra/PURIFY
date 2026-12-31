"""Overview dashboard displaying real storage metrics and scan summary."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from purify.core.formatting import format_bytes, format_relative_time
from purify.core.history import HistoryEntry
from purify.core.system_metrics import DiskStats, SystemOverviewSnapshot, quick_host_summary
from purify.widgets.empty_state import make_chip, make_page_header, make_stat_card
from purify.widgets.storage_bar import SegmentedStorageBar


class DashboardPage(Gtk.ScrolledWindow):
    """Primary landing page with real storage hero card and secondary KPIs."""

    def __init__(
        self,
        *,
        on_scan: Callable[[], None],
        on_review_cleanup: Callable[[], None],
        on_navigate: Callable[[str], None],
        on_open_packages_filter: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class("purify-scroll-clean")

        self._on_scan = on_scan
        self._on_review_cleanup = on_review_cleanup
        self._on_navigate = on_navigate
        self._on_open_packages_filter = on_open_packages_filter
        self._has_valid_scan = False

        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        container.set_margin_top(28)
        container.set_margin_bottom(32)
        container.set_margin_start(32)
        container.set_margin_end(32)
        self.set_child(container)

        # Header
        host = quick_host_summary()
        self._status_chip = make_chip("Ready to scan", "neutral")
        container.append(
            make_page_header(
                "Overview",
                f"{host['os']} · Kernel {host['kernel']} · {host['arch']}",
                trailing=self._status_chip,
            )
        )

        # Hero Card
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        hero.add_css_class("purify-hero-card")

        hero_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        hero_title_col.set_hexpand(True)

        eyebrow = Gtk.Label(label="STORAGE OVERVIEW", xalign=0)
        eyebrow.add_css_class("purify-section-title")
        hero_title_col.append(eyebrow)

        self._used_lbl = Gtk.Label(label="Measuring storage…", xalign=0)
        self._used_lbl.add_css_class("purify-hero-metric")
        hero_title_col.append(self._used_lbl)

        self._sub_metrics = Gtk.Label(label="Reading root filesystem capacity", xalign=0)
        self._sub_metrics.add_css_class("purify-hero-sub")
        hero_title_col.append(self._sub_metrics)
        hero_top.append(hero_title_col)

        reclaim_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        reclaim_col.set_valign(Gtk.Align.END)
        reclaim_eyebrow = Gtk.Label(label="RECLAIMABLE EST.", xalign=1)
        reclaim_eyebrow.add_css_class("purify-section-title")
        self._reclaim_lbl = Gtk.Label(label="—", xalign=1)
        self._reclaim_lbl.add_css_class("purify-hero-metric")
        self._reclaim_lbl.add_css_class("purify-accent")
        self._last_scan_lbl = Gtk.Label(label="Never scanned", xalign=1)
        self._last_scan_lbl.add_css_class("purify-brand-tagline")
        reclaim_col.append(reclaim_eyebrow)
        reclaim_col.append(self._reclaim_lbl)
        reclaim_col.append(self._last_scan_lbl)
        hero_top.append(reclaim_col)
        hero.append(hero_top)

        self._storage_bar = SegmentedStorageBar(height=20)
        hero.append(self._storage_bar)

        # Progress line + Action buttons
        hero_bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self._status_line = Gtk.Label(
            label="Run a read-only scan to inspect caches, installed software, and potential leftovers.",
            xalign=0,
        )
        self._status_line.add_css_class("purify-page-subtitle")
        self._status_line.set_hexpand(True)
        self._status_line.set_wrap(True)
        hero_bottom.append(self._status_line)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        hero_bottom.append(self._spinner)

        self._scan_btn = Gtk.Button(label="Scan system")
        self._scan_btn.add_css_class("purify-btn-primary")
        self._scan_btn.connect("clicked", lambda _b: self._on_scan())
        hero_bottom.append(self._scan_btn)

        self._review_btn = Gtk.Button(label="Review cleanup")
        self._review_btn.add_css_class("purify-btn-secondary")
        self._review_btn.set_sensitive(False)
        self._review_btn.connect("clicked", lambda _b: self._on_review_cleanup())
        hero_bottom.append(self._review_btn)

        hero.append(hero_bottom)
        container.append(hero)

        # Secondary KPI Grid (2 rows × 4 columns using FlowBox for responsiveness)
        sec_title = Gtk.Label(label="SYSTEM INVENTORY", xalign=0)
        sec_title.add_css_class("purify-section-title")
        sec_title.set_margin_top(4)
        container.append(sec_title)

        grid = Gtk.FlowBox()
        grid.set_selection_mode(Gtk.SelectionMode.NONE)
        grid.set_homogeneous(True)
        grid.set_column_spacing(12)
        grid.set_row_spacing(12)
        grid.set_min_children_per_line(2)
        grid.set_max_children_per_line(4)

        self._cards: dict[str, tuple[Gtk.Label, Gtk.Label]] = {}
        card_defs = [
            ("apps", "Installed apps", "—", "view-app-grid-symbolic", "Desktop entries detected", "purify-accent"),
            ("packages", "APT packages", "—", "application-x-addon-symbolic", "Read-only cache check", "purify-accent-secondary"),
            ("updates", "Available updates", "—", "software-update-available-symbolic", "Local APT metadata", ""),
            ("autoremove", "Unused dependencies", "—", "edit-find-symbolic", "Review candidates", ""),
            ("residuals", "Residual configs", "—", "document-properties-symbolic", "Removed pkg configs", ""),
            ("duplicates", "Duplicate candidates", "—", "edit-copy-symbolic", "Across sources", ""),
            ("largest_cache", "Largest cache", "—", "drive-harddisk-symbolic", "Run scan to measure", ""),
            ("last_cleanup", "Last cleanup", "None yet", "document-open-recent-symbolic", "Local history", ""),
        ]
        card_actions: dict[str, Callable[[], None]] = {
            "apps": lambda: self._on_navigate("applications"),
            "packages": lambda: self._open_pkg_filter("All"),
            "updates": lambda: self._on_navigate("updates"),
            "autoremove": lambda: self._open_pkg_filter("Dependency candidates"),
            "residuals": lambda: self._open_pkg_filter("Residual config"),
            "duplicates": lambda: self._on_navigate("applications"),
            "largest_cache": lambda: self._on_navigate("cleaner"),
            "last_cleanup": lambda: self._on_navigate("history"),
        }
        for key, label, val, icon, hint, accent in card_defs:
            card, v_lbl, h_lbl = make_stat_card(label, val, icon_name=icon, hint=hint, accent_class=accent)
            btn = Gtk.Button()
            btn.set_child(card)
            btn.add_css_class("flat")
            btn.add_css_class("purify-card-interactive")
            btn.set_tooltip_text(f"Open {label}")
            btn.connect("clicked", lambda _b, act=card_actions[key]: act())
            self._cards[key] = (v_lbl, h_lbl)
            grid.append(btn)
        container.append(grid)

        # Storage Breakdown Card
        bd_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        bd_card.add_css_class("purify-card")

        bd_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bd_title = Gtk.Label(label="STORAGE BREAKDOWN", xalign=0)
        bd_title.add_css_class("purify-section-title")
        bd_title.set_hexpand(True)
        bd_note = Gtk.Label(label="Read-only estimates · overlapping areas excluded", xalign=1)
        bd_note.add_css_class("purify-brand-tagline")
        bd_hdr.append(bd_title)
        bd_hdr.append(bd_note)
        bd_card.append(bd_hdr)

        self._breakdown_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        placeholder = Gtk.Label(
            label="Click “Scan system” to measure system software, home directory, developer caches, and temporary data.",
            xalign=0,
        )
        placeholder.add_css_class("purify-page-subtitle")
        placeholder.set_wrap(True)
        self._breakdown_box.append(placeholder)
        bd_card.append(self._breakdown_box)
        container.append(bd_card)

    def _open_pkg_filter(self, filter_name: str) -> None:
        if self._on_open_packages_filter is not None:
            self._on_open_packages_filter(filter_name)
        else:
            self._on_navigate("packages")

    def set_light_mode(self, is_light: bool) -> None:
        self._storage_bar.set_light_mode(is_light)

    def set_reduced_motion(self, enabled: bool) -> None:
        self._storage_bar.set_reduced_motion(enabled)

    def update_initial_disk(self, disk: DiskStats) -> None:
        self._used_lbl.set_label(
            f"{format_bytes(disk.used_bytes)} used of {format_bytes(disk.total_bytes)}"
        )
        self._sub_metrics.set_label(
            f"{format_bytes(disk.free_bytes)} available · {disk.percent_used:.1f}% used on {disk.mount_point}"
        )
        frac = disk.used_bytes / disk.total_bytes if disk.total_bytes > 0 else 0.0
        self._storage_bar.set_segments([(frac, "#7C9CFF")], animate=True)

    def set_scanning(self, scanning: bool, message: str = "Scanning system (read-only)…") -> None:
        self._scan_btn.set_sensitive(not scanning)
        self._spinner.set_visible(scanning)
        if scanning:
            self._spinner.start()
            self._status_line.set_label(message)
            self._set_chip("Scanning…", "info")
        else:
            self._spinner.stop()

    def _set_chip(self, label: str, variant: str) -> None:
        for v in ("ok", "info", "warn", "danger", "neutral"):
            self._status_chip.remove_css_class(f"purify-chip-{v}")
        self._status_chip.add_css_class(f"purify-chip-{variant}")
        self._status_chip.set_label(label)

    def apply_snapshot(
        self,
        snap: SystemOverviewSnapshot,
        *,
        last_cleanup: HistoryEntry | None = None,
    ) -> None:
        self._has_valid_scan = True
        self._review_btn.set_sensitive(snap.reclaimable_bytes > 0)

        self._used_lbl.set_label(
            f"{format_bytes(snap.disk.used_bytes)} used of {format_bytes(snap.disk.total_bytes)}"
        )
        self._sub_metrics.set_label(
            f"{format_bytes(snap.disk.free_bytes)} available · {snap.disk.percent_used:.1f}% used on {snap.disk.mount_point}"
        )
        self._reclaim_lbl.set_label(format_bytes(snap.reclaimable_bytes))
        self._last_scan_lbl.set_label(f"Scanned {format_relative_time(snap.timestamp)}")
        self._status_line.set_label(snap.status_message)

        if snap.partial_errors:
            self._set_chip("Partial scan", "warn")
        elif snap.reclaimable_bytes > 0:
            self._set_chip("Candidates found", "ok")
        else:
            self._set_chip("Scan complete", "ok")

        # Update animated segmented storage bar
        total = float(snap.disk.total_bytes) or 1.0
        segments = [(s.size_bytes / total, s.color_hex) for s in snap.breakdown if s.size_bytes > 0]
        self._storage_bar.set_segments(segments, animate=True)

        # Secondary cards
        self._cards["apps"][0].set_label(str(snap.app_count))
        self._cards["apps"][1].set_label("Discovered GUI entries")

        self._cards["packages"][0].set_label(str(snap.package_count))
        self._cards["packages"][1].set_label("Installed + residual pkgs")

        upd = "—" if snap.update_count is None else str(snap.update_count)
        self._cards["updates"][0].set_label(upd)
        self._cards["updates"][1].set_label("APT cached metadata" if snap.update_count is not None else "Unavailable")

        auto = "—" if snap.autoremove_count is None else str(snap.autoremove_count)
        self._cards["autoremove"][0].set_label(auto)
        self._cards["autoremove"][1].set_label("Candidates to review")

        res = "—" if snap.residual_config_count is None else str(snap.residual_config_count)
        self._cards["residuals"][0].set_label(res)
        self._cards["residuals"][1].set_label("Config files left behind")

        self._cards["duplicates"][0].set_label(str(snap.duplicate_candidate_count))
        self._cards["duplicates"][1].set_label("Possible duplicates")

        self._cards["largest_cache"][0].set_label(
            format_bytes(snap.largest_cache_bytes) if snap.largest_cache_bytes > 0 else "0 B"
        )
        self._cards["largest_cache"][1].set_label(snap.largest_cache_name)

        if last_cleanup is not None:
            reclaimed = (
                format_bytes(last_cleanup.actual_bytes)
                if last_cleanup.actual_bytes is not None
                else last_cleanup.result.capitalize()
            )
            self._cards["last_cleanup"][0].set_label(reclaimed)
            self._cards["last_cleanup"][1].set_label(format_relative_time(last_cleanup.timestamp))
        else:
            self._cards["last_cleanup"][0].set_label("None yet")
            self._cards["last_cleanup"][1].set_label("No cleanup executed")

        # Rebuild breakdown rows
        child = self._breakdown_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._breakdown_box.remove(child)
            child = nxt

        for s in snap.breakdown:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.add_css_class("purify-row")

            swatch = Gtk.Box()
            swatch.add_css_class("purify-legend-dot")
            swatch.set_valign(Gtk.Align.CENTER)
            provider = Gtk.CssProvider()
            provider.load_from_string(f"box {{ background-color: {s.color_hex}; }}")
            swatch.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            row.append(swatch)

            text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text_col.set_hexpand(True)
            name_lbl = Gtk.Label(label=s.label + (" (partial)" if s.partial else ""), xalign=0)
            note_lbl = Gtk.Label(label=s.note, xalign=0)
            note_lbl.add_css_class("purify-brand-tagline")
            text_col.append(name_lbl)
            text_col.append(note_lbl)
            row.append(text_col)

            pct = (s.size_bytes / snap.disk.total_bytes * 100.0) if snap.disk.total_bytes > 0 else 0.0
            size_lbl = Gtk.Label(label=format_bytes(s.size_bytes), xalign=1)
            size_lbl.add_css_class("purify-tabular")
            pct_lbl = Gtk.Label(label=f"{pct:.1f}%", xalign=1)
            pct_lbl.add_css_class("purify-muted")
            pct_lbl.add_css_class("purify-tabular")
            pct_lbl.set_width_chars(6)

            row.append(size_lbl)
            row.append(pct_lbl)
            self._breakdown_box.append(row)
