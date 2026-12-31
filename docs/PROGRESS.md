# PURIFY — Progress & Baseline Audit

## Milestone 0: Repository Audit & Baseline Report

**Date:** 2026-12-31

### Target Environment Verified
- **OS:** Ubuntu 26.04.1 LTS (Resolute Raccoon) — designing for compatibility with Ubuntu 24.04 LTS+
- **Python:** 3.14.4
- **GTK / Libadwaita:** GTK 4.22.4, Adw 1.9.1
- **Session:** Wayland (`WAYLAND_DISPLAY=wayland-0`, `DISPLAY=:0`)
- **Available system tools:** `git`, `apt`, `snap`, `flatpak`, `pkexec`
- **Available Python modules:** `apt` (`python3-apt`), `sqlite3`, `tomllib`, `json`, `gi`, `cairo`, `dbus`, `psutil`
- **Missing tools:** `pytest` (using stdlib `unittest` so zero extra dependencies are required)

### Reference Repository Audit
| Repository | Status | License | Notes |
|---|---|---|---|
| `MrNaji1/URPM` | **HTTP 404** (private or removed) | N/A | Cannot clone; user `MrNaji1` has 0 public repos. |
| `cyb3rl00m/uninstaller` | Accessible (active, 2026-12-15) | MIT | Clean single-file GTK4+Adw app for APT/Snap/Flatpak removal and Trash-based home leftovers. |
| `ell-shad/appector` | Accessible (active, 2026-12-31) | GPL-3.0 | Comprehensive Python GTK4+Adw app manager with scanners, cleanup rules, Polkit helper protocol, treemap, and full test suite. |
| `bleachbit/bleachbit` | Accessible (active, 2026-12-30) | GPL-3.0 | Reference for cleaner rule taxonomy and safe cache detection. |
| `qarmin/czkawka` | Accessible | MIT | Reference for duplicate file detection concepts. |

### Architectural Decision
Because `MrNaji1/URPM` is unavailable and the workspace `/mnt/gaming/Work/Current/Wipe-up` started empty, **PURIFY** is built directly in this workspace following the exact modular architecture from the specification (Python 3 + GTK4 + Libadwaita + SQLite + JSON settings + stdlib `unittest`).

Key design decisions:
- Zero webview/Electron/Node.js dependencies.
- Read-only scanning by default; never runs the GUI as root.
- Uses `subprocess.run` with argv lists only (never `shell=True`).
- Strict path validation and Trash-first user-level cleanup.
- Offline-first: never blocks startup on network requests.

### Completed Milestones
- [x] **Milestone 0:** Workspace, environment, and reference repository audit.
- [x] **Milestone 1:** Branding, visual foundation, sidebar navigation, theme tokens (dark/light), reusable widgets (`SegmentedStorageBar`, `StorageDonutChart`, chips, stat cards, empty states).
- [x] **Milestone 2:** Live Overview dashboard with real filesystem stats, storage breakdown, and async read-only system scan.
- [ ] **Milestone 3:** Applications & All Packages pages (base read-only inventory, search, filters implemented; next: full details panel, sorting, duplicate view).
- [x] **Milestone 4:** Read-only Cleaner scanner + safe executor (APT cache, thumbnails, dev/browser caches, Trash, **old Snap revisions**, **unused Flatpak runtimes**, **systemd journal vacuum 14d**, **APT autoremove**, preview & actual bytes reclaimed).
- [x] **Milestone 5:** Storage Explorer (donut chart, cancelable folder drill-down, largest files, Open/Trash, **3-stage SHA-256 Duplicate File Finder**).
- [x] **Milestone 6:** Leftover Hunter (residual APT `rc` configs + conservative orphaned user folders, confidence badges, Ignore/Exclude, Move to Trash, Purge residual).
- [x] **Milestone 7:** Safe user-level cleaning (Trash integration, preview, confirm, verify, report, SQLite History).
- [ ] **Milestone 8:** Narrow Polkit helper daemon for privileged operations (currently using validated `pkexec` argv lists).
- [x] **Milestone 9:** Updates center (unified APT, Snap, Flatpak with installed vs candidate versions, honest offline badge, per-item Update with confirmation).
- [ ] **Milestone 10:** Final polish, profiling, packaging, regression tests.

### Verification Snapshot (2026-12-31)
- Unit tests (`python3 -m unittest discover -s tests -v`): **11/11 passed**.
- Real read-only scan on local system: `61.0 GB / 291.9 GB (20.9%)`, `70` desktop apps, `7` cleanup candidates (`2.0 GB` total, largest: `User Trash 898.3 MB`).
- GUI smoke test (`PurifyApplication`): all 10 views initialize and navigate cleanly on Wayland; fixed Pango markup warning in `SettingsPage` (`Scanning and Privacy`).
- Known limitation: `purify/ui/pages.py` Applications/Packages rows currently cap display at 250/200 items until virtualized `Gtk.ListView` models are wired in Milestone 3.
- Next milestone: Full Milestone 3 (details panel, sorting, duplicate candidates, virtualized package list) + Milestone 4 preview dialog.
