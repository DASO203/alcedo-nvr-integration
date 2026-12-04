"""Camera entities.

Snapshots come from the app. The live stream normally comes straight from the
camera (RTSP). Cameras with privacy masks are different: the raw stream would
show what the masks hide, so Home Assistant then gets the masked MJPEG live
view of the app instead.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aiohttp import web

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_aiohttp_proxy_stream
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import AlcedoError
from .coordinator import AlcedoCoordinator
from .entity import AlcedoEntity

if TYPE_CHECKING:
    from . import AlcedoConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: AlcedoConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        AlcedoCamera(coordinator, cam["id"]) for cam in coordinator.data["info"]["cameras"]
    )


class AlcedoCamera(AlcedoEntity, Camera):
    _attr_name = None  # use the device name

    def __init__(self, coordinator: AlcedoCoordinator, camera_id: str) -> None:
        AlcedoEntity.__init__(self, coordinator, "camera", camera_id)
        Camera.__init__(self)
        self._stream_url: str | None = None
        self._last_image: bytes | None = None

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        try:
            image = await self.coordinator.client.camera_snapshot(self.camera_id or "")
        except AlcedoError:
            # keep showing the last picture: an error makes the dashboard card
            # switch to its placeholder until the next refresh (flicker)
            return self._last_image
        if isinstance(image, bytes) and image[:2] == b"\xff\xd8":
            self._last_image = image
        return image

    @property
    def masked(self) -> bool:
        """The camera has privacy masks: never hand out the raw stream."""
        return bool(self.cam.get("masks"))

    @property
    def supported_features(self) -> CameraEntityFeature:
        return CameraEntityFeature(0) if self.masked else CameraEntityFeature.STREAM

    async def stream_source(self) -> str | None:
        if self.masked:
            return None
        if self._stream_url is None:
            try:
                urls = await self.coordinator.client.camera_stream(self.camera_id or "")
            except AlcedoError:
                return None
            self._stream_url = urls.get("main")
        return self._stream_url

    async def handle_async_mjpeg_stream(self, request: web.Request) -> web.StreamResponse | None:
        """Masked cameras: proxy the app's masked MJPEG live view."""
        if not self.masked:
            return await super().handle_async_mjpeg_stream(request)
        try:
            resp = await self.coordinator.client.open_path(
                f"cameras/{self.camera_id}/live.mjpeg", {"width": 1280}
            )
        except AlcedoError:
            return None
        try:
            return await async_aiohttp_proxy_stream(
                self.hass, request, resp.content, resp.headers.get("Content-Type")
            )
        finally:
            resp.release()

    @property
    def is_recording(self) -> bool:
        return bool(self.cam.get("recording"))

    @property
    def motion_detection_enabled(self) -> bool:
        return bool(self.cam.get("detection", True))
