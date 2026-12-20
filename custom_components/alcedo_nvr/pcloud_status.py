"""What goes to pCloud, and where - reported to the Alcedo app for its web UI.

Only a few folder settings of pCloud Sync are read (its target folder, watch
folders and file patterns) - never its login: the app shows which of its
folders pCloud Sync uploads as well (a second copy next to the alarms this
integration uploads).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath
import re
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .const import PCLOUD_DOMAIN

# pCloud Sync's own defaults (its const.py)
SYNC_REMOTE_DEFAULT = "/HomeAssistant/Sync"
SYNC_EXCLUDE_DEFAULT = "*.tmp, *.part, .*"


def join_remote(*parts: str) -> str:
    """Absolute pCloud path from pieces ("/HomeAssistant/Sync" + "alcedo")."""
    pieces = [p for part in parts for p in str(part or "").replace("\\", "/").split("/") if p]
    return "/" + "/".join(pieces)


def watch_folders(value: str | None) -> list[dict[str, str]]:
    """pCloud Sync's watch folder option: one per line, "local -> remote" optional."""
    out: list[dict[str, str]] = []
    for raw in (value or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        local, _, remote = (s.strip() for s in line.partition("->"))
        local = local.rstrip("/") or local
        if not local.startswith("/"):
            continue
        out.append({"local": local, "remote": remote or PurePosixPath(local).name or "root"})
    return out


def patterns(value: str | None) -> list[str]:
    return [p.strip() for p in re.split(r"[,\n]", value or "") if p.strip()]


def sync_settings(options: Mapping[str, Any]) -> dict[str, Any]:
    """The folder settings of one pCloud Sync entry (as the app needs them)."""
    return {
        "remote_folder": str(options.get("remote_folder") or SYNC_REMOTE_DEFAULT),
        "watch": watch_folders(options.get("watch_folders")),
        "exclude": patterns(options.get("exclude_patterns", SYNC_EXCLUDE_DEFAULT)),
        "delete_after_upload": bool(options.get("delete_after_upload", False)),
    }


def pcloud_sync(hass: HomeAssistant) -> dict[str, Any] | None:
    """Settings of the loaded pCloud Sync entry, or None (not installed)."""
    for entry in hass.config_entries.async_entries(PCLOUD_DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return sync_settings(entry.options)
    return None
