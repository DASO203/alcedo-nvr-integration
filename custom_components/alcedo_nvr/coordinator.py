"""Coordinator: polls the app, receives push events and hands clips to pCloud Sync."""

from __future__ import annotations

from datetime import timedelta
import logging
import time
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import ConfigEntryAuthFailed, ServiceValidationError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AlcedoAuthError, AlcedoClient, AlcedoError
from .archive import PcloudArchive
from .const import (
    CONF_PCLOUD_MODE,
    CONF_PCLOUD_SNAPSHOT,
    CONF_PCLOUD_SUBFOLDER,
    DEFAULT_PCLOUD_SUBFOLDER,
    DOMAIN,
    EVENT_ALCEDO,
    PCLOUD_ALL,
    PCLOUD_DOMAIN,
    PCLOUD_OFF,
    PCLOUD_SERVICE,
    POLL_MINUTES,
)
from .pcloud_status import join_remote, pcloud_sync

_LOGGER = logging.getLogger(__name__)


class AlcedoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Data: {"info": <app info>, "last_event": {camera_id: event}}."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AlcedoClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=POLL_MINUTES),
        )
        self.client = client
        self.connected = False
        self.pcloud_uploads = 0
        self.pcloud_last_error: str | None = None
        self.pcloud_last_upload: float | None = None
        self.archive = PcloudArchive(hass, entry.entry_id, dict(entry.options))

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            info = await self.client.info()
            events = await self.client.events(limit=100)
        except AlcedoAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AlcedoError as err:
            raise UpdateFailed(str(err)) from err
        # the app's web UI shows the pCloud status: keep it current (pCloud Sync settings)
        self.hass.async_create_task(self._tell_pcloud_mode())
        last: dict[str, dict[str, Any]] = {}
        for event in events:  # newest first
            last.setdefault(event["camera"], event)
        return {"info": info, "last_event": last}

    def camera(self, camera_id: str) -> dict[str, Any] | None:
        for cam in (self.data or {}).get("info", {}).get("cameras", []):
            if cam["id"] == camera_id:
                return cam
        return None

    # ------------------------------------------------------------- push

    def set_connected(self, connected: bool) -> None:
        if connected != self.connected:
            self.connected = connected
            _LOGGER.debug("Alcedo push channel %s", "connected" if connected else "lost")
            if self.data:
                self.async_update_listeners()

    async def handle_message(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "hello":
            self.hass.async_create_task(self._tell_pcloud_mode())
            if self._camera_set_changed(message.get("info") or {}):
                # cameras were added / removed (e.g. taken over from Home Assistant)
                _LOGGER.info("Alcedo camera list changed, reloading the integration")
                self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
                return
            await self.async_request_refresh()
            # (re)connected: hand the app the Home Assistant cameras right away
            self.config_entry.runtime_data.scanner.schedule(2)
            if self.config_entry.runtime_data.sensors is not None:
                self.config_entry.runtime_data.sensors.resend()  # and the sensor list
            return
        if kind == "archive_upload" and isinstance(message.get("event"), dict):
            # an alarm at the end of its retention that is not in pCloud yet
            self.hass.async_create_task(self._to_pcloud(message["event"]))
            return
        if kind in ("archive_link", "archive_list"):
            # the app plays an alarm kept in pCloud / looks for older uploads
            self.hass.async_create_task(self._archive_answer(message))
            return
        if kind == "scan_request":
            # the web UI of the app wants to show the Home Assistant cameras
            self.config_entry.runtime_data.scanner.schedule(0.5)
            return
        if kind == "offer_add":
            # the user picked Home Assistant cameras in the Alcedo web UI
            keys = [str(k) for k in message.get("keys") or []]
            settings = message.get("settings") if isinstance(message.get("settings"), dict) else {}
            self.hass.async_create_task(
                self.config_entry.runtime_data.scanner.async_take_over(keys, settings)
            )
            return
        if self.data is None:
            return
        data = {**self.data, "last_event": dict(self.data["last_event"])}
        if kind in ("event_start", "event_update", "event_verdict", "event_end"):
            event = message["event"]
            cam = self.camera(event["camera"])
            if cam is not None:
                cam["active_event"] = None if kind == "event_end" else event
            data["last_event"][event["camera"]] = event
            self.hass.bus.async_fire(
                EVENT_ALCEDO, {"type": kind.removeprefix("event_"), **_event_data(event)}
            )
            if kind == "event_end":
                self.hass.async_create_task(self._to_pcloud(event))
                self.hass.async_create_task(self.async_request_refresh())
        elif kind == "camera_update":
            cam = self.camera(message["camera"])
            if cam is not None:
                for key in ("recording", "detection"):
                    if key in message:
                        cam[key] = message[key]
        self.async_set_updated_data(data)

    def _camera_set_changed(self, info: dict[str, Any]) -> bool:
        if not self.data or "cameras" not in info:
            return False
        old = {c["id"] for c in self.data["info"].get("cameras", [])}
        return old != {c["id"] for c in info["cameras"]}

    def pcloud_mode(self) -> str:
        """What this integration uploads to pCloud right now."""
        mode = self.config_entry.options.get(CONF_PCLOUD_MODE, PCLOUD_OFF)
        if not self.hass.services.has_service(PCLOUD_DOMAIN, PCLOUD_SERVICE):
            return PCLOUD_OFF
        return mode

    def pcloud_status(self) -> dict[str, Any]:
        """What goes to pCloud and where - shown in the app's web UI."""
        options = self.config_entry.options
        sync = pcloud_sync(self.hass)
        subfolder = options.get(CONF_PCLOUD_SUBFOLDER, DEFAULT_PCLOUD_SUBFOLDER)
        remote = sync["remote_folder"] if sync else ""
        return {
            "installed": self.hass.services.has_service(PCLOUD_DOMAIN, PCLOUD_SERVICE),
            "configured": options.get(CONF_PCLOUD_MODE, PCLOUD_OFF),
            "folder": join_remote(remote, subfolder) if sync else None,
            "snapshot": bool(options.get(CONF_PCLOUD_SNAPSHOT, True)),
            "uploads": self.pcloud_uploads,
            "last_upload": self.pcloud_last_upload,
            "last_error": self.pcloud_last_error,
            "sync": sync,
        }

    async def _tell_pcloud_mode(self) -> None:
        """The app waits for the pCloud upload before it deletes an alarm locally."""
        try:
            await self.client.archive_mode(
                self.pcloud_mode(), self.archive.available, self.pcloud_status()
            )
        except AlcedoError as err:  # older app: no archive yet
            _LOGGER.debug("App does not take the pCloud mode: %s", err)

    async def _archive_answer(self, message: dict[str, Any]) -> None:
        archive = self.archive
        reply: dict[str, Any] = {"request": message.get("request")}
        if message.get("type") == "archive_link":
            name = str(message.get("name") or "")
            path = message.get("path") or archive.path_of(name)
            if not path and name:
                await archive.async_refresh(force=True)
                path = archive.path_of(name) or f"{archive.folder.strip('/')}/{name}"
            reply["url"] = await archive.async_link_path(str(path)) if path else None
        else:
            await archive.async_refresh(force=True)
            reply["files"] = archive.paths()
        try:
            await self.client.archive_reply(reply)
        except AlcedoError as err:
            _LOGGER.debug("Answer to the app failed: %s", err)

    async def _pcloud_call(self, data: dict[str, Any], wants_response: bool) -> Any:
        return await self.hass.services.async_call(
            PCLOUD_DOMAIN, PCLOUD_SERVICE, data, blocking=True, return_response=wants_response
        )

    async def _to_pcloud(self, event: dict[str, Any]) -> None:
        """Hand finished events to the pCloud Sync integration (if configured)."""
        options = self.config_entry.options
        mode = options.get(CONF_PCLOUD_MODE, PCLOUD_OFF)
        if mode == PCLOUD_OFF or not (event.get("confirmed") or mode == PCLOUD_ALL):
            return
        if not self.hass.services.has_service(PCLOUD_DOMAIN, PCLOUD_SERVICE):
            self.pcloud_last_error = "pCloud Sync is not installed or not loaded"
            _LOGGER.warning("Event %s: %s", event["id"], self.pcloud_last_error)
            return
        paths = pcloud_files(event, options.get(CONF_PCLOUD_SNAPSHOT, True))
        # one folder for all cameras; the file names carry date, time and camera
        subfolder = options.get(CONF_PCLOUD_SUBFOLDER, DEFAULT_PCLOUD_SUBFOLDER)
        wants_response = (
            self.hass.services.supports_response(PCLOUD_DOMAIN, PCLOUD_SERVICE)
            is not SupportsResponse.NONE
        )
        uploaded: list[str] = []
        failed = False
        for kind, path in paths:
            if not path:
                continue
            data = {
                "path": path,
                "subfolder": subfolder,
                "delete_after_upload": False,
                # no YYYY/MM/DD folders: everything in one folder (pCloud Sync 0.7.0+)
                "date_subfolders": False,
            }
            try:
                try:
                    result = await self._pcloud_call(data, wants_response)
                except (vol.Invalid, ServiceValidationError) as err:
                    if "date_subfolders" not in str(err):
                        raise
                    # older pCloud Sync without the field: upload anyway (with its date folders)
                    data.pop("date_subfolders")
                    result = await self._pcloud_call(data, wants_response)
                    _LOGGER.info("Update pCloud Sync to 0.7.0 to upload without date folders")
                remote = f"{subfolder.strip('/')}/{path.rsplit('/', 1)[-1]}"
                if isinstance(result, dict) and result.get("remote_path"):
                    remote = result["remote_path"]
                    self.archive.record(event, kind, remote)
                uploaded.append(remote)
                self.pcloud_uploads += 1
                self.pcloud_last_upload = time.time()
                self.pcloud_last_error = None
            except Exception as err:
                failed = True
                self.pcloud_last_error = str(err)
                _LOGGER.warning("pCloud upload of %s failed: %s", path, err)
        if uploaded and not failed:
            # everything is in pCloud: the app may delete its local copy (if set so)
            try:
                await self.client.archived(event["id"], uploaded)
            except AlcedoError as err:
                _LOGGER.debug("App does not take the upload report: %s", err)
        if uploaded or failed:
            await self._tell_pcloud_mode()  # the app's web UI shows the last upload
        self.async_update_listeners()


def pcloud_files(event: dict[str, Any], with_snapshot: bool) -> list[tuple[str, str]]:
    """(kind, local path) to upload, following the camera's capture mode.

    video: the clip - images: the picture series - both: clip + pictures.
    Events of older app versions (no capture mode) keep clip + snapshot.
    """
    clip = event.get("clip_path")
    images = list(event.get("images") or [])
    capture = event.get("capture")
    files: list[tuple[str, str]] = []
    if capture is None:
        if clip:
            files.append(("clip", clip))
        if (with_snapshot or not clip) and event.get("snapshot_path"):
            files.append(("snapshot", event["snapshot_path"]))
        return files
    if capture != "images" and clip:
        files.append(("clip", clip))
    if capture != "video":
        # the first picture is remembered as "snapshot" for the pCloud archive
        files.extend(("snapshot" if i == 0 else "image", p) for i, p in enumerate(images))
    if not files and event.get("snapshot_path"):
        files.append(("snapshot", event["snapshot_path"]))
    return files


def _event_data(event: dict[str, Any]) -> dict[str, Any]:
    verdict = event.get("verdict") or {}
    return {
        "event_id": event["id"],
        "camera": event["camera"],
        "labels": event.get("labels", []),
        "confirmed": event.get("confirmed"),
        "description": verdict.get("description"),
        "confidence": verdict.get("confidence"),
        "snapshot_path": event.get("snapshot_path"),
        "clip_path": event.get("clip_path"),
        "images": event.get("images", []),
        "capture": event.get("capture"),
        "start": event.get("start"),
        "end": event.get("end"),
    }
