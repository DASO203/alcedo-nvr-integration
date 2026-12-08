"""Camera search: no logins before the user picked a camera (needs homeassistant, runs in CI)."""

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
# the camera platform pulls in numpy & co - only its stream source helper is used
if "homeassistant.components.camera" not in sys.modules:
    camera = types.ModuleType("homeassistant.components.camera")
    camera.async_get_stream_source = None
    sys.modules["homeassistant.components.camera"] = camera

from custom_components.alcedo_nvr import discovery as d  # noqa: E402

RTSP = "rtsp://admin:p%40ss@192.168.1.20:554/h264Preview_02_main"
RTMP = (
    "rtmp://192.168.1.21:1935/bcs/channel0_main.bcs?channel=0&stream=0&user=admin&password=geheim"
)


def test_login_from_stream_url():
    assert d.login_from_url(RTSP) == ("admin", "p@ss")
    assert d.login_from_url(RTMP) == ("admin", "geheim")
    assert d.login_from_url("rtsp://10.0.0.1/x") == ("", "")


def test_reolink_from_stream_source_only():
    cam = d.reolink_camera(RTSP)
    assert (cam["host"], cam["channel"], cam["password"]) == ("192.168.1.20", 1, "p@ss")
    assert cam["rtsp_sub"].endswith("/h264Preview_02_sub")
    rtmp = d.reolink_camera(RTMP)
    assert (rtmp["host"], rtmp["channel"], rtmp["username"]) == ("192.168.1.21", 0, "admin")
    assert d.reolink_camera("rtsp://10.0.0.1/stream1") is None


def test_offer_carries_no_login():
    cam = d._without_login(d.reolink_camera(RTSP))
    cand = d.Candidate("reolink:e:1", "Einfahrt", "reolink", "camera.einfahrt", cam)
    offer = cand.offer()
    assert offer == {
        "key": "reolink:e:1",
        "name": "Einfahrt",
        "origin": "reolink",
        "address": "rtsp://192.168.1.20:554/h264Preview_02_main",
        "type": "reolink",
    }
    assert "p@ss" not in repr(cam) and "p%40ss" not in repr(cam)
    assert cand.stream_id == "192.168.1.20:554/preview_02"


def test_login_entered_by_the_user():
    cam = d._without_login(d.classify_url("rtsp://u:pw@10.0.0.5:554/11"))
    assert d.needs_login(cam)
    full = d.with_login(cam, "admin", "a b@c")
    assert not d.needs_login(full)
    assert full["rtsp_main"] == "rtsp://admin:a%20b%40c@10.0.0.5:554/11"


def test_settings_keep_ring_modes():
    ring = {"type": "ring", "rtsp_main": "rtsp://r:8554/x_live", "record": "on_demand"}
    out = d.with_settings(
        ring, {"record": "events", "detect": "motion", "objects": ["person"], "capture": "auto"}
    )
    assert out["record"] == "on_demand" and "detect" not in out and out["objects"] == "person"
    other = d.with_settings({"type": "generic"}, {"record": "continuous", "capture": "images"})
    assert other["record"] == "continuous" and other["capture"] == "images"
