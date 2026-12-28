"""The single place that reads, writes and masks the provider API keys.

Before this module three parsers walked the same file with slightly different
rules (``llm_client.py``, ``api_image.py``, ``tripo_api.py``), so a key one of
them understood could be invisible to another, and nothing could be edited from
inside the app -- changing a key meant editing a text file and restarting the
backend.

This module is now the source of truth:

* :func:`load`   -> one bucket per provider, merged from environment + key file
* :func:`save`   -> surgical write back into the same file (comments survive)
* :func:`status` -> what the settings page shows (masked, never the value)

The file format is unchanged: ``label: value`` per line, ``#`` comments, and an
empty value counts as "not configured" so the shipped template stays valid.

Why keys live here and not in the browser: a key baked into the frontend bundle
can be read by anyone who opens the page (``local-provider-bootstrap.ts`` used
to do exactly that).  The 3D and image pipelines already run on this backend, so
the backend is the only place that needs the secret at all.
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

_LOCK = threading.RLock()

_LABEL_SPLIT_RE = re.compile(r"[:：]\s*")
_TSK_RE = re.compile(r"tsk_[A-Za-z0-9_-]{8,}")
_SKCP_RE = re.compile(r"sk-cp-[A-Za-z0-9_\-]{30,}")

# ---------------------------------------------------------------------------
# Where the file lives
# ---------------------------------------------------------------------------


def _install_root() -> str:
    return os.environ.get("CARTOON_ROOT") or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))
    )


def keys_path() -> str:
    """Resolve the key file: an existing file wins, then the writable default.

    Precedence:

    1. ``YXZ_KEYS_FILE``                  -- explicit, used by tests and support
    2. ``<CARTOON_DATA_DIR>/keys.txt``    -- the packaged app's home for it
    3. ``<install root>/keys.txt``        -- every existing machine today
    4. ``~/Desktop/key.txt``              -- the "put it somewhere obvious" era
    5. the writable default               -- data dir if set, else install root

    Steps 2 and 3 both check for existence on purpose: a deployment that keeps
    its keys next to the program (as every current install does) must not lose
    them just because ``CARTOON_DATA_DIR`` is set for its sessions.
    """
    explicit = os.environ.get("YXZ_KEYS_FILE", "").strip()
    if explicit:
        return explicit

    data_dir = os.environ.get("CARTOON_DATA_DIR", "").strip()
    if data_dir:
        candidate = os.path.join(data_dir, "keys.txt")
        if os.path.isfile(candidate):
            return candidate

    root = _install_root()
    primary = os.path.join(root, "keys.txt")
    if os.path.isfile(primary):
        return primary

    # ~/Desktop/key.txt was the "put it somewhere obvious" fallback.
    desktop = os.path.expanduser(r"~\Desktop\key.txt")
    if os.path.isfile(desktop):
        return desktop

    # Nothing exists yet: create it where the app is allowed to write.
    if data_dir:
        return os.path.join(data_dir, "keys.txt")
    return primary


def encrypted_path() -> str:
    return os.path.splitext(keys_path())[0] + ".dat"


# ---------------------------------------------------------------------------
# Provider catalogue -- what the settings page offers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    group: str  # 'chat' | 'image' | '3d'
    label: str
    hint: str
    #: Env var that also feeds this provider (checked before the file).
    env: str = ""
    #: Rendered next to the input so a wrong prefix is obvious before saving.
    prefix: str = ""


PROVIDER_SPECS: Tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id="minimax",
        name="MiniMax（对话 + 生图）",
        group="chat",
        label="minimax-key",
        hint="sk-cp- 开头的平台 key；对话和 MiniMax 生图共用",
        env="MINIMAX_API_KEY",
        prefix="sk-cp-",
    ),
    ProviderSpec(
        id="deepseek",
        name="DeepSeek（对话）",
        group="chat",
        label="deepseek-key",
        hint="sk- 开头；对话备选",
        env="DEEPSEEK_API_KEY",
        prefix="sk-",
    ),
    ProviderSpec(
        id="aixj-chat",
        name="AIXJ（对话 / 看图）",
        group="chat",
        label="aixj-key",
        hint="sk- 开头；用于理解上传的图片",
        env="AIXJ_API_KEY",
        prefix="sk-",
    ),
    ProviderSpec(
        id="aixj-image",
        name="AIXJ（生图，首选）",
        group="image",
        label="aixj-image-key",
        hint="sk- 开头；gpt-image-2 出图",
        env="AIXJ_IMAGE_KEY",
        prefix="sk-",
    ),
    ProviderSpec(
        id="minimax-image",
        name="MiniMax（生图，备选）",
        group="image",
        label="minimax-image-key",
        hint="留空时自动复用 sk-cp- 的 MiniMax key",
        env="MINIMAX_IMAGE_KEY",
        prefix="sk-cp-",
    ),
    ProviderSpec(
        id="jojo",
        name="jojo（生图，兜底）",
        group="image",
        label="jojo-image-key",
        hint="sk- 开头；前两家都失败时才用",
        env="JOJO_IMAGE_KEY",
        prefix="sk-",
    ),
    ProviderSpec(
        id="tripo",
        name="Tripo3D（3D 建模）",
        group="3d",
        label="TRIPO",
        hint="tsk_ 开头；3D 生成主力，按次计费",
        env="TRIPO3D_KEY",
        prefix="tsk_",
    ),
    ProviderSpec(
        id="hunyuan-id",
        name="混元 3D · SecretId",
        group="3d",
        label="hunyuan3d-secret-id",
        hint="腾讯云 SecretId（3D 备选通道）",
        env="HUNYUAN3D_SECRET_ID",
    ),
    ProviderSpec(
        id="hunyuan-key",
        name="混元 3D · SecretKey",
        group="3d",
        label="hunyuan3d-secret-key",
        hint="腾讯云 SecretKey（3D 备选通道）",
        env="HUNYUAN3D_SECRET_KEY",
    ),
)

SPEC_BY_LABEL: Dict[str, ProviderSpec] = {spec.label.lower(): spec for spec in PROVIDER_SPECS}

_CORE_LABELS = frozenset(SPEC_BY_LABEL)

_TEMPLATE_HEADER = (
    "# ---- 由宜小智设置页写入 ----",
    "# label: value 格式；留空表示未配置。手工编辑同样有效。",
)


def catalog_specs() -> Tuple[ProviderSpec, ...]:
    """Providers the catalogue offers beyond the hand-integrated ones.

    A provider that only speaks the OpenAI wire format still needs somewhere to
    keep its key, and the visitor must be able to type it.  Deriving the spec
    from ``provider_catalog.json`` keeps the two in step: adding a provider to
    the catalogue makes its key label writable without touching this module.
    """
    try:
        import provider_catalog
    except Exception:
        return ()

    derived = []
    for provider in provider_catalog.providers():
        label = str(provider.get("keyLabel") or "").strip()
        if not label or label.lower() in _CORE_LABELS:
            continue
        capabilities = provider.get("capabilities") or {}
        group = next(iter(capabilities), "chat")
        derived.append(ProviderSpec(
            id=str(provider.get("id") or label),
            name=str(provider.get("name") or label),
            group=str(group),
            label=label,
            hint=str(provider.get("keyHelp") or provider.get("note") or ""),
            prefix=str(provider.get("keyPrefix") or ""),
        ))
    return tuple(derived)


def all_specs() -> Tuple[ProviderSpec, ...]:
    return tuple(PROVIDER_SPECS) + catalog_specs()


def spec_by_label() -> Dict[str, ProviderSpec]:
    merged = dict(SPEC_BY_LABEL)
    for spec in catalog_specs():
        merged.setdefault(spec.label.lower(), spec)
    return merged


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


@dataclass
class KeyBuckets:
    """Keys grouped by what they are allowed to unlock.

    The split matters: an image key sent to a chat endpoint only ever produces
    a 401, and a chat key sent to the image endpoint wastes a paid call.
    """

    chat_minimax: List[str] = field(default_factory=list)
    chat_deepseek: List[str] = field(default_factory=list)
    chat_aixj: List[str] = field(default_factory=list)
    image_aixj: List[str] = field(default_factory=list)
    image_minimax: List[str] = field(default_factory=list)
    image_jojo: List[str] = field(default_factory=list)
    tripo: List[str] = field(default_factory=list)
    hunyuan_id: str = ""
    hunyuan_secret: str = ""
    #: exact label -> values, for catalogue providers without a dedicated set
    by_label: Dict[str, List[str]] = field(default_factory=dict)
    #: provider id -> 'file' | 'env' | 'encrypted' | 'codex'
    sources: Dict[str, str] = field(default_factory=dict)

    def chat_total(self) -> int:
        return len(self.chat_minimax) + len(self.chat_deepseek) + len(self.chat_aixj)

    def image_total(self) -> int:
        return len(self.image_aixj) + len(self.image_minimax) + len(self.image_jojo)

    def tripo_total(self) -> int:
        return len(self.tripo)


def _add(bucket: List[str], value: str) -> None:
    if value and value not in bucket:
        bucket.append(value)


def _unquote(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1].strip()
    return text


def parse_lines(lines: List[str], buckets: Optional[KeyBuckets] = None) -> KeyBuckets:
    """Classify ``label: value`` lines into buckets (pure, so it is testable)."""
    result = buckets if buckets is not None else KeyBuckets()
    known = spec_by_label()

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        parts = _LABEL_SPLIT_RE.split(line, 1)
        if len(parts) != 2:
            # A bare key with no label: only the prefixes that can be placed safely.
            if line.startswith("sk-cp-"):
                _add(result.chat_minimax, line)
                _add(result.image_minimax, line)
            elif line.startswith("sk-f"):
                _add(result.chat_deepseek, line)
            continue

        label, value = parts[0].strip().lower(), _unquote(parts[1])
        if not value:
            continue

        if label in ("hunyuan3d-secret-id", "hunyuan-id"):
            result.hunyuan_id = value
            result.sources["hunyuan-id"] = "file"
            continue
        if label in ("hunyuan3d-secret-key", "hunyuan-key"):
            result.hunyuan_secret = value
            result.sources["hunyuan-key"] = "file"
            continue
        if "tripo" in label:
            # The Tripo line carries a human description around the token, so
            # the token is matched by shape rather than taken as the value.
            tokens = _TSK_RE.findall(line)
            if not tokens and value.startswith("tsk_"):
                tokens = [value]
            for token in tokens:
                _add(result.tripo, token)
                result.sources["tripo"] = "file"
            continue

        # A catalogue provider with no dedicated bucket still needs its key
        # kept (and its own format -- not every provider uses `sk-`).
        if label not in _CORE_LABELS and label in known:
            # A single encrypted field may hold a pool of image-only keys.
            values = re.split(r"[,，\s]+", value) if label == "yingke-image-key" else [value]
            for item in values:
                if item:
                    _add(result.by_label.setdefault(label, []), item)
            result.sources[known[label].id] = "file"
            continue

        # Everything below is a `sk-…` secret.  A line such as
        # `aixj-site: https://…` or `username: …` lives in the same file and
        # must never be mistaken for a key, so the prefix is checked here
        # rather than trusted from the label.
        if not value.startswith("sk-"):
            continue

        if "image" in label or "生图" in label:
            # Image keys must never reach a chat endpoint.
            if "aixj" in label:
                _add(result.image_aixj, value)
                result.sources["aixj-image"] = "file"
            elif "jojo" in label:
                _add(result.image_jojo, value)
                result.sources["jojo"] = "file"
            elif "minimax" in label:
                _add(result.image_minimax, value)
                result.sources["minimax-image"] = "file"
            continue

        if "deepseek" in label:
            _add(result.chat_deepseek, value)
            result.sources["deepseek"] = "file"
        elif "aixj" in label:
            _add(result.chat_aixj, value)
            result.sources["aixj-chat"] = "file"
        elif "minimax" in label:
            _add(result.chat_minimax, value)
            result.sources["minimax"] = "file"
        elif value.startswith("sk-cp-"):
            _add(result.chat_minimax, value)
            result.sources["minimax"] = "file"

    # A MiniMax platform key works on both the chat and the image API, which is
    # why the old image parser re-scanned the whole file for the pattern.  Keep
    # that behaviour, in one explicit pass instead of two hidden ones.
    for line in lines:
        for token in _SKCP_RE.findall(line):
            _add(result.image_minimax, token)

    # Tripo tokens are matched by shape anywhere in the file, with a
    # `tripo`-labelled line taking the first slot (it is the primary key).
    labelled: List[str] = []
    for line in lines:
        if "tripo" in line.lower():
            for token in _TSK_RE.findall(line):
                _add(labelled, token)
    for line in lines:
        for token in _TSK_RE.findall(line):
            _add(labelled, token)
    for token in labelled:
        _add(result.tripo, token)
    if result.tripo:
        result.sources.setdefault("tripo", "file")

    return result


def parse_text(text: str) -> KeyBuckets:
    return parse_lines(text.splitlines())


def _codex_env_keys() -> Tuple[List[str], List[str]]:
    """Pick up the aixj keys the desktop tooling keeps outside the project.

    Read-only safety net: the copy in the key file can be rotated on the
    provider side and go stale (it then answers 401), while this file is
    maintained by the tooling.
    """
    path = os.path.expanduser(r"~\.codex\secrets\aixj.env")
    chat: List[str] = []
    image: List[str] = []
    if not os.path.isfile(path):
        return chat, image
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return chat, image
    for line in lines:
        name, _, value = line.strip().partition("=")
        key = value.strip()
        if not key.startswith("sk-"):
            continue
        if name.strip() in ("AIXJ_API_KEY", "AIXJ_KEY"):
            _add(chat, key)
        elif name.strip() == "AIXJ_IMAGE_API_KEY":
            _add(image, key)
    return chat, image


def _apply_env(buckets: KeyBuckets) -> None:
    for spec in PROVIDER_SPECS:
        if not spec.env:
            continue
        value = os.environ.get(spec.env, "").strip()
        if not value:
            continue
        buckets.sources.setdefault(spec.id, "env")
        if spec.id == "minimax":
            _add(buckets.chat_minimax, value)
        elif spec.id == "deepseek":
            _add(buckets.chat_deepseek, value)
        elif spec.id == "aixj-chat":
            _add(buckets.chat_aixj, value)
        elif spec.id == "aixj-image":
            _add(buckets.image_aixj, value)
        elif spec.id == "minimax-image":
            _add(buckets.image_minimax, value)
        elif spec.id == "jojo":
            _add(buckets.image_jojo, value)
        elif spec.id == "tripo":
            _add(buckets.tripo, value)
        elif spec.id == "hunyuan-id":
            buckets.hunyuan_id = buckets.hunyuan_id or value
        elif spec.id == "hunyuan-key":
            buckets.hunyuan_secret = buckets.hunyuan_secret or value


# ---------------------------------------------------------------------------
# DPAPI (machine-bound encryption) -- optional, used for keys.dat
# ---------------------------------------------------------------------------

_DPAPI_DESCRIPTION = "YXZ provider keys"


def dpapi_available() -> bool:
    try:
        import win32crypt  # noqa: F401
    except Exception:
        return False
    return True


def _dpapi_protect(data: bytes) -> Optional[bytes]:
    try:
        import win32crypt
        return win32crypt.CryptProtectData(data, _DPAPI_DESCRIPTION, None, None, None, 0)
    except Exception:
        return None


def _dpapi_unprotect(data: bytes) -> Optional[bytes]:
    try:
        import win32crypt
        return win32crypt.CryptUnprotectData(data, None, None, None, 0)[1]
    except Exception:
        return None


def _load_encrypted() -> Dict[str, str]:
    path = encrypted_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "rb") as handle:
            blob = handle.read()
    except OSError:
        return {}
    raw = _dpapi_unprotect(blob)
    if raw is None:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v.strip()}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load() -> KeyBuckets:
    """Everything configured right now: environment first, then files."""
    with _LOCK:
        buckets = KeyBuckets()
        _apply_env(buckets)

        path = keys_path()
        lines: List[str] = []
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    lines = handle.read().splitlines()
            except OSError:
                lines = []
        parse_lines(lines, buckets)

        # An encrypted store, when present, wins over the plain values (those
        # are blanked on save).
        encrypted = _load_encrypted()
        if encrypted:
            merged = parse_lines([f"{label}: {value}" for label, value in encrypted.items()])
            _apply_env(merged)
            known_labels = spec_by_label()
            for label in encrypted:
                spec = known_labels.get(label.lower())
                if spec:
                    merged.sources[spec.id] = "encrypted"
            buckets = merged

        codex_chat, codex_image = _codex_env_keys()
        for key in codex_chat:
            if key not in buckets.chat_aixj:
                buckets.chat_aixj.append(key)
                buckets.sources.setdefault("aixj-chat", "codex")
        for key in codex_image:
            if key not in buckets.image_aixj:
                buckets.image_aixj.append(key)
                buckets.sources.setdefault("aixj-image", "codex")
        return buckets


def mask(value: str) -> str:
    """Enough to recognise a key, never enough to use it."""
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) <= 10:
        return "*" * len(text)
    return f"{text[:5]}…{text[-4:]}"


def _values_for(buckets: KeyBuckets, spec: ProviderSpec) -> List[str]:
    if spec.id == "hunyuan-id":
        return [buckets.hunyuan_id] if buckets.hunyuan_id else []
    if spec.id == "hunyuan-key":
        return [buckets.hunyuan_secret] if buckets.hunyuan_secret else []
    buckets_by_id = {
        "minimax": buckets.chat_minimax,
        "deepseek": buckets.chat_deepseek,
        "aixj-chat": buckets.chat_aixj,
        "aixj-image": buckets.image_aixj,
        "minimax-image": buckets.image_minimax,
        "jojo": buckets.image_jojo,
        "tripo": buckets.tripo,
    }
    if spec.id in buckets_by_id:
        return buckets_by_id[spec.id]
    return buckets.by_label.get(spec.label.lower(), [])


def first_value_for_label(label: str) -> str:
    """按标签取第一个明文密钥（仅供后端内部/本机鉴权接口使用）。

    对外展示用的 status() 永远只返回掩码；渲染进程的对话是浏览器直连供应商，
    需要原始 key，所以由 provider 路由里的 /api/providers/chat-runtime 调这里。
    """
    spec = spec_by_label().get((label or "").strip().lower())
    if spec is None:
        return ""
    values = _values_for(load(), spec)
    return values[0] if values else ""


def status() -> Dict[str, Any]:
    """What the settings page renders: presence + a masked hint, no secrets."""
    buckets = load()
    providers = []
    for spec in all_specs():
        values = _values_for(buckets, spec)
        providers.append({
            "id": spec.id,
            "name": spec.name,
            "group": spec.group,
            "label": spec.label,
            "hint": spec.hint,
            "prefix": spec.prefix,
            "count": len(values),
            "present": bool(values),
            "masked": mask(values[0]) if values else "",
            "source": buckets.sources.get(spec.id, ""),
        })

    return {
        "providers": providers,
        "file": keys_path(),
        "fileExists": os.path.isfile(keys_path()),
        "encrypted": os.path.isfile(encrypted_path()),
        "dpapi": dpapi_available(),
        "counts": {
            "chat": buckets.chat_total(),
            "image": buckets.image_total(),
            "tripo": buckets.tripo_total(),
        },
    }


def _write_lines(path: str, lines: List[str]) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


def default_encryption_enabled() -> bool:
    """默认是否 DPAPI 加密保存：Windows 上 DPAPI 可用即默认开；YXZ_KEYS_ENCRYPT=0 关。"""
    raw = (os.environ.get("YXZ_KEYS_ENCRYPT") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return dpapi_available()


def encrypt_existing_plaintext() -> Dict[str, Any]:
    """把明文 keys.txt 里已有的 key 迁到 DPAPI 加密库（幂等；迁移后明文行被清空）。

    返回值只用于日志/状态，不含任何密钥内容。
    """
    if not dpapi_available() or not default_encryption_enabled():
        return {"migrated": False, "reason": "dpapi unavailable or disabled"}
    if os.path.isfile(encrypted_path()):
        return {"migrated": False, "reason": "already encrypted"}
    path = keys_path()
    if not os.path.isfile(path):
        return {"migrated": False, "reason": "no plaintext key file"}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return {"migrated": False, "reason": "unreadable"}
    buckets = parse_lines(lines)
    entries: Dict[str, str] = {}
    for spec in all_specs():
        values = _values_for(buckets, spec)
        if values and values[0]:
            entries[spec.label] = ",".join(values) if spec.label == "yingke-image-key" else values[0]
    if not entries:
        return {"migrated": False, "reason": "nothing to migrate"}
    try:
        save(entries, encrypt=True)
    except Exception as exc:  # noqa: BLE001
        return {"migrated": False, "reason": str(exc)[:200]}
    return {"migrated": True, "count": len(entries)}


def save(entries: Dict[str, str], encrypt: Optional[bool] = None) -> Dict[str, Any]:
    """Write ``label -> value`` pairs, keeping the rest of the file intact.

    ``encrypt=None``（默认）在 Windows/DPAPI 可用时加密保存（keys.dat），
    明文 keys.txt 只保留标签；``encrypt=False`` 明确写明文（兼容/调试）。

    Unknown labels are rejected: this file is also the app's configuration, and
    a typo would otherwise silently add a line nothing reads.  An empty value
    clears the key while keeping the label, so the template keeps its shape.
    """
    cleaned: Dict[str, str] = {}
    known = spec_by_label()
    for raw_label, raw_value in entries.items():
        label = str(raw_label).strip()
        value = str(raw_value or "").strip()
        if not label or label.lower() not in known:
            raise ValueError(f"未知的密钥标签：{label}")
        if any(ch in value for ch in "\r\n"):
            raise ValueError("密钥不能包含换行")
        cleaned[known[label.lower()].label] = value

    if encrypt is None:
        encrypt = default_encryption_enabled()
    if encrypt and not dpapi_available():
        raise ValueError("当前系统不支持加密保存（DPAPI 不可用）")

    with _LOCK:
        path = keys_path()
        lines: List[str] = []
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    lines = handle.read().splitlines()
            except OSError:
                lines = []

        remaining = dict(cleaned)
        out: List[str] = []
        for line in lines:
            stripped = line.strip()
            target = None
            if stripped and not stripped.startswith("#"):
                parts = _LABEL_SPLIT_RE.split(stripped, 1)
                if len(parts) == 2:
                    target = known.get(parts[0].strip().lower())
            if target and target.label in remaining:
                value = remaining.pop(target.label)
                keep = "" if encrypt else value
                out.append(f"{target.label}:{(' ' + keep) if keep else ''}")
                continue
            out.append(line)

        if remaining:
            if not any(entry.strip() == _TEMPLATE_HEADER[0] for entry in out):
                out.append("")
                out.extend(_TEMPLATE_HEADER)
            for label, value in remaining.items():
                keep = "" if encrypt else value
                out.append(f"{label}:{(' ' + keep) if keep else ''}")

        _write_lines(path, out)

        if encrypt:
            stored = _load_encrypted()
            for label, value in cleaned.items():
                if value:
                    stored[label] = value
                else:
                    stored.pop(label, None)
            blob = _dpapi_protect(json.dumps(stored, ensure_ascii=False).encode("utf-8"))
            if blob is None:
                raise ValueError("加密保存失败")
            with open(encrypted_path(), "wb") as handle:
                handle.write(blob)
        elif os.path.isfile(encrypted_path()):
            # Plain writing replaces the encrypted store, otherwise the stale
            # encrypted values would keep winning on the next load.
            try:
                os.remove(encrypted_path())
            except OSError:
                pass

    return status()


def reload_all() -> Dict[str, Any]:
    """Push the current file contents into the modules that cache keys."""
    results: Dict[str, Any] = {}
    try:
        import llm_client
        results["llm"] = llm_client.reload_keys()
    except Exception as exc:  # one broken module must not block the others
        results["llm"] = {"error": str(exc)}
    try:
        import api_image
        results["image"] = api_image.reload_keys()
    except Exception as exc:
        results["image"] = {"error": str(exc)}
    try:
        import tripo_api
        results["tripo"] = tripo_api.reload_keys()
    except Exception as exc:
        results["tripo"] = {"error": str(exc)}
    return results
