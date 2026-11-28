"""Read deployment-local paths; every mutable data path stays off Git."""
import json
import os
from pathlib import Path


def load(path):
    d = json.loads(Path(path).read_text())
    keys = {"source", "serving", "state", "model_dir", "ollama", "node"}
    if set(d) != keys:
        raise ValueError("SUMMARY_SETTINGS_KEY_MISMATCH")
    out = {}
    for key, value in d.items():
        p = Path(value)
        if not p.is_absolute():
            raise ValueError("SUMMARY_SETTINGS_PATH_NOT_ABSOLUTE")
        out[key] = p
    return out


def current(code_dir):
    return load(os.environ.get("OPENWIKI_SUMMARY_SETTINGS",
                               code_dir / "settings.local.json"))
