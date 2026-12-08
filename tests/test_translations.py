"""Consistency checks for translations and manifest (no Home Assistant needed)."""

from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).parents[1] / "custom_components" / "alcedo_nvr"


def _keys(data: dict, prefix: str = "") -> set[str]:
    out: set[str] = set()
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        out |= _keys(value, path) if isinstance(value, dict) else {path}
    return out


def test_translations_match_strings():
    strings = _keys(json.loads((BASE / "strings.json").read_text(encoding="utf-8")))
    for lang in ("en",):
        data = json.loads((BASE / "translations" / f"{lang}.json").read_text(encoding="utf-8"))
        assert _keys(data) == strings, lang


def test_no_html_in_strings():
    for file in [BASE / "strings.json", *(BASE / "translations").glob("*.json")]:
        text = file.read_text(encoding="utf-8")
        assert "<" not in text and ">" not in text, file.name


def test_manifest():
    manifest = json.loads((BASE / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["domain"] == "alcedo_nvr"
    assert list(manifest)[:2] == ["domain", "name"]
    assert list(manifest)[2:] == sorted(list(manifest)[2:])
    assert (BASE / "brand" / "icon.png").is_file()


def test_flow_steps_have_texts():
    """Every form / menu step of the flows has a title in strings.json."""
    import re

    strings = json.loads((BASE / "strings.json").read_text(encoding="utf-8"))
    source = "".join(
        (BASE / f).read_text(encoding="utf-8")
        for f in ("config_flow.py", "manual_flow.py", "take_over.py")
    )
    shared = {"manual_camera", "manual_search", "manual_stream", "manual_confirm"}
    for step in set(re.findall(r'step_id="([a-z_]+)"', source)):
        sections = [s for s in ("config", "options") if step in strings[s]["step"]]
        assert sections, step
        if step in shared:
            assert sections == ["config", "options"], step
    for section in ("config", "options"):
        for name, step in strings[section]["step"].items():
            for option in step.get("menu_options", {}):
                assert f"async_step_{option}" in source, (section, name, option)


def test_english_only():
    """The integration is English only - Home Assistant falls back to en.json."""
    assert sorted(p.name for p in (BASE / "translations").glob("*.json")) == ["en.json"]
