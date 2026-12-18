from __future__ import annotations

import json
import re
from typing import Any

import httpx

from ..url_security import UnsafeUrl, validate_remote_url

TimeoutValue = float | httpx.Timeout

MICROSOFT_URL = "https://edge.microsoft.com/translate/translatetext"
VOLC_URL = "https://translate.volcengine.com/crx/translate/v1/"
INDEX_URL = "https://index-translate.bilibili.com/v1/chat/completions"
GOOGLE_URL = "https://translate.googleapis.com/translate_a/t"
FENCE = chr(96) * 3

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BATCH_LIMIT = 20
BILIBILI_CHUNK = 2000
OTHER_CHUNK = 1000

LANGUAGES = ("zh-Hans", "zh-Hant", "en", "ja", "ko", "fr", "de", "es", "ru", "pt", "it", "ar")

PROVIDER_META: list[dict[str, Any]] = [
    {
        "id": "bilibili",
        "label": "B 站 Index-Translate",
        "desc": "官方开源模型，免 Key，模型列表实时拉取，长文最稳",
        "needsKey": False,
        "languages": list(LANGUAGES),
    },
    {
        "id": "microsoft",
        "label": "微软 Edge 翻译",
        "desc": "免 Key、一次可提交多条，短句最快（实测可用）",
        "needsKey": False,
        "languages": list(LANGUAGES),
    },
    {
        "id": "volc",
        "label": "火山翻译",
        "desc": "免 Key、自动识别语种（实测可用）",
        "needsKey": False,
        "languages": list(LANGUAGES),
    },
    {
        "id": "google",
        "label": "Google 翻译",
        "desc": "免 Key，接口本身可用；需能访问 googleapis.com，国内网络通常连不上",
        "needsKey": False,
        "languages": list(LANGUAGES),
    },
    {
        "id": "openai",
        "label": "OpenAI 兼容",
        "desc": "填自己的地址与 Key（也可指向本地 vLLM / Ollama）",
        "needsKey": True,
        "languages": list(LANGUAGES),
    },
]

_IDS = tuple(item["id"] for item in PROVIDER_META)


class ProviderError(RuntimeError):
    def __init__(self, provider: str, message: str):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.message = message


def provider_options() -> list[dict[str, Any]]:
    return [dict(item, languages=list(item["languages"])) for item in PROVIDER_META]


def is_keyless(provider_id: str) -> bool:
    for item in PROVIDER_META:
        if item["id"] == provider_id:
            return not item["needsKey"]
    return False


def language(provider_id: str, code: str, *, source: bool = False) -> str:

    tag = (code or "auto").strip()
    if tag in ("", "auto"):
        return ""
    if tag in ("zh", "zh-CN"):
        tag = "zh-Hans"
    elif tag == "zh-TW":
        tag = "zh-Hant"
    if provider_id == "volc":
        return {"zh-Hans": "zh"}.get(tag, tag)
    if provider_id == "google":
        return {"zh-Hans": "zh-CN", "zh-Hant": "zh-TW"}.get(tag, tag)
    return tag


def _same_language(source: str, target: str) -> bool:
    left = (source or "").strip()
    right = (target or "").strip()
    if not left or left == "auto":
        return False
    alias = {"zh": "zh-Hans", "zh-CN": "zh-Hans", "zh-TW": "zh-Hant", "zh-HK": "zh-Hant"}

    return alias.get(left, left) == alias.get(right, right)


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace(chr(34), "&quot;")
        .replace(chr(39), "&#39;")
    )


def _decode_html(text: str) -> str:
    text = re.sub(r"&#(?:0*39);|&#x0*27;", chr(39), text, flags=re.IGNORECASE)
    return text.replace("&quot;", chr(34)).replace("&gt;", ">").replace("&lt;", "<").replace("&amp;", "&")


def chunk_text(text: str, limit: int) -> list[str]:

    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    rest = text
    while len(rest) > limit:
        window = rest[:limit]
        cut = -1
        for idx in range(len(window) - 1, max(0, len(window) // 2) - 1, -1):
            if window[idx].isspace() or window[idx] in "。！？.!?;；":
                cut = idx + 1
                break
        if cut <= 0:
            cut = limit
        parts.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        parts.append(rest)
    return parts


def _strip_think(text: str) -> str:

    clean = re.sub(r"thinking[\s\S]*?endthinking", "", text or "")
    clean = re.sub(r"<\s*thinking\s*>[\s\S]*?<\s*/\s*thinking\s*>", "", clean)
    clean = re.sub(r"<\s*/?\s*think(?:ing)?\s*>", "", clean)
    return clean.strip()


def _json_of(text: str, provider: str) -> Any:

    try:
        return _parse_json(text)
    except ValueError as exc:
        raise ProviderError(provider, f"上游返回的不是 JSON：{exc}") from exc


def _parse_json(text: str) -> Any:
    raw = (text or "").strip()
    if raw.startswith(FENCE):
        raw = raw[len(FENCE) :]
    if raw.endswith(FENCE):
        raw = raw[: -len(FENCE)]
    raw = raw.strip()
    try:
        return json.loads(raw)
    except ValueError:
        pass
    starts = [idx for idx in (raw.find("["), raw.find("{")) if idx >= 0]
    if not starts:
        raise ValueError("响应里没有 JSON")
    start = min(starts)
    depth = 0
    in_str = False
    esc = False
    for idx in range(start, len(raw)):
        char = raw[idx]
        if in_str:
            if esc:
                esc = False
            elif char == "\\":
                esc = True
            elif char == chr(34):
                in_str = False
            continue
        if char == chr(34):
            in_str = True
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
            if depth == 0:
                return json.loads(raw[start : idx + 1])
    raise ValueError("JSON 不完整")


async def _post_json(
    client: httpx.AsyncClient, url: str, payload: Any, timeout: TimeoutValue, provider: str
) -> httpx.Response:
    try:
        response = await client.post(
            url,
            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise ProviderError(provider, f"网络错误：{exc}") from exc
    if response.status_code >= 400:
        raise ProviderError(provider, f"HTTP {response.status_code}")
    return response


async def _translate_microsoft(
    client: httpx.AsyncClient, texts: list[str], source: str, target: str, timeout: TimeoutValue
) -> list[str]:
    from_lang = language("microsoft", source, source=True)
    to_lang = language("microsoft", target)
    url = f"{MICROSOFT_URL}?from={from_lang}&to={to_lang}&isEnterpriseClient=false"
    out: list[str] = []
    for start in range(0, len(texts), BATCH_LIMIT):
        batch = texts[start : start + BATCH_LIMIT]
        response = await _post_json(client, url, [_escape_html(t) for t in batch], timeout, "microsoft")
        data = _json_of(response.text, "microsoft")
        if not isinstance(data, list) or len(data) != len(batch):
            raise ProviderError("microsoft", "返回条数与请求不一致")
        for item in data:
            text = ""
            translations = item.get("translations") if isinstance(item, dict) else None
            if translations:
                text = translations[0].get("text") or ""
            out.append(_decode_html(str(text)) or "")
    return out


async def _translate_volc(
    client: httpx.AsyncClient, texts: list[str], source: str, target: str, timeout: TimeoutValue
) -> list[str]:
    out: list[str] = []
    for text in texts:
        payload: dict[str, Any] = {"target_language": language("volc", target), "text": text}
        from_lang = language("volc", source, source=True)
        if from_lang:
            payload["source_language"] = from_lang
        response = await _post_json(client, VOLC_URL, payload, timeout, "volc")
        data = _json_of(response.text, "volc")
        base = (data.get("base_resp") or {}) if isinstance(data, dict) else {}
        if base.get("status_code") not in (0, None):
            raise ProviderError("volc", str(base.get("status_message") or "翻译失败"))
        out.append(str((data.get("translation") if isinstance(data, dict) else "") or ""))
    return out


def _prompt(texts: list[str], source: str, target: str) -> list[dict[str, str]]:
    names = {"zh-Hans": "简体中文", "zh-Hant": "繁体中文", "en": "English", "ja": "日本語", "ko": "한국어"}
    source_tag = language("bilibili", source, source=True)
    source_name = names.get(source_tag, "") if source_tag else ""
    target_name = names.get(language("bilibili", target), target)
    system = (
        f"你是专业的视频字幕翻译。把用户给的 JSON 字符串数组逐条翻译成{target_name}"
        + (f"（原文是{source_name}）" if source_name else "")
        + "，保持原意、口语化、不合并或拆分条目。只输出一个 JSON 字符串数组，长度与输入一致，"
        "不要任何解释或 Markdown。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(texts, ensure_ascii=False)},
    ]


async def _translate_google(
    client: httpx.AsyncClient,
    texts: list[str],
    source: str,
    target: str,
    timeout: TimeoutValue,
) -> list[str]:

    from_lang = language("google", source, source=True)
    to_lang = language("google", target)
    url = f"{GOOGLE_URL}?client=gtx&sl={from_lang}&tl={to_lang}&dt=t"
    out: list[str] = []
    for text in texts:
        try:
            response = await client.post(url, data={"q": text}, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        except httpx.HTTPError as exc:
            detail = str(exc).strip() or exc.__class__.__name__
            raise ProviderError("google", f"网络不可达（该通道需要能访问 googleapis.com）：{detail}") from exc
        if response.status_code >= 400:
            raise ProviderError("google", f"HTTP {response.status_code}")
        data = _json_of(response.text, "google")
        piece = ""
        if isinstance(data, str):
            piece = data
        elif isinstance(data, list) and data:
            head = data[0]
            if isinstance(head, list) and head:
                if isinstance(head[0], list):
                    piece = "".join(str(part[0]) for part in head if isinstance(part, list) and part)
                elif isinstance(head[0], str):
                    piece = str(head[0])
            elif isinstance(head, str):
                piece = head
        if not piece:
            raise ProviderError("google", "响应里没有译文")
        out.append(piece)
    return out


async def _translate_chat(
    client: httpx.AsyncClient,
    url: str,
    texts: list[str],
    source: str,
    target: str,
    timeout: TimeoutValue,
    provider: str,
    *,
    api_key: str = "",
    model: str = "",
) -> list[str]:
    payload: dict[str, Any] = {
        "model": model or ("Index-Translate-35B-A3B" if provider == "bilibili" else "gpt-4o-mini"),
        "messages": _prompt(texts, source, target),
        "temperature": 0,
        "max_tokens": 4096,
        "stream": False,
    }
    if provider == "bilibili":
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        response = await client.post(
            url,
            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise ProviderError(provider, f"网络错误：{exc}") from exc
    if response.status_code >= 400:
        raise ProviderError(provider, f"HTTP {response.status_code}")
    data = _json_of(response.text, provider)
    content = ""
    finish = ""
    if isinstance(data, dict) and data.get("choices"):
        choice = data["choices"][0]
        finish = str(choice.get("finish_reason") or "")
        content = (choice.get("message") or {}).get("content") or ""
    if finish == "length":
        raise ProviderError(provider, "译文被 max_tokens 截断")
    items = _json_of(_strip_think(content), provider)
    if not isinstance(items, list):
        raise ProviderError(provider, "模型没有返回数组")
    out: list[str] = []
    for idx in range(len(texts)):
        value = items[idx] if idx < len(items) else texts[idx]
        out.append(str(value) if value is not None else texts[idx])
    return out


async def _translate_all(
    client: httpx.AsyncClient,
    provider: str,
    texts: list[str],
    source: str,
    target: str,
    *,
    api_base: str = "",
    api_key: str = "",
    model: str = "",
    timeout: TimeoutValue = 30.0,
    allow_private: bool = False,
) -> list[str]:
    if provider == "microsoft":
        return await _translate_microsoft(client, texts, source, target, timeout)
    if provider == "volc":
        return await _translate_volc(client, texts, source, target, timeout)
    if provider == "google":
        return await _translate_google(client, texts, source, target, timeout)
    if provider == "openai":
        if not api_base:
            raise ProviderError("openai", "缺少接口地址（apiBase），请填写 OpenAI 兼容服务地址")
        base = api_base.rstrip("/")
    else:
        base = (api_base or "https://index-translate.bilibili.com/v1").rstrip("/")
    url = f"{base}/chat/completions"
    if provider == "openai":
        try:
            await validate_remote_url(url, allow_private=allow_private)
            if not allow_private and not url.lower().startswith("https://"):
                raise UnsafeUrl("OpenAI 兼容接口必须使用 HTTPS")
        except UnsafeUrl as exc:
            raise ProviderError("openai", str(exc)) from exc
    chunk = BILIBILI_CHUNK if provider == "bilibili" else OTHER_CHUNK
    out: list[str] = []
    for text in texts:
        pieces = chunk_text(text, chunk)
        if len(pieces) <= 1:
            got = await _translate_chat(
                client, url, [text], source, target, timeout, provider, api_key=api_key, model=model
            )
            out.extend(got)
            continue
        merged = ""
        for piece in pieces:
            if not piece.strip():
                merged += piece
                continue
            got = await _translate_chat(
                client, url, [piece], source, target, timeout, provider, api_key=api_key, model=model
            )
            merged += got[0]
        out.append(merged)
    return out


async def translate(
    client: httpx.AsyncClient,
    provider_id: str,
    texts: list[str],
    source: str = "auto",
    target: str = "zh-Hans",
    *,
    api_base: str = "",
    api_key: str = "",
    model: str = "",
    timeout: TimeoutValue = 30.0,
    allow_private: bool = False,
) -> list[str]:

    provider = (provider_id or "bilibili").lower()
    if provider not in _IDS:
        raise ProviderError(provider, "未知的翻译引擎")
    if not texts:
        return []
    kwargs = {
        "api_base": api_base,
        "api_key": api_key,
        "model": model,
        "timeout": timeout,
        "allow_private": allow_private,
    }

    if _same_language(source, target):
        return list(texts)
    try:
        return await _translate_all(client, provider, texts, source, target, **kwargs)
    except ProviderError as batch_error:
        if len(texts) == 1:
            raise
        out: list[str] = []
        failures = 0
        for text in texts:
            try:
                got = await _translate_all(client, provider, [text], source, target, **kwargs)
                out.append(got[0] if got else text)
            except ProviderError:
                failures += 1
                out.append(text)
        if failures == len(texts):
            raise batch_error
        return out
