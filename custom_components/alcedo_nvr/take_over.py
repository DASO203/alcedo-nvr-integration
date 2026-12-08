"""Hand picked Home Assistant cameras to the Alcedo app (shared by setup and Configure).

The camera search keeps no logins. Only here - after the user picked the
cameras - their stream sources are read again (login included) and passed to
the app. A Reolink or INSTAR camera whose stream carries no login gets a
"camera_login" step, so the user types it in.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import FlowHandler
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import AlcedoClient, AlcedoError
from .discovery import Candidate, async_resolve, needs_login, with_login, with_settings


class TakeOverSteps(FlowHandler):
    """Mixin: resolve the picked cameras, ask missing logins, add them to the app.

    The flow class provides :meth:`_taken_over` and :meth:`_take_over_failed`.
    """

    _take_client: AlcedoClient | None = None
    _take_ready: list[dict[str, Any]]
    _take_login: list[dict[str, Any]]
    _take_error: str | None = None

    async def _taken_over(self, names: list[str]) -> ConfigFlowResult:
        raise NotImplementedError

    async def _take_over_failed(self) -> ConfigFlowResult:
        """Show the form again; :meth:`_take_over_error` returns the error once."""
        raise NotImplementedError

    def _take_over_error(self) -> dict[str, str]:
        error, self._take_error = self._take_error, None
        return {"base": error} if error else {}

    async def _take_over(
        self, client: AlcedoClient, cands: list[Candidate], user_input: dict[str, Any]
    ) -> ConfigFlowResult:
        ready: list[dict[str, Any]] = []
        login: list[dict[str, Any]] = []
        for cand in cands:
            cam = await async_resolve(self.hass, cand)
            if cam is None:
                continue  # stream gone in the meantime
            cam = with_settings(cam, user_input)
            (login if needs_login(cam) else ready).append(cam)
        if cands and not ready and not login:
            self._take_error = "camera_gone"
            return await self._take_over_failed()
        self._take_client, self._take_ready, self._take_login = client, ready, login
        return await self.async_step_camera_login()

    async def async_step_camera_login(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The stream of this camera carries no login: ask for it."""
        if user_input is not None and self._take_login:
            cam = self._take_login.pop(0)
            self._take_ready.append(
                with_login(cam, user_input.get(CONF_USERNAME, ""), user_input[CONF_PASSWORD])
            )
        if self._take_login:
            cam = self._take_login[0]
            return self.async_show_form(
                step_id="camera_login",
                data_schema=vol.Schema(
                    {
                        vol.Required(
                            CONF_USERNAME, default=cam.get("username") or "admin"
                        ): TextSelector(),
                        vol.Required(CONF_PASSWORD): TextSelector(
                            TextSelectorConfig(type=TextSelectorType.PASSWORD)
                        ),
                    }
                ),
                description_placeholders={"name": cam["name"], "address": cam.get("host", "")},
            )
        if self._take_ready and self._take_client is not None:
            try:
                await self._take_client.add_cameras(self._take_ready)
            except AlcedoError:
                self._take_error = "add_failed"
                return await self._take_over_failed()
        return await self._taken_over([c["name"] for c in self._take_ready])
