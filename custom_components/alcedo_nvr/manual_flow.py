"""Guided "add a camera manually" steps (shared by setup and Configure).

The user only enters a name, the address and the login. The Alcedo app then
recognises the camera itself (Reolink, INSTAR or any RTSP camera), so nobody
has to pick a camera type or look up stream paths. Only if nothing is found
the guide asks for the stream address, with examples.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import urlsplit

import voluptuous as vol

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_NAME, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowHandler
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import AlcedoClient, AlcedoError, AlcedoNotSupported
from .const import AUTO

CONF_ADDRESS = "address"
CONF_STREAM = "stream_url"
CONF_CHANNELS = "channels"
CONF_RECORD = "record"
CONF_DETECT = "detect"
CONF_OBJECTS = "objects"
CONF_CAPTURE = "capture"

_PREVIEW = re.compile(r"(?i)(Preview_)(\d{2})(_)")

_TEXT = {
    "de": {
        "reolink": "Reolink",
        "instar": "INSTAR",
        "generic": "RTSP-Kamera",
        "rtsp_unavailable": (
            "\n\n⚠️ Die Kamera antwortet, liefert aber noch kein Video. Bitte in der "
            "Kamera (bzw. Reolink-App) unter Netzwerk → Server-Einstellungen **RTSP** "
            "aktivieren. Du kannst die Kamera trotzdem jetzt hinzufügen."
        ),
        "channel": "Kanal",
        "none": "noch keine Kamera",
    },
    "en": {
        "reolink": "Reolink",
        "instar": "INSTAR",
        "generic": "RTSP camera",
        "rtsp_unavailable": (
            "\n\n⚠️ The camera answers but does not deliver video yet. Please enable "
            "**RTSP** in the camera (or Reolink app) under network → server settings. "
            "You can still add the camera now."
        ),
        "channel": "Channel",
        "none": "no camera yet",
    },
}


def _text(hass: HomeAssistant, key: str) -> str:
    lang = "de" if (hass.config.language or "").startswith("de") else "en"
    return _TEXT[lang].get(key, key)


def _display_address(address: str) -> str:
    """Address without login (for the dialogs)."""
    if "://" not in address:
        return address
    parts = urlsplit(address)
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}{parts.path}"


def channel_payloads(
    camera: dict[str, Any], name: str, channels: list[int], label: str
) -> list[dict[str, Any]]:
    """One app camera per selected channel of a (Reolink) recorder."""
    if len(channels) <= 1:
        channel = channels[0] if channels else 0
        return [_for_channel(camera, name, channel)]
    return [_for_channel(camera, f"{name} {label} {ch + 1}", ch) for ch in channels]


def _for_channel(camera: dict[str, Any], name: str, channel: int) -> dict[str, Any]:
    cam = {**camera, "name": name}
    if cam.get("type") == "reolink":
        cam["channel"] = channel
        for key in ("rtsp_main", "rtsp_sub"):
            if cam.get(key):
                cam[key] = _PREVIEW.sub(lambda m: f"{m[1]}{channel + 1:02d}{m[3]}", cam[key])
    return cam


def _password() -> TextSelector:
    return TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class ManualCameraSteps(FlowHandler):
    """Mixin with the manual camera steps.

    The flow class provides :meth:`_alcedo_client`, :meth:`_manual_finished`
    and the camera settings schema via :meth:`_camera_settings`.
    """

    _manual: dict[str, Any] | None = None
    _manual_error: str | None = None
    _probe_task: asyncio.Task[dict[str, Any]] | None = None
    _probe_result: dict[str, Any] | None = None
    _manual_added: list[str] | None = None

    # -- provided by the flow class -------------------------------------------------

    def _alcedo_client(self) -> AlcedoClient:
        raise NotImplementedError

    def _camera_settings(self) -> dict[Any, Any]:
        raise NotImplementedError

    async def _manual_finished(self) -> ConfigFlowResult:
        raise NotImplementedError

    # -- 1: name, address, login ----------------------------------------------------

    async def async_step_manual_camera(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for name, address and login."""
        if user_input is not None:
            self._manual = {**user_input, CONF_NAME: user_input[CONF_NAME].strip()}
            return await self.async_step_manual_search()
        errors = {"base": self._manual_error} if self._manual_error else {}
        self._manual_error = None
        return self.async_show_form(
            step_id="manual_camera",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_NAME): TextSelector(),
                        vol.Required(CONF_ADDRESS): TextSelector(),
                        vol.Optional(CONF_USERNAME): TextSelector(),
                        vol.Optional(CONF_PASSWORD): _password(),
                    }
                ),
                {k: v for k, v in (self._manual or {}).items() if k != CONF_PASSWORD},
            ),
            errors=errors,
        )

    # -- 2: let the app recognise the camera ---------------------------------------

    async def _probe(self) -> dict[str, Any]:
        data = self._manual or {}
        return await self._alcedo_client().probe_camera(
            data[CONF_ADDRESS].strip(),
            str(data.get(CONF_USERNAME) or "").strip(),
            str(data.get(CONF_PASSWORD) or ""),
        )

    async def async_step_manual_search(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show a progress spinner while the app looks at the camera."""
        if self._probe_task is None:
            self._probe_task = self.hass.async_create_task(self._probe())
        if not self._probe_task.done():
            return self.async_show_progress(
                step_id="manual_search",
                progress_action="probe",
                progress_task=self._probe_task,
                description_placeholders={
                    "address": _display_address((self._manual or {}).get(CONF_ADDRESS, ""))
                },
            )
        task, self._probe_task = self._probe_task, None
        try:
            result = task.result()
        except AlcedoNotSupported:
            self._manual_error = "app_update_required"
            return self.async_show_progress_done(next_step_id="manual_camera")
        except AlcedoError as err:
            # 400 = the app rejected the address itself
            self._manual_error = "invalid_address" if "address" in str(err) else "cannot_connect"
            return self.async_show_progress_done(next_step_id="manual_camera")

        if result.get("ok"):
            self._probe_result = result
            return self.async_show_progress_done(next_step_id="manual_confirm")
        reason = result.get("reason")
        if reason == "not_detected":
            return self.async_show_progress_done(next_step_id="manual_stream")
        self._manual_error = (
            "invalid_camera_auth" if reason == "auth_failed" else "camera_unreachable"
        )
        return self.async_show_progress_done(next_step_id="manual_camera")

    # -- 2b: nothing recognised -> ask for the stream address ------------------------

    async def async_step_manual_stream(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The camera answers, but no known stream was found."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = user_input[CONF_STREAM].strip()
            if urlsplit(url).scheme.lower() in ("rtsp", "rtsps"):
                assert self._manual is not None
                self._manual[CONF_ADDRESS] = url
                return await self.async_step_manual_search()
            errors[CONF_STREAM] = "invalid_stream_url"
        return self.async_show_form(
            step_id="manual_stream",
            data_schema=vol.Schema({vol.Required(CONF_STREAM): TextSelector()}),
            description_placeholders={
                "address": _display_address((self._manual or {}).get(CONF_ADDRESS, ""))
            },
            errors=errors,
        )

    # -- 3: confirm, settings, add -------------------------------------------------

    async def async_step_manual_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show what was found and add it."""
        assert self._manual is not None and self._probe_result is not None
        result = self._probe_result
        channels = int(result.get("channels") or 1) if result.get("type") == "reolink" else 1
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = sorted(int(c) for c in user_input.get(CONF_CHANNELS, ["0"])) or [0]
            cams = channel_payloads(
                result["camera"],
                user_input.get(CONF_NAME, self._manual[CONF_NAME]).strip(),
                chosen,
                _text(self.hass, "channel"),
            )
            for cam in cams:
                if user_input.get(CONF_RECORD, AUTO) != AUTO:
                    cam["record"] = user_input[CONF_RECORD]
                if user_input.get(CONF_DETECT, AUTO) != AUTO:
                    cam["detect"] = user_input[CONF_DETECT]
                if user_input.get(CONF_CAPTURE):
                    cam["capture"] = user_input[CONF_CAPTURE]
                if user_input.get(CONF_OBJECTS):
                    cam["objects"] = ", ".join(user_input[CONF_OBJECTS])
            try:
                reply = await self._alcedo_client().add_cameras(cams)
            except AlcedoError:
                errors["base"] = "add_failed"
            else:
                self._manual_added = [*(self._manual_added or []), *reply.get("added", [])]
                self._manual = None
                self._probe_result = None
                return await self._manual_finished()

        schema: dict[Any, Any] = {
            vol.Required(CONF_NAME, default=self._manual[CONF_NAME]): TextSelector()
        }
        if channels > 1:
            label = _text(self.hass, "channel")
            schema[vol.Required(CONF_CHANNELS, default=[str(i) for i in range(channels)])] = (
                SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=str(i), label=f"{label} {i + 1}")
                            for i in range(channels)
                        ],
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                    )
                )
            )
        schema.update(self._camera_settings())
        kind = _text(self.hass, result.get("type", "generic"))
        model = result.get("model") or ""
        warning = result.get("warning") or ""
        return self.async_show_form(
            step_id="manual_confirm",
            data_schema=vol.Schema(schema),
            description_placeholders={
                "camera": f"{kind} {model}".strip() if model and model != kind else kind,
                "address": _display_address(self._manual[CONF_ADDRESS]),
                "channels": str(channels),
                "warning": _text(self.hass, warning) if warning else "",
            },
            errors=errors,
        )

    def _added_text(self) -> str:
        return ", ".join(self._manual_added or []) or _text(self.hass, "none")
