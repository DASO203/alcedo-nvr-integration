"""What the app's web UI shows about pCloud (needs the homeassistant package, runs in CI)."""

from __future__ import annotations

from pathlib import Path
import sys
import types

import pytest

pytest.importorskip("homeassistant")
ROOT = Path(__file__).parents[1] / "custom_components"
PACKAGES = (("custom_components", ROOT), ("custom_components.alcedo_nvr", ROOT / "alcedo_nvr"))
for name, path in PACKAGES:
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(path)]
        sys.modules[name] = package

from custom_components.alcedo_nvr import pcloud_status as ps  # noqa: E402


def test_join_remote():
    assert ps.join_remote("/HomeAssistant/Sync", "alcedo") == "/HomeAssistant/Sync/alcedo"
    assert ps.join_remote("/", "/alcedo/") == "/alcedo"


def test_watch_folders_as_pcloud_sync_reads_them():
    value = "/media\n# comment\n/media/frigate/clips -> frigate/clips\nrelative/path\n/share/\n"
    assert ps.watch_folders(value) == [
        {"local": "/media", "remote": "media"},
        {"local": "/media/frigate/clips", "remote": "frigate/clips"},
        {"local": "/share", "remote": "share"},
    ]


def test_sync_settings_defaults():
    got = ps.sync_settings({"watch_folders": "/media"})
    assert got == {
        "remote_folder": "/HomeAssistant/Sync",
        "watch": [{"local": "/media", "remote": "media"}],
        "exclude": ["*.tmp", "*.part", ".*"],
        "delete_after_upload": False,
    }
    assert ps.sync_settings({"exclude_patterns": "alcedo,\n*.tmp"})["exclude"] == [
        "alcedo",
        "*.tmp",
    ]
