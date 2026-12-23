"""Paths, model capabilities, and API key lookup."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

ROOT = Path(os.environ.get("REMIGE_STUDIO_HOME") or Path(__file__).resolve().parent.parent)
LIBRARY = ROOT / "library"
IMAGES = LIBRARY / "images"
THUMBS = LIBRARY / "thumbs"
REFS = LIBRARY / "refs"
SETTINGS_FILE = LIBRARY / "settings.json"
STATIC = Path(__file__).resolve().parent / "static"

COMMON_RATIOS = ["1:1", "4:5", "3:4", "2:3", "9:16", "5:4", "4:3", "3:2", "16:9", "21:9"]
MAX_REFERENCES = 14
MAX_VARIATIONS = 8
ROLES = {"style": 3, "composition": 1, "product": 3}  # how many images each role can take
MAX_STYLE_IMAGES = 20

# Prices are Google's listed USD rate per output image, checked December 2026.
MODELS = [
    {
        "id": "gemini-3.1-flash-image",
        "name": "Nano Banana 2",
        "hint": "Faster and cheaper. Good for exploring.",
        "style_refs": 6,
        "ratios": COMMON_RATIOS + ["1:4", "4:1", "1:8", "8:1"],
        "sizes": {"512": 0.045, "1K": 0.067, "2K": 0.101, "4K": 0.151},
    },
    {
        "id": "gemini-3-pro-image",
        "name": "Nano Banana Pro",
        "hint": "Best detail and lettering. Good for finals.",
        "style_refs": 3,  # Google's limit for style references on this model
        "ratios": COMMON_RATIOS,
        "sizes": {"1K": 0.134, "2K": 0.134, "4K": 0.24},
    },
]
MODELS_BY_ID = {m["id"]: m for m in MODELS}

DEFAULTS = {"model": MODELS[0]["id"], "aspect": "1:1", "size": "1K", "count": 4}
KEY_NAMES = ("GEMINI_API_KEY", "GOOGLE_API_KEY")

_lock = threading.Lock()


def ensure_dirs() -> None:
    for folder in (IMAGES, THUMBS, REFS):
        folder.mkdir(parents=True, exist_ok=True)


def _read() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _write(data: dict) -> None:
    ensure_dirs()
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    # Owner-only from the moment it exists, because it can hold the API key.
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, SETTINGS_FILE)


def get_defaults() -> dict:
    return {**DEFAULTS, **_read().get("defaults", {})}


def save_defaults(values: dict) -> None:
    with _lock:
        data = _read()
        data["defaults"] = {**DEFAULTS, **data.get("defaults", {}), **values}
        _write(data)


def save_key(key: str | None) -> None:
    """Store a key entered in the app, or forget it. Never touches .env."""
    with _lock:
        data = _read()
        if key:
            data["api_key"] = key
        else:
            data.pop("api_key", None)
        _write(data)


def parse_env(text: str) -> dict:
    values = {}
    for line in text.lstrip("\ufeff").splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip()
        if value[:1] in ("'", '"'):
            value = value[1:].split(value[0], 1)[0]
        else:
            value = value.split(" #", 1)[0].strip()
        values[name.strip()] = value
    return values


def _usable(value: str | None) -> bool:
    if not value:
        return False
    lowered = value.lower()
    return not (lowered.startswith(("your", "<", "paste", "xxx")) or "your_" in lowered or "your-" in lowered)


def find_key() -> tuple[str | None, str | None]:
    """Return (key, where it came from). Read fresh each time so .env edits apply at once.

    The project's .env beats shell variables: a stale key exported in a shell
    profile would otherwise silently win over the one set up for this project.
    """
    saved = _read().get("api_key")
    if _usable(saved):
        return saved, "settings"
    try:
        env_file = parse_env((ROOT / ".env").read_text("utf-8"))
    except (OSError, UnicodeDecodeError):
        env_file = {}
    for source, values in ((".env", env_file), ("environment", os.environ)):
        for name in KEY_NAMES:
            if _usable(values.get(name)):
                return values[name], source
    return None, None
