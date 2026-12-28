"""Which provider each capability should use, and how to call it.

``keys_store`` answers "do we have a key".  This module answers "which provider
did the visitor choose, with which model" -- the part the settings page writes
and the request path reads.

Kept separate for one reason: keys are secrets and must never be logged, while
these choices are ordinary settings that are fine to show, diff and reset.  They
also have different lifetimes -- rotating a key must not reset the model choice,
and switching model must not touch the key file.

Stored next to the key file as ``providers.json``:

    {"version": 1, "preset": "cheapest",
     "picks": {"chat": {"provider": "deepseek", "model": "deepseek-chat",
                        "baseUrl": "https://api.deepseek.com/"}}}

Nothing here guesses.  Every pick is validated against ``provider_catalog`` so a
typo (or a provider that cannot do that capability) is rejected at write time
instead of failing later with a confusing 404 from someone else's API.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, List, Optional

import provider_catalog

_LOCK = threading.RLock()
_FILE_NAME = "providers.json"

#: Capabilities a visitor can choose a provider for, in menu order.
CAPABILITIES = ("chat", "vision", "image", "3d", "tts", "asr")


def _data_dir() -> str:
    """Same directory as the key file, resolved the same way."""
    import keys_store

    directory = os.path.dirname(os.path.abspath(keys_store.keys_path()))
    if os.path.isdir(directory):
        return directory
    return os.getcwd()


def config_path() -> str:
    return os.path.join(_data_dir(), _FILE_NAME)


def _empty() -> Dict[str, Any]:
    return {"version": 1, "preset": "", "picks": {}, "customPresets": [], "chains": {}}


def _read() -> Dict[str, Any]:
    path = config_path()
    if not os.path.isfile(path):
        return _empty()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    picks = data.get("picks")
    if not isinstance(picks, dict):
        picks = {}
    custom = data.get("customPresets")
    if not isinstance(custom, list):
        custom = []
    return {
        "version": int(data.get("version") or 1),
        "preset": str(data.get("preset") or ""),
        "picks": {str(k): v for k, v in picks.items() if isinstance(v, dict)},
        "customPresets": [item for item in custom if isinstance(item, dict)],
        "chains": data.get("chains") if isinstance(data.get("chains"), dict) else {},
    }


def _write(data: Dict[str, Any]) -> None:
    path = config_path()
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, path)


def _clean_base_url(raw: str) -> str:
    """自定义地址：只接受 http(s) 或空（空 = 用目录里的默认地址）。"""
    text = (raw or "").strip()
    if not text:
        return ""
    if not (text.startswith("http://") or text.startswith("https://")):
        raise ValueError("自定义 URL 必须以 http:// 或 https:// 开头")
    if len(text) > 300:
        raise ValueError("自定义 URL 过长")
    return text.rstrip("/") + "/"


def _validate(provider_id: str, capability: str, model: str = "", base_url: str = "") -> Dict[str, str]:
    provider = provider_catalog.get(provider_id)
    if provider is None:
        raise ValueError(f"未知的供应商：{provider_id}")
    capability_data = (provider.get("capabilities") or {}).get(capability)
    if capability_data is None:
        raise ValueError(f"{provider['name']} 不支持「{capability}」")
    models = [str(item) for item in capability_data.get("models") or []]
    chosen = (model or capability_data.get("default") or "").strip()
    if chosen and chosen not in models:
        raise ValueError(f"{provider['name']} 的「{capability}」没有 {chosen} 这个模型")
    custom = _clean_base_url(base_url)
    return {
        "provider": provider["id"],
        "model": chosen,
        "baseUrl": custom or str(capability_data.get("baseUrl") or ""),
    }


def current() -> Dict[str, Any]:
    """The saved picks plus what each of them resolves to right now."""
    with _LOCK:
        data = _read()
        resolved: Dict[str, Any] = {}
        for capability in CAPABILITIES:
            pick = data["picks"].get(capability)
            if not pick:
                continue
            provider = provider_catalog.get(str(pick.get("provider") or ""))
            if provider is None:
                # A catalogue edit removed it; report instead of crashing.
                resolved[capability] = {"provider": str(pick.get("provider") or ""), "missing": True}
                continue
            capability_data = (provider.get("capabilities") or {}).get(capability) or {}
            models = [str(item) for item in capability_data.get("models") or []]
            model = str(pick.get("model") or capability_data.get("default") or "")
            resolved[capability] = {
                "provider": provider["id"],
                "providerName": provider["name"],
                "status": provider.get("status"),
                "model": model,
                "modelAvailable": model in models if models else False,
                "baseUrl": str(pick.get("baseUrl") or capability_data.get("baseUrl") or ""),
                "models": models,
            }
        return {
            "preset": data["preset"],
            "picks": data["picks"],
            "resolved": resolved,
            "chains": data.get("chains") or {},
            "file": config_path(),
        }


def set_pick(capability: str, provider_id: str, model: str = "", base_url: str = "") -> Dict[str, Any]:
    if capability not in CAPABILITIES:
        raise ValueError(f"未知的能力：{capability}")
    validated = _validate(provider_id, capability, model, base_url)
    with _LOCK:
        data = _read()
        data["picks"][capability] = validated
        # A hand-made choice means the preset no longer describes the setup.
        data["preset"] = ""
        _write(data)
    return current()


def clear_pick(capability: str) -> Dict[str, Any]:
    if capability not in CAPABILITIES:
        raise ValueError(f"未知的能力：{capability}")
    with _LOCK:
        data = _read()
        data["picks"].pop(capability, None)
        data["preset"] = ""
        _write(data)
    return current()


def apply_preset(preset_id: str) -> Dict[str, Any]:
    """Apply a preset in one go -- this is what the "推荐" button calls."""
    preset = next((item for item in provider_catalog.presets() if item.get("id") == preset_id), None)
    if preset is None:
        raise ValueError(f"未知的预设：{preset_id}")

    picks: Dict[str, Dict[str, str]] = {}
    for capability, provider_id in (preset.get("picks") or {}).items():
        if capability not in CAPABILITIES:
            continue
        picks[capability] = _validate(str(provider_id), capability)

    with _LOCK:
        data = _empty()
        data["customPresets"] = _read().get("customPresets", [])
        data["preset"] = str(preset["id"])
        data["picks"] = picks
        _write(data)
    return current()


def pick_for(capability: str) -> Optional[Dict[str, str]]:
    """The provider/model/baseUrl to call for one capability, or None."""
    with _LOCK:
        pick = _read()["picks"].get(capability)
    if not pick:
        return None
    provider = provider_catalog.get(str(pick.get("provider") or ""))
    if provider is None:
        return None
    capability_data = (provider.get("capabilities") or {}).get(capability) or {}
    return {
        "provider": provider["id"],
        "model": str(pick.get("model") or capability_data.get("default") or ""),
        "baseUrl": str(pick.get("baseUrl") or capability_data.get("baseUrl") or ""),
        "status": str(provider.get("status") or ""),
        "keyLabel": str(provider.get("keyLabel") or ""),
    }


def presets() -> List[Dict[str, Any]]:
    """Presets annotated with whether they can run with the keys on this machine."""
    import keys_store

    status = keys_store.status()
    present = {item["label"].lower() for item in status["providers"] if item["present"]}
    no_key_needed = {
        str(provider.get("keyLabel") or "").lower()
        for provider in provider_catalog.providers()
        if not str(provider.get("keyLabel") or "").strip()
    }

    result = []
    for preset in provider_catalog.presets():
        missing: List[str] = []
        for capability, provider_id in (preset.get("picks") or {}).items():
            provider = provider_catalog.get(str(provider_id))
            if provider is None:
                continue
            label = str(provider.get("keyLabel") or "").strip()
            if not label or label.lower() in no_key_needed:
                continue
            if label.lower() not in present:
                missing.append(label)
        entry = dict(preset)
        entry["ready"] = not missing
        entry["missingKeys"] = sorted(set(missing))
        result.append(entry)
    # 用户自己保存的预设：和内置预设用同一套结构，前端不用区分。
    for preset in _read().get("customPresets", []):
        if not isinstance(preset, dict):
            continue
        entry = dict(preset)
        entry.setdefault("id", "custom")
        entry.setdefault("desc", "我自己保存的配置")
        entry["ready"] = True
        entry["missingKeys"] = []
        entry["custom"] = True
        result.append(entry)
    return result


def save_preset(name: str) -> Dict[str, Any]:
    """把当前的 picks 存成一个自己的预设（同名覆盖）。"""
    label = (name or "").strip()
    if not label:
        raise ValueError("预设需要名字")
    if len(label) > 30:
        raise ValueError("预设名字太长（最多 30 字）")
    with _LOCK:
        data = _read()
        custom = [item for item in data.get("customPresets", []) if isinstance(item, dict)]
        picks = {capability: provider_id for capability, provider_id in
                 ((cap, (pick or {}).get("provider")) for cap, pick in (data.get("picks") or {}).items())
                 if provider_id}
        if not picks:
            raise ValueError("还没有任何选择，先配一家再保存")
        preset_id = "custom-" + str(abs(hash(label)) % 100000)
        custom = [item for item in custom if item.get("name") != label]
        custom.append({"id": preset_id, "name": label, "desc": "我自己保存的配置", "picks": picks})
        data["customPresets"] = custom
        _write(data)
    return current()


# 每个能力可以配一条「兜底顺序」：主通道失败就按顺序换下一家。
# 目前出图（image）用得上：aixj / minimax / jojo 任选多家、排顺序。
CHAIN_PROVIDERS = {
    "image": ["minimax", "yingke", "aixj", "jojo"],
}


def set_chain(capability: str, providers: List[str]) -> Dict[str, Any]:
    if capability not in CHAIN_PROVIDERS:
        raise ValueError(f"这个能力不支持配置兜底顺序：{capability}")
    allowed = CHAIN_PROVIDERS[capability]
    cleaned: List[str] = []
    for item in providers or []:
        name = str(item or "").strip().lower()
        if name in allowed and name not in cleaned:
            cleaned.append(name)
    if not cleaned:
        raise ValueError("至少选一个通道")
    with _LOCK:
        data = _read()
        data.setdefault("chains", {})[capability] = cleaned
        _write(data)
    return current()


def chain_for(capability: str) -> List[str]:
    """配好的兜底顺序；没配返回空列表（调用方用自己的默认顺序）。"""
    with _LOCK:
        data = _read()
    chain = (data.get("chains") or {}).get(capability)
    return [str(item) for item in chain] if isinstance(chain, list) else []
