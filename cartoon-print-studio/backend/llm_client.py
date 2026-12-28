"""LLM adapter for Cartoon Print Studio.

Provides prompt rewriting / idea elaboration for the AI thinking pipeline.
- Primary:   MiniMax LLM (api.minimaxi.com, native v2 endpoint)
- Secondary: DeepSeek (api.deepseek.com, OpenAI-compatible)
- Fallback (always-on): rule-based prompt elaborator

Keys are read from <install>/keys.txt (or ~/Desktop/key.txt) and classified
by line label so a deepseek/aixj/jojo key is never sent to MiniMax:
  minimax-key / minimax-key-2 / sk-cp-...  -> MiniMax
  deepseek-key / deepseek api             -> DeepSeek
"""
from __future__ import annotations
import json, os, re, threading, time, urllib.request, urllib.error

import keys_store
from dataclasses import dataclass
from typing import List, Optional, Tuple

# MiniMax native v2 endpoint. NOTE: must be api.minimaxi.com — the .chat
# variant returns 2049 invalid api key for the same credentials.
MINIMAX_ENDPOINTS = ["https://api.minimaxi.com/v1/text/chatcompletion_v2"]
MINIMAX_API_KEYS = [os.environ.get("MINIMAX_API_KEY", "").strip()]

DEEPSEEK_ENDPOINTS = ["https://api.deepseek.com/chat/completions"]
DEEPSEEK_API_KEYS = [os.environ.get("DEEPSEEK_API_KEY", "").strip()]
DEEPSEEK_MODEL = "deepseek-chat"

# Per-key cooldown.  A MiniMax key whose Token Plan ran out answers 429 /
# 2056 every single time; without this map every chat request would pay
# that dead end again instead of going straight to the key that works.
_KEY_COOLDOWN: dict = {}
_QUOTA_COOLDOWN = 3600.0
_AUTH_COOLDOWN = 86400.0


def _key_usable(key: str) -> bool:
    until = _KEY_COOLDOWN.get(key, 0.0)
    return until <= time.time()


def _cool_down_key(key: str, seconds: float) -> None:
    _KEY_COOLDOWN[key] = time.time() + seconds


def _debug(message: str) -> None:
    """One-line trace of the provider chain, printed to the backend log."""
    print(f"[llm] {message}", flush=True)

# The MiniMax chat model that used to answer here was retired by the
# provider ("MiniMax-Text-01 is no longer available").  M3 is the model
# the chat app itself runs on, so the backend uses the same one.
MINIMAX_MODEL = "MiniMax-M3"

# Token budget for one chat completion.
#
# M3 is a reasoning model: it spends tokens thinking before it writes the
# answer, and those thinking tokens come out of the same budget.  With the
# old 2048 the model regularly hit the limit while still reasoning, the
# provider returned finish_reason=length with an empty body, and the whole
# request silently fell back to the local rule engine -- the user just saw
# "the model got dumber".  4096 leaves room for the reasoning plus four to
# six full prompts; MAX_TOKENS_CEILING is what a length-truncated answer is
# retried with.
DEFAULT_MAX_TOKENS = 4096
MAX_TOKENS_CEILING = 16384
DEEPSEEK_MAX_TOKENS = 2048

# AIXJ text models (gpt-5.x) are a second opinion for picture
# understanding when DeepSeek is unavailable.
AIXJ_LLM_ENDPOINTS = ["https://aixj.vip/v1/chat/completions"]
AIXJ_LLM_KEYS: List[str] = []
AIXJ_VISION_MODELS = ("gpt-5.4-mini", "gpt-5.2")

# Key loading lives in keys_store now: three modules used to walk the same file
# with slightly different rules, so a key could be visible to one of them and
# invisible to another.  reload_keys() is the only way in, and it is safe to
# call while requests are in flight.
_KEYS_LOCK = threading.Lock()


def reload_keys() -> dict:
    """Re-read every configured key without restarting the backend."""
    snapshot = keys_store.load()
    with _KEYS_LOCK:
        MINIMAX_API_KEYS[:] = snapshot.chat_minimax
        DEEPSEEK_API_KEYS[:] = snapshot.chat_deepseek
        AIXJ_LLM_KEYS[:] = snapshot.chat_aixj
    return {
        "minimax": len(MINIMAX_API_KEYS),
        "deepseek": len(DEEPSEEK_API_KEYS),
        "aixj": len(AIXJ_LLM_KEYS),
    }


reload_keys()


def _call_openai_style(url, body, key, timeout, deadline=None):
    """POST an OpenAI-compatible chat request. Returns text or None."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    attempt_timeout = timeout
    if deadline is not None:
        attempt_timeout = max(1.0, min(timeout, deadline - time.time()))
        if attempt_timeout < 1.0:
            return None
    try:
        with urllib.request.urlopen(req, timeout=attempt_timeout) as r:
            payload = json.loads(r.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return None  # key rejected
        try:
            err = e.read().decode("utf-8", "ignore")
        except Exception:
            err = ""
        # quota / balance exhausted -> abandon this key, not the chain
        if "quota" in err.lower() or "balance" in err.lower() or e.code == 429:
            return None
        return None
    except Exception:
        return None
    return _extract_openai_text(payload)


def _extract_openai_text(payload):
    choices = payload.get("choices") or []
    for c in choices:
        msg = c.get("message") or {}
        content = (msg.get("content") or "").strip()
        if content:
            return content
    return None


def _minimax_call(prompt, *, model=MINIMAX_MODEL, max_retries=1, timeout=20, deadline=None,
                   max_tokens=DEFAULT_MAX_TOKENS,
                   system="You are an art director for a kid-friendly 3D-print shop. Reply in JSON only."):
    """Call the MiniMax chat API (native v2 endpoint, api.minimaxi.com).

    ``deadline`` is an absolute ``time.time()`` value: when it passes, the
    remaining keys and retries are skipped so an unreachable provider can
    never hold a request open longer than the caller allowed.
    """
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.9,
        "max_tokens": max_tokens,
    }
    data = json.dumps(body).encode("utf-8")
    for key_index, key in enumerate(MINIMAX_API_KEYS, 1):
        if not key:
            continue
        if not _key_usable(key):
            _debug(f"minimax key#{key_index} is benched -> skip")
            continue
        for ep in MINIMAX_ENDPOINTS:
            budget = max_tokens
            for attempt in range(max_retries + 1):
                if deadline is not None and time.time() >= deadline:
                    return None
                attempt_timeout = timeout
                if deadline is not None:
                    attempt_timeout = max(1.0, min(timeout, deadline - time.time()))
                body["max_tokens"] = budget
                try:
                    req = urllib.request.Request(
                        ep, data=data, method="POST",
                        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=attempt_timeout) as r:
                        payload = json.loads(r.read().decode("utf-8", "ignore"))
                except urllib.error.HTTPError as e:
                    if e.code in (401, 403):
                        _debug(f"minimax key#{key_index} http {e.code} -> key disabled")
                        _cool_down_key(key, _AUTH_COOLDOWN)
                        break
                    # quota / rate-limit -> try next key.
                    # 402 = Token Plan / balance exhausted (this is what the
                    # OpenAI-compatible endpoint answers with), 429 = throttled.
                    if e.code in (402, 429):
                        _debug(f"minimax key#{key_index} http {e.code} -> key quota cooled down")
                        _cool_down_key(key, _QUOTA_COOLDOWN)
                        break
                    _debug(f"minimax key#{key_index} http {e.code} -> retry")
                    continue
                except Exception as exc:
                    _debug(f"minimax key#{key_index} {type(exc).__name__}: {exc} -> retry")
                    continue
                base = payload.get("base_resp", {}) or {}
                if base.get("status_code", 0) != 0:
                    code = base.get("status_code")
                    # invalid key / quota / not allowed -> abandon this key
                    # 2069: the model was retired by the provider.
                    # 2067: "已达到 Token Plan 用量上限" — the provider now
                    # answers an exhausted plan with 2067 instead of 2056/429.
                    # It has to be benched too, otherwise every request burns
                    # its whole budget on the dead key and falls back to the
                    # local rule engine.
                    if code in (2049, 1004, 1002, 2056, 2067, 2069):
                        _debug(f"minimax key#{key_index} base_resp {code} -> key cooled down")
                        _cool_down_key(key, _QUOTA_COOLDOWN)
                        break
                    _debug(f"minimax key#{key_index} base_resp {code} -> retry")
                    continue
                reply = payload.get("reply", "")
                if not reply and payload.get("choices"):
                    reply = _extract_openai_text(payload)
                finish = (payload.get("choices") or [{}])[0].get("finish_reason")
                # 推理模型（M3）先想再答，token 预算被思考过程吃光时正文是空的，
                # finish_reason 会是 length。以前这里直接跳过，把请求丢给本地规则
                # 引擎，用户看到的就是"模型变笨了"。改成加预算重试一次。
                # 截断时返回的那半截 JSON 也是废的（解析不出来），所以只要还有
                # 预算就重来，别把半截答案当成答案。
                if finish == "length" and budget < MAX_TOKENS_CEILING and attempt < max_retries:
                    budget = min(budget * 2, MAX_TOKENS_CEILING)
                    _debug("minimax finish_reason=length -> retry with max_tokens=" + str(budget))
                    continue
                if reply:
                    _KEY_COOLDOWN.pop(key, None)
                    return reply.strip()
                _debug("minimax empty content (finish_reason=" + str(finish) + ")")
                break
    return None


def _deepseek_call(prompt, *, model=DEEPSEEK_MODEL, timeout=20, deadline=None,
                   system="You are an art director for a kid-friendly 3D-print shop. Reply in JSON only."):
    """Call DeepSeek chat (OpenAI-compatible). Returns text or None."""
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.9,
        "max_tokens": DEEPSEEK_MAX_TOKENS,
    }
    for key in DEEPSEEK_API_KEYS:
        if not key:
            continue
        for ep in DEEPSEEK_ENDPOINTS:
            reply = _call_openai_style(ep, body, key, timeout, deadline)
            if reply:
                return reply.strip()
    return None


def llm_call(prompt, *, timeout=30, deadline=None, max_retries=1, system=None,
              max_tokens=DEFAULT_MAX_TOKENS):
    """Try the provider the visitor chose -> MiniMax -> DeepSeek.

    The chosen provider goes first because that is the whole point of the
    settings page: someone who picked 智谱 and paid for it should not silently be
    billed on MiniMax as well.  The hand-integrated chain stays behind it, so a
    provider that is down still leaves the app usable.
    """
    if deadline is None:
        deadline = time.time() + max(timeout, 1) * 2 + 5
    selected = _call_selected_chat(prompt, timeout=timeout, deadline=deadline,
                                   system=system, max_tokens=max_tokens)
    if selected:
        return selected
    t0 = time.time()
    if MINIMAX_API_KEYS:
        reply = _minimax_call(prompt, max_retries=max_retries, timeout=timeout, deadline=deadline,
                               max_tokens=max_tokens,
                               **({"system": system} if system else {}))
        if reply:
            return reply, "MiniMax"
    if DEEPSEEK_API_KEYS and time.time() < deadline:
        reply = _deepseek_call(prompt, timeout=timeout, deadline=deadline,
                               **({"system": system} if system else {}))
        if reply:
            return reply, "DeepSeek"
    return None, None


# --- Providers the visitor chose in the settings page -----------------------
# MiniMax / DeepSeek / AIXJ are hand-integrated above (per-key rotation, quota
# cooldowns, the MiniMax v2 quirks).  Everything else in the catalogue speaks the
# OpenAI wire format, so one adapter covers them -- but only when the visitor
# picked it *and* a key exists, otherwise it would quietly take over from the
# chain that works.
_HAND_INTEGRATED = frozenset({"minimax", "deepseek", "aixj"})


def selected_provider(capability: str = "chat"):
    """Resolve the chosen provider to {id, baseUrl, model, keys} or None."""
    try:
        import keys_store
        import provider_config
        pick = provider_config.pick_for(capability)
        if not pick or pick["provider"] in _HAND_INTEGRATED:
            return None
        label = pick.get("keyLabel") or ""
        if not label:
            return None
        keys = keys_store.load().by_label.get(label.lower(), [])
        usable = [key for key in keys if _key_usable(key)]
        if not usable:
            return None
        base = (pick.get("baseUrl") or "").rstrip("/")
        if not base:
            return None
        return {
            "id": pick["provider"],
            "baseUrl": base,
            "model": pick.get("model") or "",
            "keys": usable,
        }
    except Exception as exc:  # a broken config must never break chat
        _debug(f"selected provider unavailable: {exc}")
        return None


def _call_selected_chat(prompt, *, timeout, deadline, system, max_tokens):
    chosen = selected_provider("chat")
    if not chosen:
        return None
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    body = {"model": chosen["model"], "messages": messages, "max_tokens": max_tokens}
    for key in chosen["keys"]:
        text = _call_openai_style(
            chosen["baseUrl"] + "/chat/completions", body, key, timeout, deadline=deadline,
        )
        if text:
            return text, chosen["id"]
        _cool_down_key(key, _AUTH_COOLDOWN)
    return None


def _call_selected_vision(prompt: str, image_b64: str, *, timeout, deadline=None):
    chosen = selected_provider("vision")
    if not chosen:
        return None
    body = _vision_body(prompt, image_b64, chosen["model"])
    for key in chosen["keys"]:
        text = _call_openai_style(
            chosen["baseUrl"] + "/chat/completions", body, key, timeout, deadline=deadline,
        )
        if text:
            return text
    return None


def _vision_body(prompt: str, image_b64: str, model: str) -> dict:
    return {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + image_b64}},
                    {"type": "text", "text": prompt},
                ],
            },
        ],
        "temperature": 0.2,
        "max_tokens": 300,
    }


def _deepseek_vision_call(prompt, image_b64, *, timeout, deadline=None):
    """DeepSeek's chat model reads pictures as well as text."""
    body = _vision_body(prompt, image_b64, DEEPSEEK_MODEL)
    for key in DEEPSEEK_API_KEYS:
        if not key:
            continue
        reply = _call_openai_style(DEEPSEEK_ENDPOINTS[0], body, key, timeout, deadline)
        if reply:
            return reply.strip()
    return None


def _aixj_vision_call(prompt, image_b64, *, timeout, deadline=None):
    """AIXJ text models (gpt-5.x) as the second opinion."""
    for key in AIXJ_LLM_KEYS:
        if not key:
            continue
        for model in AIXJ_VISION_MODELS:
            body = _vision_body(prompt, image_b64, model)
            reply = _call_openai_style(AIXJ_LLM_ENDPOINTS[0], body, key, timeout, deadline)
            if reply:
                return reply.strip()
    return None


def vision_chat(prompt: str, image_b64: str, *, timeout=20, deadline=None) -> Optional[str]:
    """Describe an image so the preview can follow the picture.

    The provider chosen in the settings page answers first; then AIXJ's text
    models; DeepSeek is last because picture support there depends on the
    account.  When nobody can see the picture the caller falls back to a plain
    description, so this returning None is a normal outcome, not an error.
    """
    if not image_b64:
        return None

    probes = (_call_selected_vision, _deepseek_vision_call, _aixj_vision_call)
    for probe in probes:
        try:
            reply = probe(prompt, image_b64, timeout=timeout, deadline=deadline)
        except Exception:
            reply = None
        if reply:
            return reply
        if deadline is not None and time.time() >= deadline:
            break
    return None


def has_provider() -> bool:
    """True when any chat-capable provider is configured -- including a chosen
    catalogue provider, which is the only one some visitors will ever set up."""
    if any(MINIMAX_API_KEYS) or any(DEEPSEEK_API_KEYS):
        return True
    return selected_provider("chat") is not None


def key_counts() -> dict:
    counts = {
        "minimax_llm_keys": len(MINIMAX_API_KEYS),
        "deepseek_llm_keys": len(DEEPSEEK_API_KEYS),
    }
    chosen = selected_provider("chat")
    if chosen:
        counts["selected_chat_provider"] = chosen["id"]
        counts["selected_chat_keys"] = len(chosen["keys"])
    return counts


POSE_VARIANTS = [
    ("front-facing standing pose, both arms relaxed", "正面站姿"),
    ("three-quarter view, friendly posture", "3/4 侧视"),
    ("playful action pose mid-jump or waving", "动态姿势"),
    ("sitting pose, calm happy face", "坐姿"),
    ("chibi close-up with oversized head and big eyes", "Q 版大头"),
]

STYLE_VARIANTS = [
    "soft pastel cel-shaded cartoon, gentle inner shadow, no texture noise",
    "chunky vinyl toy finish, smooth rounded shapes",
    "slightly hand-painted storybook style, soft brush, dreamy mood",
]

KID_HINTS = re.compile(
    r"(宝宝|小[朋友孩]|童|kid|child|gift|礼物|送[给到]|可爱|cute|卡通|萌|q版|chibi)",
    re.IGNORECASE,
)


@dataclass
class PreviewSpec:
    pose: str
    style: str
    sub_prompt: str
    caption: str


def _extract_keywords(prompt):
    raw = re.findall(r"[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9_\-]*", prompt)
    out = []
    seen = set()
    stop = {
        "a", "an", "the", "of", "for", "to", "and", "with", "is", "i", "want",
        "make", "create", "give", "please", "做", "一个", "我想", "的", "帮我", "请", "和", "给",
    }
    for w in raw:
        wl = w.lower()
        if wl in seen or wl in stop:
            continue
        seen.add(wl)
        out.append(w)
    return out[:12]


def _noun_phrase(prompt):
    s = prompt.strip().strip(",").strip()
    # strip leading request verbs (zh + en)
    s = re.sub(r"^(请|麻烦|帮我)?(做个|做一个|做|做一只|我要|我想|给你?)[\s,，]?", "", s)
    s = re.sub(r"^(please\s+)?(make|create|give me|i want|i would like)\s+", "", s, flags=re.IGNORECASE)
    # strip trailing context: 送给 X / 给 X / for X / as a gift / for my kid ...
    s = re.sub(r"[\s,，]*(送[给到][\u4e00-\u9fff]{1,5}|给[\u4e00-\u9fff]{1,5}|for\s+\w+|as\s+a?\s*(gift|present|toy)|for\s+my\s+\w+)\s*$", "", s, flags=re.IGNORECASE)
    return s.strip().strip(",").strip(".").strip()


def elaborate_via_llm(user_prompt, n=6):
    user = (
        f"Customer request: {user_prompt!r}\n\n"
        f"Write exactly {n} DIFFERENT image prompts for the request above.\n"
        "Answer with ONE JSON object and nothing else:\n"
        '{"items":[{"pose":"short pose","style":"short style","prompt":"full image prompt",'
        '"caption":"2-6 words"}]}\n'
        "Rules for every prompt: subject + pose + style + white background + no text "
        "+ single object + full body + kid-friendly 3D printable figurine.\n"
        "The prompts must differ from each other in pose and style.\n"
        "Keep every prompt to one short sentence (max 45 words).\n"
        "Write every prompt in English only, even when the request is in Chinese."
    )
    # MiniMax-M3 reasons before it answers: six full prompts take ~20s, so
    # the old 20s per-attempt budget cut the answer off and silently sent
    # the request to the rule engine instead.  The same applies to the
    # token budget -- the reasoning eats into it, so ask for a roomy one
    # and give the call enough wall-clock time to finish thinking.
    text, provider = llm_call(user, timeout=55, deadline=time.time() + 75,
                              max_tokens=DEFAULT_MAX_TOKENS)
    if not text:
        _debug("elaborate: provider returned no text")
        return None, None
    text = _strip_json_fence(text)
    data = _parse_llm_json(text)
    if data is None:
        _debug("elaborate: answer was not JSON -> " + text[:120].replace("\n", " "))
        return None, provider
    items = _collect_llm_items(data)
    out = []
    for it in items[:n]:
        if isinstance(it, str):
            p = it.strip()
            if not p:
                continue
            out.append(PreviewSpec("", "", p, "选项"))
            continue
        if not isinstance(it, dict):
            continue
        p = _first_text(it, ("prompt", "image_prompt", "sub_prompt", "text", "description", "desc"))
        if not p:
            continue
        out.append(PreviewSpec(
            _first_text(it, ("pose", "position", "action")),
            _first_text(it, ("style", "art_style", "look")),
            p,
            _first_text(it, ("caption", "label", "title", "name")) or "选项",
        ))
    if not out:
        _debug("elaborate: JSON had no usable prompts -> "
               + str(list(data)[:8] if isinstance(data, dict) else type(data)))
    return (out, provider) if out else (None, provider)


def _strip_json_fence(text: str) -> str:
    """Peel ```json fences and a leading ``json`` word off an LLM answer."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    text = text.strip()
    if text.lower().startswith("json"):
        text = text[4:].strip()
    return text


def _parse_llm_json(text: str):
    """Parse the LLM answer as JSON, tolerating prose around the object."""
    text = _strip_json_fence(text)
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    for pattern in (r"\{.*\}", r"\[.*\]"):
        m = re.search(pattern, text, re.DOTALL)
        if not m:
            continue
        try:
            return json.loads(m.group(0))
        except Exception:
            continue
    return None


def _collect_llm_items(data):
    """Pull the prompt list out of whatever shape the model answered with.

    MiniMax-M3 answers ``{"prompts": [...]}`` while other models use
    ``{"items": [...]}``; both are accepted so the chat never silently
    falls back to the rule engine.
    """
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    for key in ("items", "prompts", "prompt_list", "results", "candidates",
                "outputs", "variants", "options", "data"):
        val = data.get(key)
        if isinstance(val, list) and val:
            return val
        if isinstance(val, dict):
            for sub in ("items", "prompts", "results", "list"):
                inner = val.get(sub)
                if isinstance(inner, list) and inner:
                    return inner
    # last resort: the first list-of-strings value in the object
    for val in data.values():
        if isinstance(val, list) and val and all(isinstance(x, str) for x in val):
            return val
    return []


def _first_text(d: dict, keys) -> str:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def elaborate_local(user_prompt, n=6):
    subject = _noun_phrase(user_prompt) or "mascot character"
    keywords = _extract_keywords(user_prompt)
    is_kid = bool(KID_HINTS.search(user_prompt)) or "kid" in user_prompt.lower()
    base_style = STYLE_VARIANTS[0] if is_kid else STYLE_VARIANTS[2]
    suffix = "white background, no text, single object, full body, kid-friendly soft palette"
    out = []
    n = max(2, min(n, len(POSE_VARIANTS)))
    for i in range(n):
        pose, label = POSE_VARIANTS[i % len(POSE_VARIANTS)]
        style = base_style if i % 2 == 0 else STYLE_VARIANTS[(i // 2) % len(STYLE_VARIANTS)]
        sub_prompt = f"{subject}, {pose}, {style}, {suffix}, 3d printable figurine, clean silhouette"
        out.append(PreviewSpec(pose, style, sub_prompt, f"{label} · 风格{i+1}"))
    for i, kw in enumerate(keywords[:n]):
        out[i % len(out)].sub_prompt += f", accent: {kw}"
    return out


def polish_prompt_local(user_prompt: str) -> str:
    """Rule-based prompt polish used when no LLM provider is reachable.

    The subject, colours and explicit requirements of the user are kept; the
    rules only append the details a single, printable object needs. Nothing
    is sent anywhere, so this stays usable without a configured provider.
    """
    text = " ".join(str(user_prompt or "").split()).strip()
    if not text:
        return text
    subject = text.rstrip("。.!！?？,，、 ")
    clauses = []
    if not re.search(r"(背景|background|纯色|solid)", subject, re.IGNORECASE):
        clauses.append("纯白背景，无其它物体")
    if not re.search(r"(卡通|cartoon|chibi|q版|手绘|绘本|写实|realistic)", subject, re.IGNORECASE):
        clauses.append("卡通风格，造型圆润饱满")
    if not re.search(r"(材质|material|塑料|树脂|陶|金属|光滑)", subject, re.IGNORECASE):
        clauses.append("表面平整光滑，无细碎纹理")
    if not re.search(r"(完整|全身|正面|居中|full body|centered)", subject, re.IGNORECASE):
        clauses.append("主体完整居中，单一物体")
    if not clauses:
        return subject
    return f"{subject}，{'，'.join(clauses)}"


def elaborate(user_prompt, n=6, *, think_budget_ms=0):
    info = {"model": None, "source": None, "elapsed_ms": 0,
            "fallback_reason": None, "thinking": []}
    t0 = time.time()
    info["thinking"].append("收到需求，开始分析主体、风格与目标人群")
    specs = None
    if has_provider():
        info["thinking"].append("询问大模型生成差异化变体")
        specs, provider = elaborate_via_llm(user_prompt, n)
        if specs is not None:
            info["model"] = ("MiniMax-M3" if provider == "MiniMax"
                             else (provider or "LLM"))
            info["source"] = "llm"
            info["elapsed_ms"] = int((time.time() - t0) * 1000)
            info["thinking"].append(f"LLM 返回 {len(specs)} 个候选")
            return specs, "llm", info
        info["fallback_reason"] = "llm_unreachable_or_rejected"
        info["thinking"].append("LLM 不可达，转本地规则增强")
    specs = elaborate_local(user_prompt, n)
    info["source"] = "local"
    info["elapsed_ms"] = int((time.time() - t0) * 1000)
    info["thinking"].append(f"基于规则生成 {len(specs)} 个候选（不同姿势/视角/画风）")
    return specs, "local", info


if __name__ == "__main__":
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else "一只穿橙色披风的蓝色卡通小英雄"
    specs, src, info = elaborate(p, n=4)
    print(f"[source={src}] {info}")
    for s in specs:
        print(f"- {s.caption}: {s.sub_prompt[:120]}")
