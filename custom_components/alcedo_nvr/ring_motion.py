"""Ring motion: Ring's own detection starts Alcedo events.

A Ring camera taken over from ring-mqtt is known in Alcedo by its Home
Assistant device ("ring:<device id>"). The motion sensor (and the doorbell
"ding" sensor) of that device start an event in the Alcedo app; the app then
opens the stream, records and lets the AI review the event. While the sensor
stays on, the event is extended every few seconds.

Alcedo never keeps a Ring stream open by itself: an open stream stops Ring's
own motion detection.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_ON
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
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


def ring_sensors(
    registry: er.EntityRegistry, cameras: list[dict[str, Any]]
) -> dict[str, tuple[str, str]]:
    """binary_sensor entity id -> (Alcedo camera id, label) for all Ring cameras."""
    out: dict[str, tuple[str, str]] = {}
    for cam in cameras:
        source = str(cam.get("ha_entity") or "")
        if cam.get("type") != "ring" or not source.startswith("ring:"):
            continue
        device_id = source.removeprefix("ring:")
        for entry in er.async_entries_for_device(registry, device_id):
            if entry.domain != "binary_sensor" or entry.disabled:
                continue
            device_class = entry.device_class or entry.original_device_class
            if entry.entity_id.endswith("_ding"):
                out[entry.entity_id] = (cam["id"], "ding")  # doorbell pressed
            elif device_class == "motion":
                out[entry.entity_id] = (cam["id"], "motion")
    return out


class RingMotion:
    """Forwards Ring motion / ding sensors of the Alcedo cameras to the app."""

    def __init__(
        self, hass: HomeAssistant, client: AlcedoClient, coordinator: AlcedoCoordinator
    ) -> None:
        self._hass = hass
        self._client = client
        self._coordinator = coordinator
        self._sensors: dict[str, tuple[str, str]] = {}
        self._unsubs: list[Callable[[], None]] = []
        self._unsub_track: Callable[[], None] | None = None

    @callback
    def async_start(self) -> None:
        self._unsubs.append(self._coordinator.async_add_listener(self._update))
        self._unsubs.append(async_track_time_interval(self._hass, self._repeat, REPEAT))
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
    def _update(self) -> None:
        """Camera list changed: follow the matching sensors."""
        data = self._coordinator.data or {}
        sensors = ring_sensors(
            er.async_get(self._hass), (data.get("info") or {}).get("cameras", [])
        )
        if sensors == self._sensors:
            return
        self._sensors = sensors
        if self._unsub_track is not None:
            self._unsub_track()
            self._unsub_track = None
        if sensors:
            _LOGGER.debug("Ring sensors for Alcedo: %s", sensors)
            self._unsub_track = async_track_state_change_event(
                self._hass, list(sensors), self._changed
            )

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        old = event.data["old_state"]
        if new is None or new.state != STATE_ON or (old is not None and old.state == STATE_ON):
            return
        self._send(event.data["entity_id"])

    @callback
    def _repeat(self, _now: datetime) -> None:
        for entity_id in self._sensors:
            state = self._hass.states.get(entity_id)
            if state is not None and state.state == STATE_ON:
                self._send(entity_id)

    @callback
    def _send(self, entity_id: str) -> None:
        camera, label = self._sensors[entity_id]
        self._hass.async_create_task(self._trigger(camera, label), eager_start=True)

    async def _trigger(self, camera: str, label: str) -> None:
        try:
            await self._client.trigger(camera, label)
        except AlcedoError as err:
            _LOGGER.warning("Ring %s for %s could not be sent to Alcedo: %s", label, camera, err)
