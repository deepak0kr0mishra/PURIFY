"""Local JSON settings store for PURIFY."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def _config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "purify"


def settings_path() -> Path:
    return _config_dir() / "settings.json"


@dataclass
class PurifySettings:
    """User preferences persisted locally as JSON."""

    theme: str = "dark"  # "system" | "dark" | "light"
    reduced_motion: bool = False
    offline_mode: bool = True
    include_developer_caches: bool = True
    include_external_drives: bool = False
    confirm_destructive: bool = True
    show_technical_details: bool = True
    default_to_trash: bool = True
    upstream_checks_enabled: bool = False
    network_timeout_seconds: int = 8
    excluded_paths: list[str] = field(default_factory=list)
    protected_packages: list[str] = field(default_factory=list)
    protected_directories: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PurifySettings:
        valid_fields = cls.__dataclass_fields__
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        if filtered.get("theme") not in ("system", "dark", "light"):
            filtered["theme"] = "dark"
        return cls(**filtered)


def load_settings(path: Path | None = None) -> PurifySettings:
    target = path or settings_path()
    try:
        if target.is_file():
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return PurifySettings.from_dict(raw)
    except (OSError, ValueError):
        pass
    return PurifySettings()


def save_settings(settings: PurifySettings, path: Path | None = None) -> None:
    target = path or settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")
    tmp.replace(target)
