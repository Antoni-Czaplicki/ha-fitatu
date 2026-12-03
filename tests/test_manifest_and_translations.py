"""Static HACS & Hassfest metadata/translation checks."""

from __future__ import annotations

import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION_DIR = ROOT / "custom_components" / "fitatu"
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def _flatten_keys(obj: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in obj.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(_flatten_keys(value, path))
        else:
            out[path] = str(value)
    return out


def test_hacs_json_is_valid() -> None:
    data = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert data["name"] == "Fitatu"
    assert isinstance(data["homeassistant"], str)


def test_manifest_keys_match_hassfest_order() -> None:
    manifest = json.loads(
        (INTEGRATION_DIR / "manifest.json").read_text(encoding="utf-8")
    )
    keys = list(manifest.keys())
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])
    assert manifest["domain"] == "fitatu"
    assert manifest["config_flow"] is True
    assert manifest["requirements"] == []
    assert manifest["codeowners"]


def test_translations_match_strings() -> None:
    strings = _flatten_keys(
        json.loads((INTEGRATION_DIR / "strings.json").read_text(encoding="utf-8"))
    )
    for lang in ("en", "pl"):
        translated = _flatten_keys(
            json.loads(
                (INTEGRATION_DIR / "translations" / f"{lang}.json").read_text(
                    encoding="utf-8"
                )
            )
        )
        assert set(translated.keys()) == set(strings.keys())
        for key, text in strings.items():
            assert set(PLACEHOLDER_RE.findall(translated[key])) == set(
                PLACEHOLDER_RE.findall(text)
            ), f"Placeholder mismatch for {lang}:{key}"
