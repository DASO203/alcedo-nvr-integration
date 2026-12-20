"""Home Assistant sensors that start Alcedo events (Ring and Reolink, incl. doorbells).

* **Ring**: the motion and doorbell ("ding") sensors of ring-mqtt, and the
  motion / ding *event* entities of Home Assistant's own Ring integration
  (often used for the events while ring-mqtt delivers the stream; its device
  is matched by the Ring device id or the name). Alcedo never keeps a Ring
  stream open (that pauses Ring's own motion detection), so these sensors are
  what starts recording and the AI review.
* **Reolink** (Reolink integration): motion, person, vehicle, animal, package
  and the doorbell button ("visitor"). Alcedo also asks Reolink cameras itself;
  the sensors make doorbells and slow polling react at once.
* **Every other camera** taken over from Home Assistant (INSTAR, ONVIF, generic
  RTSP, ...): the motion / occupancy / doorbell sensors of its device. Alcedo's
  own motion detection on the stream works for these cameras in any case.
  A ring-mqtt stream added as a normal RTSP camera gets the Ring sensors too.
* **Sensors linked by hand** in the Alcedo web UI (camera settings, any
  integration): the app lists them in the camera's ``sensors``. The web UI
  gets the sensors to choose from with ``candidates()``.

The Home Assistant device of an Alcedo camera is found by the takeover link
("ring:<device>", "reolink:<entry>:<channel>"), by the stream address (ring-mqtt
cameras listed in the app options) or by the camera name. While a sensor stays
on, the event is extended every few seconds.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)

from .api import AlcedoError

if TYPE_CHECKING:
    from .api import AlcedoClient
    from .coordinator import AlcedoCoordinator

_LOGGER = logging.getLogger(__name__)
REPEAT = timedelta(seconds=10)  # extend the event while the sensor stays on
# Reolink binary sensors (translation key) -> Alcedo label
REOLINK_LABELS = {
    "motion": "motion",
    "person": "person",
    "vehicle": "vehicle",
    "pet": "animal",
    "dog_cat": "animal",
    "animal": "animal",
    "package": "package",
    "visitor": "ding",  # doorbell button
}
ALWAYS = ("ding", "package")  # sent whatever objects the camera watches for
_PREVIEW = re.compile(r"Preview_(\d{2})_", re.IGNORECASE)


def stream_key(url: str) -> str:
    """'host:port/path' without credentials - the app's ``stream_id``."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port or 554
    except ValueError:
        return ""
    return f"{host}:{port}{parts.path}" if host else ""


def _ring_devices(
    hass: HomeAssistant, registry: er.EntityRegistry, cam: dict[str, Any]
) -> set[str]:
    link = str(cam.get("ha_entity") or "")
    if link.startswith("ring:"):
        ref = link.removeprefix("ring:")
        if "." not in ref:
            return {ref}  # device id
        entry = registry.async_get(ref)  # older takeovers: the info sensor itself
        if entry is not None and entry.device_id:
            return {entry.device_id}
    # camera from the app options: the ring-mqtt info sensor with the same stream
    wanted = cam.get("stream_id") or ""
    devices = set()
    for state in hass.states.async_all("sensor"):
        source = next(
            (
                str(v)
                for k, v in state.attributes.items()
                if re.sub(r"[^a-z]", "", k.lower()) == "streamsource"
            ),
            "",
        )
        if wanted and source and stream_key(source) == wanted:
            entry = registry.async_get(state.entity_id)
            if entry is not None and entry.device_id:
                devices.add(entry.device_id)
    return devices


def _ring_core_devices(
    hass: HomeAssistant, devices: dr.DeviceRegistry, cam: dict[str, Any], linked: set[str]
) -> set[str]:
    """Devices of Home Assistant's Ring integration that belong to this camera.

    Same Ring device id in the identifiers (ring-mqtt uses it too) or the same
    name as the ring-mqtt device or the Alcedo camera.
    """
    ids: set[str] = set()
    names = {str(cam.get("name") or "").casefold()}
    for device_id in linked:
        device = devices.async_get(device_id)
        if device is not None:
            ids |= {str(v) for _d, v in device.identifiers}
            names |= {(device.name_by_user or "").casefold(), (device.name or "").casefold()}
    names.discard("")
    found = set()
    for entry in hass.config_entries.async_entries("ring"):
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
            own = {str(v) for _d, v in device.identifiers}
            name = (device.name_by_user or device.name or "").casefold()
            if own & ids or name in names:
                found.add(device.id)
    return found


def _reolink_devices(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    devices: dr.DeviceRegistry,
    cam: dict[str, Any],
) -> set[str]:
    link = str(cam.get("ha_entity") or "")
    entry_ids = (
        {link.split(":")[1]} if link.startswith("reolink:") and link.count(":") == 2 else set()
    )
    if not entry_ids:  # camera from the app options: Reolink entry with the same host
        host = str(cam.get("host") or "").lower()
        entry_ids = {
            e.entry_id
            for e in hass.config_entries.async_entries("reolink")
            if host and str(e.data.get("host", "")).lower() == host
        }
    candidates = {
        e.device_id
        for entry_id in entry_ids
        for e in er.async_entries_for_config_entry(registry, entry_id)
        if e.domain == "camera" and e.device_id
    }
    if len(candidates) <= 1:
        return candidates  # a single camera or doorbell
    # NVR / hub with several channels: the device with the camera's name or channel
    name = str(cam.get("name") or "").casefold()
    for device_id in candidates:
        device = devices.async_get(device_id)
        if device is not None and (device.name_by_user or device.name or "").casefold() == name:
            return {device_id}
    if m := _PREVIEW.search(str(cam.get("stream_id") or "")):
        marker = f"_{int(m[1]) - 1}_"
        for entry_id in entry_ids:
            for e in er.async_entries_for_config_entry(registry, entry_id):
                if e.domain == "camera" and e.device_id and marker in (e.unique_id or ""):
                    return {e.device_id}
    return set()


def _linked_devices(registry: er.EntityRegistry, cam: dict[str, Any]) -> set[str]:
    """Any other camera taken over from Home Assistant ("entity:<registry id>")."""
    link = str(cam.get("ha_entity") or "")
    if not link.startswith("entity:"):
        return set()
    entry = registry.async_get(link.removeprefix("entity:"))
    return {entry.device_id} if entry is not None and entry.device_id else set()


def _label(cam: dict[str, Any], entry: er.RegistryEntry) -> str | None:
    device_class = entry.device_class or entry.original_device_class
    if cam.get("type") == "ring":
        key = entry.translation_key or ""
        if entry.entity_id.endswith("_ding") or key == "ding" or device_class == "doorbell":
            return "ding"
        if device_class == "motion" or key == "motion" or entry.entity_id.endswith("_motion"):
            return "motion"
        return None
    label = REOLINK_LABELS.get(entry.translation_key or "")
    if label is None and device_class == "motion":
        label = "motion"
    if label is None and device_class == "doorbell":
        label = "ding"
    if label == "motion" and cam.get("type") != "reolink":
        return label  # no object recognition on these cameras: motion is what they have
    if label is None:
        return None
    objects = cam.get("objects") or []
    if label in ALWAYS or not objects or label in objects:
        return label
    return None  # e.g. a vehicle while the camera only watches for persons


def _device_class(hass: HomeAssistant, entry: er.RegistryEntry | None, entity_id: str) -> str:
    if entry is not None and (entry.device_class or entry.original_device_class):
        return str(entry.device_class or entry.original_device_class)
    state = hass.states.get(entity_id)
    return str(state.attributes.get("device_class") or "") if state is not None else ""


def manual_label(hass: HomeAssistant, entity_id: str, entry: er.RegistryEntry | None) -> str:
    """Label of a sensor linked by hand: doorbell, a detected object, or motion."""
    device_class = _device_class(hass, entry, entity_id)
    key = (entry.translation_key if entry is not None else None) or ""
    if device_class == "doorbell" or key == "ding" or entity_id.endswith("_ding"):
        return "ding"
    return REOLINK_LABELS.get(key, "motion")


def event_sensors(hass: HomeAssistant, cameras: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """binary_sensor / event entity id -> (Alcedo camera id, label)."""
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    out: dict[str, tuple[str, str]] = {}
    for cam in cameras:
        if cam.get("type") == "ring":
            found = _ring_devices(hass, registry, cam)
            found |= _ring_core_devices(hass, devices, cam, found)
        elif cam.get("type") == "reolink":
            found = _reolink_devices(hass, registry, devices, cam)
        else:  # INSTAR, generic RTSP, ...: the device of the camera taken over
            found = _linked_devices(registry, cam)
            if ring := _ring_devices(hass, registry, cam):
                # a ring-mqtt stream added as a normal camera: Ring's sensors start it
                ring |= _ring_core_devices(hass, devices, cam, ring)
                for device_id in ring:
                    for entry in er.async_entries_for_device(registry, device_id):
                        if entry.domain not in ("binary_sensor", "event") or entry.disabled:
                            continue
                        if (label := _label({**cam, "type": "ring"}, entry)) is not None:
                            out[entry.entity_id] = (cam["id"], label)
        for device_id in found:
            for entry in er.async_entries_for_device(registry, device_id):
                if entry.domain not in ("binary_sensor", "event") or entry.disabled:
                    continue
                if (label := _label(cam, entry)) is not None:
                    out[entry.entity_id] = (cam["id"], label)
    for cam in cameras:  # linked by hand in the web UI: these win
        for entity_id in cam.get("sensors") or []:
            entity_id = str(entity_id)
            if entity_id.split(".")[0] in ("binary_sensor", "event"):
                label = manual_label(hass, entity_id, registry.async_get(entity_id))
                out[entity_id] = (cam["id"], label)
    return out


# binary sensors that can stand for an alarm (the others: doors, windows, batteries ...)
ALARM_CLASSES = {"motion", "occupancy", "presence", "moving", "doorbell", "sound", "vibration"}
ALARM_WORDS = re.compile(
    r"motion|bewegung|person|human|people|vehicle|car|animal|pet|dog|cat|package|"
    r"visitor|ding|doorbell|klingel|detect|occupan|presence|crossline|intrusion",
    re.IGNORECASE,
)


def candidates(hass: HomeAssistant) -> list[dict[str, str]]:
    """Sensors the web UI offers to link to a camera (motion, doorbells, detections)."""
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    out = []
    for state in [*hass.states.async_all("binary_sensor"), *hass.states.async_all("event")]:
        entity_id = state.entity_id
        entry = registry.async_get(entity_id)
        if entry is not None and entry.disabled:
            continue
        device_class = _device_class(hass, entry, entity_id)
        name = str(state.attributes.get("friendly_name") or entity_id)
        key = (entry.translation_key if entry is not None else None) or ""
        if not (
            device_class in ALARM_CLASSES
            or key in REOLINK_LABELS
            or ALARM_WORDS.search(f"{entity_id} {name} {key}")
        ):
            continue
        device = devices.async_get(entry.device_id) if entry and entry.device_id else None
        out.append(
            {
                "entity_id": entity_id,
                "name": name,
                "device": (device.name_by_user or device.name or "") if device else "",
                "integration": entry.platform if entry is not None else "",
                "kind": manual_label(hass, entity_id, entry),
            }
        )
    return out


class EventSensors:
    """Forwards the sensors of the Alcedo cameras to the app."""

    def __init__(
        self, hass: HomeAssistant, client: AlcedoClient, coordinator: AlcedoCoordinator
    ) -> None:
        self._hass = hass
        self._client = client
        self._coordinator = coordinator
        self.sensors: dict[str, tuple[str, str]] = {}
        self.last_sent: dict[str, Any] = {}  # for the diagnostics
        self._warned: set[str] = set()
        self._unsubs: list[Callable[[], None]] = []
        self._unsub_track: Callable[[], None] | None = None
        self._reported: Any = None  # what the app's web UI got last

    @callback
    def resend(self) -> None:
        """The app (re)connected: it needs the sensor list again."""
        self._reported = None
        self._update()

    @callback
    def async_start(self) -> None:
        self._unsubs.append(self._coordinator.async_add_listener(self._update))
        self._unsubs.append(async_track_time_interval(self._hass, self._repeat, REPEAT))
        # entities of other integrations may appear after Alcedo (start-up order)
        self._unsubs.append(
            self._hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_changed)
        )
        self._update()

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._unsub_track is not None:
            self._unsub_track()
            self._unsub_track = None

    @callback
    def _registry_changed(self, _event: Event) -> None:
        self._update()

    @callback
    def _update(self) -> None:
        """Camera list or entities changed: follow the matching sensors."""
        cameras = ((self._coordinator.data or {}).get("info") or {}).get("cameras", [])
        sensors = event_sensors(self._hass, cameras)
        for cam in cameras:
            has = any(c == cam["id"] for c, _l in sensors.values())
            if cam.get("type") == "ring" and not has and cam["id"] not in self._warned:
                self._warned.add(cam["id"])
                _LOGGER.warning(
                    "No motion sensor of the Ring camera %s found in Home Assistant "
                    "(ring-mqtt or Ring integration with the same device name) - "
                    "Alcedo cannot start events for it",
                    cam.get("name"),
                )
        self._report(sensors)
        if sensors == self.sensors:
            return
        self.sensors = sensors
        if self._unsub_track is not None:
            self._unsub_track()
            self._unsub_track = None
        if sensors:
            _LOGGER.info(
                "Sensors that start Alcedo events: %s",
                ", ".join(f"{e} -> {c} ({label})" for e, (c, label) in sensors.items()),
            )
            self._unsub_track = async_track_state_change_event(
                self._hass, list(sensors), self._changed
            )

    @callback
    def _report(self, sensors: dict[str, tuple[str, str]]) -> None:
        """Tell the app's web UI the sensors to choose from and the links in use."""
        payload = {
            "sensors": candidates(self._hass),
            "links": {e: [c, label] for e, (c, label) in sensors.items()},
        }
        if payload == self._reported or not self._coordinator.connected:
            return
        self._reported = payload
        self._hass.async_create_task(self._send_report(payload), eager_start=True)

    async def _send_report(self, payload: dict[str, Any]) -> None:
        try:
            await self._client.ha_sensors(payload)
        except AlcedoError as err:  # older app: no sensor list yet
            _LOGGER.debug("App does not take the sensor list: %s", err)

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        old = event.data["old_state"]
        if new is None:
            return
        if new.domain == "event":
            # event entity: its state is the time of the last event - every new one counts
            if old is None or new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                return
            if old.state == new.state:
                return
        elif new.state != STATE_ON or (old is not None and old.state == STATE_ON):
            return
        self._send(event.data["entity_id"])

    @callback
    def _repeat(self, _now: datetime) -> None:
        for entity_id in self.sensors:
            state = self._hass.states.get(entity_id)
            if state is not None and state.state == STATE_ON:
                self._send(entity_id)

    @callback
    def _send(self, entity_id: str) -> None:
        camera, label = self.sensors[entity_id]
        self._hass.async_create_task(self._trigger(entity_id, camera, label), eager_start=True)

    async def _trigger(self, entity_id: str, camera: str, label: str) -> None:
        try:
            await self._client.trigger(camera, label)
        except AlcedoError as err:
            self.last_sent = {"sensor": entity_id, "camera": camera, "error": str(err)}
            _LOGGER.warning("%s of %s could not be sent to Alcedo: %s", label, camera, err)
            return
        self.last_sent = {"sensor": entity_id, "camera": camera, "label": label}
        _LOGGER.debug("%s -> Alcedo %s (%s)", entity_id, camera, label)
