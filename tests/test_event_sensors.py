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
    "core1": [  # Home Assistant's own Ring integration: event entities
        _entry("event.haustuer_motion", "motion", "core1", "motion"),
        _entry("event.haustuer_ding", "doorbell", "core1", "ding"),
        _entry("sensor.haustuer_battery", "battery", "core1"),
    ],
    "instar1": [
        _entry("camera.garten", device="instar1"),
        _entry("binary_sensor.garten_alarm", "motion", "instar1"),
        _entry("binary_sensor.garten_online", "connectivity", "instar1"),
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


def _device(device_id, name, identifiers):
    return SimpleNamespace(id=device_id, name=name, name_by_user=None, identifiers=identifiers)


DEVICE_INFO = {
    "ring1": _device("ring1", "Front", {("mqtt", "123456")}),  # ring-mqtt
    "core1": _device("core1", "Haustür", {("ring", "999")}),  # Ring integration
}


@pytest.fixture
def hass(monkeypatch):
    registry = SimpleNamespace(async_get=BY_ID.get)
    monkeypatch.setattr(es.er, "async_get", lambda _h: registry)
    monkeypatch.setattr(es.dr, "async_get", lambda _h: SimpleNamespace(async_get=DEVICE_INFO.get))
    monkeypatch.setattr(
        es.dr,
        "async_entries_for_config_entry",
        lambda _r, entry_id: [DEVICE_INFO["core1"]] if entry_id == "ring_core" else [],
    )
    monkeypatch.setattr(es.er, "async_entries_for_device", lambda _r, dev: DEVICES.get(dev, []))
    monkeypatch.setattr(
        es.er,
        "async_entries_for_config_entry",
        lambda _r, entry_id: DEVICES["doorbell"] if entry_id == "reo1" else [],
    )
    info = State("sensor.front_info", "ok", {"stream_Source": "rtsp://u:p@ring-mqtt:8554/abc_live"})
    return SimpleNamespace(
        states=SimpleNamespace(
            async_all=lambda domain: [info] if domain == "sensor" else [],
            get=lambda entity_id: None,
        ),
        config_entries=SimpleNamespace(
            async_entries=lambda domain: {
                "reolink": [SimpleNamespace(entry_id="reo1", data={"host": "192.168.1.30"})],
                "ring": [SimpleNamespace(entry_id="ring_core", data={})],
            }.get(domain, [])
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


def test_ring_events_from_the_ring_integration(hass):
    """Stream from ring-mqtt, motion from Home Assistant's Ring integration (event entities)."""
    cam = {
        "id": "haustuer",
        "name": "Haustür",
        "type": "ring",
        "ha_entity": "",
        "stream_id": "other:8554/x_live",
    }  # no ring-mqtt sensor found: matched by name
    assert es.event_sensors(hass, [cam]) == {
        "event.haustuer_motion": ("haustuer", "motion"),
        "event.haustuer_ding": ("haustuer", "ding"),
    }
    # same Ring device id in the identifiers of the ring-mqtt device
    DEVICE_INFO["ring1"].identifiers = {("mqtt", "999")}
    try:
        linked = {"id": "tuer", "name": "Front", "type": "ring", "ha_entity": "ring:ring1"}
        found = es.event_sensors(hass, [linked])
        assert found["event.haustuer_motion"] == ("tuer", "motion")
        assert found["binary_sensor.front_motion"] == ("tuer", "motion")
    finally:
        DEVICE_INFO["ring1"].identifiers = {("mqtt", "123456")}


def test_event_entity_triggers_on_every_new_event():
    sent = []

    class Client:
        async def trigger(self, camera, label):
            sent.append((camera, label))

    class Hass:
        states = SimpleNamespace(get=lambda eid: None)

        def async_create_task(self, coro, eager_start=True):
            return asyncio.get_event_loop().create_task(coro)

    def change(old, new):
        eid = "event.haustuer_motion"
        return SimpleNamespace(
            data={
                "entity_id": eid,
                "old_state": old and State(eid, old),
                "new_state": new and State(eid, new),
            }
        )

    async def run():
        sensors = es.EventSensors(Hass(), Client(), SimpleNamespace(data={}))
        sensors.sensors = {"event.haustuer_motion": ("haustuer", "motion")}
        sensors._changed(change(None, "2026-12-04T20:00:00+00:00"))  # restored at start
        sensors._changed(change("unknown", "2026-12-04T20:01:00+00:00"))  # first event
        sensors._changed(change("2026-12-04T20:01:00+00:00", "2026-12-04T20:05:00+00:00"))
        sensors._changed(change("2026-12-04T20:05:00+00:00", "unavailable"))
        await asyncio.sleep(0)

    asyncio.run(run())
    assert sent == [("haustuer", "motion"), ("haustuer", "motion")]


def test_other_cameras_use_the_sensors_of_their_device(hass, monkeypatch):
    """INSTAR / generic cameras taken over from Home Assistant: motion of the same device."""
    registry = SimpleNamespace(
        async_get=lambda ref: {"reg-123": BY_ID["camera.garten"]}.get(ref, BY_ID.get(ref))
    )
    monkeypatch.setattr(es.er, "async_get", lambda _h: registry)
    cam = {"id": "garten", "type": "instar", "ha_entity": "entity:reg-123", "objects": ["person"]}
    # motion counts although the camera watches for persons: it cannot tell them apart
    assert es.event_sensors(hass, [cam]) == {"binary_sensor.garten_alarm": ("garten", "motion")}
    assert es.event_sensors(hass, [{**cam, "ha_entity": ""}]) == {}


def test_archive_finds_pcloud_files_by_name():
    """The app asks for an alarm kept in pCloud by its file name."""
    from custom_components.alcedo_nvr.archive import PcloudArchive

    arch = PcloudArchive.__new__(PcloudArchive)
    arch.events = {
        "e1": {"clip": "alcedo/2026-12-02_08-27-38_Einfahrt.mp4", "snapshot": "alcedo/s.jpg"},
        "e2": {"snapshot": "alcedo/2026-12-02_09-00-00_Garten.jpg"},
    }
    assert arch.path_of("2026-12-02_08-27-38_Einfahrt.mp4") == (
        "alcedo/2026-12-02_08-27-38_Einfahrt.mp4"
    )
    assert arch.path_of("missing.mp4") is None
    assert len(arch.paths()) == 3


def test_ring_mqtt_stream_added_as_normal_camera(hass):
    """A ring-mqtt RTSP stream added by hand (generic): Ring's sensors start its alarms."""
    cam = {"id": "hof", "type": "generic", "ha_entity": "", "stream_id": "ring-mqtt:8554/abc_live"}
    assert es.event_sensors(hass, [cam]) == {
        "binary_sensor.front_motion": ("hof", "motion"),
        "binary_sensor.front_ding": ("hof", "ding"),
    }


def test_sensors_linked_by_hand(hass):
    """Any integration's sensor linked in the web UI - also one without a device."""
    cam = {
        "id": "garage",
        "type": "generic",
        "ha_entity": "",
        "stream_id": "192.168.1.9:554/live",
        "sensors": [
            "binary_sensor.garten_alarm",  # another device's motion sensor
            "event.haustuer_ding",  # a doorbell event entity
            "binary_sensor.doorbell_person",  # a Reolink person detection
            "binary_sensor.yaml_template",  # not in the entity registry
            "light.not_a_sensor",
        ],
    }
    assert es.event_sensors(hass, [cam]) == {
        "binary_sensor.garten_alarm": ("garage", "motion"),
        "event.haustuer_ding": ("garage", "ding"),
        "binary_sensor.doorbell_person": ("garage", "person"),
        "binary_sensor.yaml_template": ("garage", "motion"),
    }
