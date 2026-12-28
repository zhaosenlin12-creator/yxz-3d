"""The provider catalogue behind the settings page: what the visitor can pick.

Why this is data and not code: a base URL or a model name changes on the
provider's schedule, not ours.  Keeping it in ``provider_catalog.json`` means a
stale entry is a one-line edit (or a field in the UI), never a release.

``status`` is the honest part.  A provider listed as:

* ``integrated``      -- a code path in this backend really calls it today;
* ``openai-compatible`` -- it speaks the OpenAI wire format, so the generic
  adapter covers it for chat/vision;
* ``adapter-needed``  -- it is listed so the visitor knows it exists, but
  nothing here can call it yet.  The UI must say so instead of letting someone
  paste a key and then wonder why nothing happens.

Anything the visitor picks is stored by :mod:`keys_store`, which owns the file.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

_CATALOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "provider_catalog.json")

_STATUS_LABELS = {
    "integrated": "已接入",
    "openai-compatible": "OpenAI 兼容（对话/看图可直接用）",
    "adapter-needed": "待适配",
}

_cache: Dict[str, Any] = {"mtime": None, "data": None}


def _load_raw() -> Dict[str, Any]:
    """Read the JSON, re-reading only when the file changes (hot-editable)."""
    try:
        mtime = os.path.getmtime(_CATALOG_FILE)
    except OSError:
        return {"version": 0, "groups": [], "providers": [], "presets": []}

    if _cache["mtime"] == mtime and _cache["data"] is not None:
        return _cache["data"]

    try:
        with open(_CATALOG_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {"version": 0, "groups": [], "providers": [], "presets": []}

    if not isinstance(data, dict):
        return {"version": 0, "groups": [], "providers": [], "presets": []}

    _cache["mtime"] = mtime
    _cache["data"] = data
    return data


def groups() -> List[Dict[str, Any]]:
    return list(_load_raw().get("groups") or [])


def presets() -> List[Dict[str, Any]]:
    return list(_load_raw().get("presets") or [])


def providers() -> List[Dict[str, Any]]:
    return list(_load_raw().get("providers") or [])


def _decorate(provider: Dict[str, Any]) -> Dict[str, Any]:
    entry = dict(provider)
    status = str(entry.get("status") or "")
    entry["statusLabel"] = _STATUS_LABELS.get(status, status)
    entry["keyRequired"] = bool(entry.get("keyLabel"))
    capabilities = entry.get("capabilities") or {}
    # Flat list of the capability ids, so the UI can group without re-deriving.
    entry["capabilityIds"] = sorted(capabilities.keys())
    return entry


def catalog() -> Dict[str, Any]:
    """The whole catalogue, decorated for the settings page."""
    raw = _load_raw()
    return {
        "version": raw.get("version", 0),
        "updatedAt": raw.get("updatedAt", ""),
        "groups": groups(),
        "providers": [_decorate(item) for item in providers()],
        "presets": presets(),
    }


def by_capability() -> Dict[str, List[Dict[str, Any]]]:
    """Same data turned around: capability id -> providers that offer it."""
    result: Dict[str, List[Dict[str, Any]]] = {}
    for group in groups():
        result.setdefault(str(group.get("id")), [])
    for provider in providers():
        entry = _decorate(provider)
        for capability_id in entry["capabilityIds"]:
            result.setdefault(capability_id, []).append(entry)
    return result


def get(provider_id: str) -> Optional[Dict[str, Any]]:
    for provider in providers():
        if provider.get("id") == provider_id:
            return _decorate(provider)
    return None


def key_labels() -> List[str]:
    """Every key label the catalogue introduces (used for validation/help)."""
    labels = []
    for provider in providers():
        label = str(provider.get("keyLabel") or "").strip()
        if label and label not in labels:
            labels.append(label)
    return labels
