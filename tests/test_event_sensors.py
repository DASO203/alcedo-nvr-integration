"""Ring / Reolink sensors that start Alcedo events (needs the homeassistant package, runs in CI)."""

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

from custom_components.alcedo_nvr import event_sensors as es  # noqa: E402
from homeassistant.core import State  # noqa: E402


def _entry(entity_id, device_class=None, device=None, translation_key=None, unique_id=""):
    return SimpleNamespace(
        entity_id=entity_id,
        domain=entity_id.split(".")[0],
        device_class=None,
        original_device_class=device_class,
        disabled=False,
        device_id=device,
        translation_key=translation_key,
        unique_id=unique_id,
    )


DEVICES = {
    "ring1": [
        _entry("sensor.front_info", device="ring1"),
        _entry("binary_sensor.front_motion", "motion", "ring1"),
        _entry("binary_sensor.front_ding", "occupancy", "ring1"),
        _entry("binary_sensor.front_online", "connectivity", "ring1"),
    ],
    "doorbell": [
        _entry("camera.doorbell_fluent", device="doorbell", unique_id="uid_0_sub"),
        _entry("binary_sensor.doorbell_motion", "motion", "doorbell", "motion"),
        _entry("binary_sensor.doorbell_person", "occupancy", "doorbell", "person"),
        _entry("binary_sensor.doorbell_vehicle", "occupancy", "doorbell", "vehicle"),
        _entry("binary_sensor.doorbell_visitor", "occupancy", "doorbell", "visitor"),
    ],
}
BY_ID = {e.entity_id: e for entries in DEVICES.values() for e in entries}


@pytest.fixture
def hass(monkeypatch):
    registry = SimpleNamespace(async_get=BY_ID.get)
    monkeypatch.setattr(es.er, "async_get", lambda _h: registry)
    monkeypatch.setattr(es.dr, "async_get", lambda _h: SimpleNamespace(async_get=lambda _d: None))
    monkeypatch.setattr(es.er, "async_entries_for_device", lambda _r, dev: DEVICES.get(dev, []))
    monkeypatch.setattr(
        es.er,
        "async_entries_for_config_entry",
        lambda _r, entry_id: DEVICES["doorbell"] if entry_id == "reo1" else [],
    )
    info = State("sensor.front_info", "ok", {"stream_Source": "rtsp://u:p@ring-mqtt:8554/abc_live"})
    return SimpleNamespace(
        states=SimpleNamespace(async_all=lambda domain: [info]),
        config_entries=SimpleNamespace(
            async_entries=lambda domain: [
                SimpleNamespace(entry_id="reo1", data={"host": "192.168.1.30"})
            ]
        ),
    )


def test_ring_by_device_info_sensor_or_stream(hass):
    expected = {
        "binary_sensor.front_motion": ("tuer", "motion"),
        "binary_sensor.front_ding": ("tuer", "ding"),
    }
    for link in ("ring:ring1", "ring:sensor.front_info", ""):
        cam = {
            "id": "tuer",
            "type": "ring",
            "ha_entity": link,
            "stream_id": "ring-mqtt:8554/abc_live",
        }
        assert es.event_sensors(hass, [cam]) == expected, link
    other = {"id": "x", "type": "ring", "ha_entity": "", "stream_id": "ring-mqtt:8554/other"}
    assert es.event_sensors(hass, [other]) == {}


def test_reolink_doorbell(hass):
    cam = {
        "id": "klingel",
        "type": "reolink",
        "ha_entity": "reolink:reo1:0",
        "objects": ["person"],
        "host": "192.168.1.30",
    }
    expected = {
        "binary_sensor.doorbell_person": ("klingel", "person"),
        "binary_sensor.doorbell_visitor": ("klingel", "ding"),  # always: the button
    }
    assert es.event_sensors(hass, [cam]) == expected
    # from the app options (no takeover link): found by its host
    assert es.event_sensors(hass, [{**cam, "ha_entity": ""}]) == expected
    everything = es.event_sensors(hass, [{**cam, "objects": []}])
    assert everything["binary_sensor.doorbell_vehicle"] == ("klingel", "vehicle")
    assert everything["binary_sensor.doorbell_motion"] == ("klingel", "motion")


def test_on_change_triggers_once_and_repeats_while_on():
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
        sensors = es.EventSensors(Hass(), Client(), SimpleNamespace(data={}))
        sensors.sensors = {"binary_sensor.front_motion": ("tuer", "motion")}

        def change(old, new):
            return SimpleNamespace(
                data={
                    "entity_id": "binary_sensor.front_motion",
                    "old_state": old and State("binary_sensor.front_motion", old),
                    "new_state": new and State("binary_sensor.front_motion", new),
                }
            )

        sensors._changed(change("off", "on"))
        sensors._changed(change("on", "on"))  # attribute update: no new trigger
        sensors._changed(change("on", "off"))
        sensors._repeat(None)  # still on according to the state machine: extend
        await asyncio.sleep(0)
        assert sensors.last_sent["label"] == "motion"

    asyncio.run(run())
    assert sent == [("tuer", "motion"), ("tuer", "motion")]
