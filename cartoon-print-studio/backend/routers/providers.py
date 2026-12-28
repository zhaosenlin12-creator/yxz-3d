"""供应商配置路由（keys / catalog / pick / chain / preset）。

P2 从 server.py 拆出：路径与行为不变。本模块只依赖 keys_store、
provider_health、provider_catalog、provider_config，不依赖 server 的全局状态。
"""
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import keys_store
import provider_catalog
import provider_config
import provider_health

router = APIRouter()


# --- Provider keys (self-service) ------------------------------------------
# The packaged build ships without any key: the operator configures their own
# in the settings page, which writes this file.  The frontend never receives a
# secret -- only masked hints -- so a build cannot leak keys the way the old
# VITE_LOCAL_PROVIDER_BOOTSTRAP_B64 bundle did.

class ProviderKeysReq(BaseModel):
    """label -> value; an empty value clears that key."""
    entries: Dict[str, str] = Field(default_factory=dict)
    encrypt: Optional[bool] = None


class ProviderPickReq(BaseModel):
    """One capability -> the provider (and optionally the model) to use."""
    capability: str
    provider: str
    model: str = ""
    # 自定义地址（可选）：填了就覆盖目录里的默认 baseUrl，空 = 用默认。
    base_url: str = ""


class ProviderPresetReq(BaseModel):
    preset: str


@router.get("/api/providers/keys")
def provider_keys_status():
    """Which providers are configured, masked. Never returns a full key."""
    return keys_store.status()


@router.get("/api/providers/catalog")
def provider_catalog_endpoint():
    """The pick-list for the settings page: capabilities, base URLs, models.

    Grouped by what the model can do (对话/看图/生图/3D/语音), so the visitor
    only chooses; every field is pre-filled and editable in the UI because a
    provider can move its endpoint without telling anyone.
    """
    return provider_catalog.catalog()


@router.post("/api/providers/keys")
def provider_keys_save(req: ProviderKeysReq):
    """Save keys and hot-reload them; no backend restart needed."""
    try:
        keys_store.save(req.entries, encrypt=req.encrypt)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    reloaded = keys_store.reload_all()
    return {"reloaded": reloaded, **keys_store.status()}


@router.get("/api/providers/health")
def provider_keys_health():
    """Circuit-breaker state per provider, so the UI can explain a fallback."""
    return {
        "providers": provider_health.known_providers(),
        "state": provider_health.snapshot(),
    }


# --- Which provider runs which capability -----------------------------------
# The settings page writes these; the request path reads them.  Validation
# happens here so a wrong choice fails at save time with a readable message,
# not later as a 404 from somebody else's API.

@router.get("/api/providers/config")
def provider_config_get():
    """Current choices, each resolved to its base URL and model."""
    return {
        **provider_config.current(),
        "presets": provider_config.presets(),
        "capabilities": list(provider_config.CAPABILITIES),
    }


@router.get("/api/providers/chat-runtime")
def provider_chat_runtime():
    """对话通道的运行配置（含明文密钥），给渲染进程直接调模型用。

    /api/providers/keys 对外永远只返回掩码；但浏览器侧的对话（AIRI provider
    store）是直连供应商的，需要原始 key。这个接口只在本机 127.0.0.1 上提供服务，
    且开启 token 鉴权时同样受 /api/* 中间件保护。
    """
    cfg = provider_config.current()
    resolved = (cfg.get("resolved") or {}).get("chat")
    if not resolved or resolved.get("missing"):
        return {"ready": False, "reason": "还没有选择对话模型"}
    provider_id = str(resolved.get("provider") or "")
    provider = provider_catalog.get(provider_id) or {}
    label = str(provider.get("keyLabel") or "")
    api_key = keys_store.first_value_for_label(label) if label else ""
    model = str(resolved.get("model") or "")
    return {
        "ready": bool(model) and (not label or bool(api_key)),
        "providerId": provider_id,
        "providerName": str(resolved.get("providerName") or provider.get("name") or provider_id),
        "baseUrl": str(resolved.get("baseUrl") or ""),
        "model": model,
        "apiKey": api_key,
        "keyLabel": label,
        "keyPresent": bool(api_key),
    }


@router.post("/api/providers/pick")
def provider_config_pick(req: ProviderPickReq):
    try:
        return provider_config.set_pick(req.capability, req.provider, req.model, req.base_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/api/providers/pick/{capability}")
def provider_config_clear(capability: str):
    try:
        return provider_config.clear_pick(capability)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class ProviderPresetSaveReq(BaseModel):
    name: str = ""


class ProviderChainReq(BaseModel):
    """一个能力的兜底顺序（主通道失败 → 下一家）。"""
    capability: str
    providers: List[str] = []


@router.post("/api/providers/chain")
def provider_config_set_chain(req: ProviderChainReq):
    try:
        provider_config.set_chain(req.capability, req.providers)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return provider_config.current()


@router.post("/api/providers/preset/save")
def provider_config_save_preset(req: ProviderPresetSaveReq):
    """把当前选择存成自己的预设，和内置预设一起出现在列表里。"""
    try:
        provider_config.save_preset(req.name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return provider_config.current()


@router.post("/api/providers/preset")
def provider_config_apply_preset(req: ProviderPresetReq):
    """One click on a recommended setup."""
    try:
        provider_config.apply_preset(req.preset)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        **provider_config.current(),
        "presets": provider_config.presets(),
        "capabilities": list(provider_config.CAPABILITIES),
        "keys": keys_store.status(),
    }
