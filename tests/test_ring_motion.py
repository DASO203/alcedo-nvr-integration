"""Ring motion forwarding (needs the homeassistant package, runs in CI)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import types
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
ROOT = Path(__file__).parents[1] / "custom_components"
# load the module without the integration's __init__ (it pulls in the camera platform)
PACKAGES = (("custom_components", ROOT), ("custom_components.alcedo_nvr", ROOT / "alcedo_nvr"))
for name, path in PACKAGES:
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(path)]
        sys.modules[name] = package

from custom_components.alcedo_nvr import ring_motion  # noqa: E402
from homeassistant.core import State  # noqa: E402


def _entry(entity_id: str, device_class: str | None = None, disabled: bool = False):
    return SimpleNamespace(
        entity_id=entity_id,
        domain=entity_id.split(".")[0],
        device_class=None,
        original_device_class=device_class,
        disabled=disabled,
    )


ENTITIES = {
    "dev1": [
        _entry("binary_sensor.front_motion", "motion"),
        _entry("binary_sensor.front_ding", "occupancy"),
        _entry("binary_sensor.front_online", "connectivity"),
        _entry("camera.front_snapshot"),
        _entry("binary_sensor.front_old_motion", "motion", disabled=True),
    ]
}
CAMERAS = [
    {"id": "haustuer", "type": "ring", "ha_entity": "ring:dev1"},
    {"id": "hof", "type": "reolink", "ha_entity": "reolink:abc:0"},
]


def test_ring_sensors(monkeypatch):
    monkeypatch.setattr(
        ring_motion.er, "async_entries_for_device", lambda _reg, dev: ENTITIES.get(dev, [])
    )
    assert ring_motion.ring_sensors(None, CAMERAS) == {
        "binary_sensor.front_motion": ("haustuer", "motion"),
        "binary_sensor.front_ding": ("haustuer", "ding"),
    }


def test_motion_on_triggers_once_per_change():
    sent: list[tuple[str, str]] = []

    class Client:
        async def trigger(self, camera, label):
            sent.append((camera, label))

    class Hass:
        def __init__(self):
            self.states = SimpleNamespace(get=lambda eid: State(eid, "on"))

        def async_create_task(self, coro, eager_start=True):
            return asyncio.get_event_loop().create_task(coro)

    async def run():
        motion = ring_motion.RingMotion(Hass(), Client(), SimpleNamespace(data={}))
        motion._sensors = {"binary_sensor.front_motion": ("haustuer", "motion")}

        def change(old, new):
            return SimpleNamespace(
                data={
                    "entity_id": "binary_sensor.front_motion",
                    "old_state": old and State("binary_sensor.front_motion", old),
                    "new_state": new and State("binary_sensor.front_motion", new),
                }
            )

        motion._changed(change("off", "on"))
        motion._changed(change("on", "on"))  # attribute update: no new trigger
        motion._changed(change("on", "off"))
        motion._repeat(None)  # still on according to the state machine: extend
        await asyncio.sleep(0)

    asyncio.run(run())
    assert sent == [("haustuer", "motion"), ("haustuer", "motion")]
