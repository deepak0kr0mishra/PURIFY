# PURIFY

> **Know what's on your system.**

PURIFY is a lightweight, offline-first, native **GTK4 + Libadwaita** Ubuntu system cleaner and application manager.

## One-Command Install (Any Ubuntu PC)

```bash
curl -fsSL https://raw.githubusercontent.com/deepak0kr0mishra/PURIFY/main/scripts/bootstrap.sh | bash
```

This installs any missing system dependencies (`python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `python3-apt`, `git`), copies PURIFY as a **standalone app** into `~/.local/share/purify/app`, adds the app-menu entry and icon, and cleans up the temp download folder.

## Features

- **Overview Dashboard**: Real storage usage, animated segmented bar, installed app & package counts, and reclaimable estimate.
- **Applications Manager**: Clickable app list with details panel, exact-name cache detection, **Open location**, **Clear cache**, and **Uninstall** (APT simulation + protection checks, Snap, Flatpak).
- **Packages Inventory**: Read-only APT inventory with protection classification (*Essential*, *Protected*, *Upgradable*, *Residual*).
- **Cleaner**: Safe, previewed cleanup for APT cache, thumbnails, Trash, developer caches (npm, pip, Cargo, Gradle, Maven, Playwright), browser caches, **old disabled Snap revisions**, **unused Flatpak runtimes**, **systemd journal logs (14d)**, and **unused APT dependencies**.
- **Leftover Hunter**: Residual APT configs (`rc`) and conservative orphaned user folders with confidence badges, **Ignore**, **Move to Trash**, and **Purge**.
- **Storage Explorer & Duplicate Finder**: Donut chart, cancelable folder drill-down, largest files, and fast 3-stage SHA-256 duplicate file finder.
- **Update Center**: Unified APT (local cache), Snap, and Flatpak updates with honest offline mode.
- **Built-in Uninstall**: Remove PURIFY directly from **Settings → Application → Uninstall…**.
- **Dark & Light Themes** + local SQLite **History** + zero telemetry.

## Uninstall

Either use **PURIFY → Settings → Application → Uninstall…**, or run:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/deepak0kr0mishra/PURIFY/main/scripts/uninstall.sh)"
```

(Pass `--purge-data` when running `scripts/uninstall.sh` locally to also remove settings and history.)

## Run Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

GPL-3.0-or-later.
