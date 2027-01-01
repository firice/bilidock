from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import random
import time
import urllib.parse
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import httpx

from ..config import Settings
from ..media_token import ALLOWED_MEDIA_HOSTS
from ..store import Store
from ..url_security import UnsafeUrl, resolve_public_host
from .errors import LoginRequiredError, NotFoundError, RiskControlError, UpstreamError

WWW_REFERER = "https://www.bilibili.com/"
SPACE_REFERER = "https://space.bilibili.com/"
LIVE_REFERER = "https://live.bilibili.com/"
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_MAX_EXTERNAL_BYTES = 32 * 1024 * 1024
_MAX_EXTERNAL_REDIRECTS = 3


def _canonical_host(host: str) -> str:
    try:
        return host.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError:
        return host.rstrip(".").lower()


class _PinnedAsyncTransport(httpx.AsyncHTTPTransport):
    """Connect to a previously verified IP while retaining HTTP host/SNI."""

    def __init__(self, host: str, ip: str) -> None:
        import httpcore

        super().__init__(retries=0, trust_env=False)
        expected = _canonical_host(host)

        class _PinnedBackend(httpcore.AsyncNetworkBackend):
            def __init__(self) -> None:
                self._backend = httpcore.AnyIOBackend()

            async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
                destination = ip if _canonical_host(str(host)) == expected else host
                return await self._backend.connect_tcp(destination, port, timeout, local_address, socket_options)

            async def connect_unix_socket(self, path, timeout=None, socket_options=None):
                return await self._backend.connect_unix_socket(path, timeout, socket_options)

            async def sleep(self, seconds):
                return await self._backend.sleep(seconds)

        self._pool._network_backend = _PinnedBackend()


def _pinned_client(parts, ip: str, timeout: float) -> httpx.AsyncClient:
    timeout = max(0.1, min(float(timeout), 900.0))
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout, connect=min(15.0, timeout)),
        follow_redirects=False,
        trust_env=False,
        cookies={},
        transport=_PinnedAsyncTransport(parts.hostname or "", ip),
    )


class _OwnedResponse:
    """Keep the per-request pinned client alive for a streaming response."""

    def __init__(self, response: httpx.Response, client: httpx.AsyncClient) -> None:
        self._response = response
        self._client = client
        self._closed = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._response, name)

    def aiter_raw(self, chunk_size: int | None = None):
        return self._response.aiter_raw(chunk_size)

    async def aread(self) -> bytes:
        return await self._response.aread()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self._response.aclose()
        finally:
            await _close_owned_client(self._client)


async def _close_owned_client(client: Any) -> None:
    close = getattr(client, "aclose", None)
    if close is not None:
        await close()
        return
    exit_context = getattr(client, "__aexit__", None)
    if exit_context is not None:
        await exit_context(None, None, None)


WBI_NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
FINGERPRINT_URL = "https://api.bilibili.com/x/frontend/finger/spi"
TICKET_URL = "https://api.bilibili.com/bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket"

MIXIN_KEY_INDICES = [
    46,
    47,
    18,
    2,
    53,
    8,
    23,
    32,
    15,
    50,
    10,
    31,
    58,
    3,
    45,
    35,
    27,
    43,
    5,
    49,
    33,
    9,
    42,
    19,
    29,
    28,
    14,
    39,
    12,
    38,
    41,
    13,
    37,
    48,
    7,
    16,
    24,
    55,
    40,
    61,
    26,
    17,
    0,
    1,
    60,
    51,
    30,
    4,
    22,
    25,
    54,
    21,
    56,
    59,
    6,
    63,
    57,
    62,
    11,
    36,
    20,
    34,
    44,
    52,
]

_BV_TABLE = "FcwAPNKTMug3GV5Lj7EJnHpWsx4tb8haYeviqBz6rkCy12mUSDQX9RdoZf"
_BV_XOR = 23442827791579
_BV_MASK = 2251799813685247
_BV_MAX_AID = 1 << 51

RISK_CODES = {-352, -412, -401}
UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36 Edg/129.0.0.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]

MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 13; SM-S918B Build/TP1A.220624.014) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)


def av2bv(aid: int | str) -> str:
    aid = int(aid)
    chars = ["B", "V", "1", "0", "0", "0", "0", "0", "0", "0", "0", "0"]
    tmp = (_BV_MAX_AID | aid) ^ _BV_XOR
    i = len(chars) - 1
    while tmp > 0:
        chars[i] = _BV_TABLE[tmp % 58]
        tmp //= 58
        i -= 1
    chars[3], chars[9] = chars[9], chars[3]
    chars[4], chars[7] = chars[7], chars[4]
    return "".join(chars)


def bv2av(bvid: str) -> int:
    bvid = bvid.strip()
    if not bvid.startswith("BV") or len(bvid) < 10:
        raise ValueError(f"invalid bvid: {bvid}")
    arr = list(bvid)
    arr[3], arr[9] = arr[9], arr[3]
    arr[4], arr[7] = arr[7], arr[4]
    tmp = 0
    for ch in "".join(arr[3:]):
        idx = _BV_TABLE.find(ch)
        if idx < 0:
            raise ValueError(f"invalid bvid char: {ch}")
        tmp = tmp * 58 + idx
    return (tmp & _BV_MASK) ^ _BV_XOR


def quote(value: Any) -> str:
    return urllib.parse.quote(str(value), safe="")


def wbi_sign(params: Mapping[str, Any], mixin_key: str) -> dict[str, str]:
    signed = {str(k): str(v) for k, v in params.items() if v is not None}
    signed["wts"] = str(int(time.time()))
    query = "&".join(f"{quote(k)}={quote(signed[k])}" for k in sorted(signed))
    signed["w_rid"] = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    return signed


def _b64_compatible(raw: str) -> str:
    return base64.b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def dm_img_params() -> dict[str, str]:

    wh = [
        2 * 1920 + 2 * 1080 + 3 * random.randint(0, 113),
        4 * 1920 - 1080 + random.randint(0, 113),
        random.randint(0, 113),
    ]
    of = [
        3 * 0 + 2 * 0 + random.randint(0, 513),
        4 * 0 - 4 * 0 + 2 * random.randint(0, 513),
        random.randint(0, 513),
    ]
    return {
        "dm_img_list": "[]",
        "dm_img_str": _b64_compatible("WebGL 1.0 (OpenGL ES 2.0 Chromium)"),
        "dm_cover_img_str": _b64_compatible("ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        "dm_img_inter": json.dumps({"ds": [], "wh": wh, "of": of}, separators=(",", ":")),
    }


def _rand_hex(n: int) -> str:
    return "".join(random.choice("0123456789abcdef") for _ in range(n))


def _make_uuid() -> str:
    digits = "123456789ABCDEF10"
    ts = int(time.time() * 1000) % 100000
    out: list[str] = []
    hyphen = {9, 13, 17, 21}
    for i in range(32):
        if i in hyphen:
            out.append("-")
        out.append(digits[random.getrandbits(4)])
    out.append(f"{ts:05d}")
    out.append("infoc")
    return "".join(out)


def _make_lsid() -> str:
    return f"{_rand_hex(16).upper()}_{int(time.time() * 1000)}"


def parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except TypeError, ValueError:
        return default


def human_duration(seconds: int | float | None) -> str:
    seconds = int(seconds or 0)
    if seconds < 0:
        return ""
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class BiliClient:
    def __init__(self, settings: Settings, store: Store):
        self.settings = settings
        self.store = store
        self._defaults: dict[str, str] = {}
        self._defaults_expire = 0.0
        self._user_cookies: dict[str, str] = {}
        self._mixin_key: str | None = None
        self._mixin_date: str = ""
        self._nav_cache: tuple[float, dict[str, Any]] | None = None
        self._init_lock = asyncio.Lock()
        self._initialized = False
        self._ua = settings.user_agent or random.choice(UA_POOL)
        proxy = settings.outbound_proxy or None
        limits = httpx.Limits(max_connections=30, max_keepalive_connections=10)
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.request_timeout),
            limits=limits,
            proxy=proxy,
            follow_redirects=False,
            headers={"Accept-Language": "zh-CN,zh;q=0.9"},
        )
        self._media_http = httpx.AsyncClient(
            timeout=httpx.Timeout(60.0),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            proxy=proxy,
            # Redirect targets are validated by the media proxy before the
            # next request. Never let httpx follow an unvalidated location.
            follow_redirects=False,
        )

    async def init(self) -> None:
        async with self._init_lock:
            if self._initialized:
                return
            self._load_user_cookies()
            try:
                await self._refresh_device(force=True)
                await self._ensure_wbi(force=True)
            except Exception:
                self._defaults.setdefault("buvid3", f"{_rand_hex(16)}-{_rand_hex(8)}")
            self._initialized = True

    def _load_user_cookies(self) -> None:
        cookies: dict[str, str] = {}
        stored = self.store.get("auth_cookies") or {}
        if isinstance(stored, dict):
            cookies.update({str(k): str(v) for k, v in stored.items() if v})
        env = {
            "SESSDATA": self.settings.sessdata,
            "bili_jct": self.settings.bili_jct,
            "DedeUserID": self.settings.dede_user_id,
        }
        for k, v in env.items():
            if v:
                cookies[k] = v
        self._user_cookies = cookies
        self._nav_cache = None

    async def _refresh_device(self, force: bool = False) -> None:
        now = time.time()
        if not force and self._defaults and self._defaults_expire > now:
            return
        headers = {"User-Agent": self._ua, "Referer": WWW_REFERER}
        resp = await self._http.get(FINGERPRINT_URL, headers=headers)
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data") or {}
        b3, b4 = data.get("b_3"), data.get("b_4")
        if not b3:
            raise UpstreamError("B 站设备指纹接口异常")
        cookies = {
            "buvid3": b3,
            "buvid4": b4 or "",
            "b_nut": str(int(now)),
            "b_lsid": _make_lsid(),
            "_uuid": _make_uuid(),
            "buvid_fp": _rand_hex(16) + _rand_hex(16),
        }
        try:
            ticket, expires = await self._gen_ticket(cookies)
            cookies["bili_ticket"] = ticket
            cookies["bili_ticket_expires"] = str(expires)
            self._defaults_expire = min(expires - 120, now + 6 * 3600)
        except Exception:
            self._defaults_expire = now + 3600
        self._defaults = {k: v for k, v in cookies.items() if v}

    async def _gen_ticket(self, cookies: dict[str, str]) -> tuple[str, int]:
        ts = int(time.time())
        hexsign = hmac.new(b"XgwSnGZ1p", f"ts{ts}".encode(), hashlib.sha256).hexdigest()
        params = {
            "key_id": "ec02",
            "hexsign": hexsign,
            "context[ts]": str(ts),
            "csrf": "",
        }
        headers = {
            "User-Agent": self._ua,
            "Referer": WWW_REFERER,
            "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items() if v),
        }
        resp = await self._http.post(TICKET_URL, params=params, headers=headers, content=b"")
        data = (resp.json() or {}).get("data") or {}
        ticket = data.get("ticket")
        created_at = parse_int(data.get("created_at"))
        ttl = parse_int(data.get("ttl"))
        if not ticket or created_at <= 0 or ttl <= 0:
            raise UpstreamError("B 站 web ticket 获取失败")
        return ticket, created_at + ttl

    async def _ensure_wbi(self, force: bool = False) -> str:
        today = datetime.now(UTC).astimezone().strftime("%Y-%m-%d")
        if self._mixin_key and not force and self._mixin_date == today:
            return self._mixin_key
        nav = await self.nav(force=force)
        wbi = (nav.get("data") or {}).get("wbi_img") or {}
        img_url = wbi.get("img_url") or ""
        sub_url = wbi.get("sub_url") or ""
        img = img_url.rsplit("/", 1)[-1].split(".")[0]
        sub = sub_url.rsplit("/", 1)[-1].split(".")[0]
        if not img or not sub:
            raise UpstreamError("B 站 WBI 密钥获取失败")
        raw = img + sub
        self._mixin_key = "".join(raw[i] for i in MIXIN_KEY_INDICES if i < len(raw))[:32]
        self._mixin_date = today
        return self._mixin_key

    @property
    def user_cookies(self) -> dict[str, str]:
        return dict(self._user_cookies)

    @property
    def device_cookies(self) -> dict[str, str]:
        return dict(self._defaults)

    @property
    def logged_in(self) -> bool:
        return bool(self._user_cookies.get("SESSDATA"))

    def cookie_header(self) -> str:
        merged = dict(self._defaults)
        merged.update(self._user_cookies)
        return "; ".join(f"{k}={v}" for k, v in merged.items() if v)

    def set_user_cookies(self, cookies: Mapping[str, Any]) -> None:
        cleaned = {str(k): str(v) for k, v in cookies.items() if v}
        self._user_cookies = cleaned
        self.store.set("auth_cookies", cleaned)
        self._nav_cache = None

    def clear_user_cookies(self) -> None:
        self._user_cookies = {}
        self.store.delete("auth_cookies")
        self._nav_cache = None

    def _headers(self, referer: str | None = None, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": self._ua,
            "Referer": referer or WWW_REFERER,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Origin": "https://www.bilibili.com",
        }
        cookie = self.cookie_header()
        if cookie:
            headers["Cookie"] = cookie
        if extra:
            headers.update(extra)
        return headers

    async def nav(self, force: bool = False) -> dict[str, Any]:
        now = time.time()
        if not force and self._nav_cache and now - self._nav_cache[0] < 60:
            return self._nav_cache[1]
        if not self._defaults:
            await self._refresh_device()
        resp = await self._http.get(WBI_NAV_URL, headers=self._headers())
        data = self._parse_json(resp, "导航接口")
        if data.get("code") != 0 and data.get("code") not in (-101, -400):
            raise UpstreamError(f"B 站导航接口异常: {data.get('message')}", code=int(data.get("code") or -1))
        self._nav_cache = (now, data)
        return data

    async def account_info(self) -> dict[str, Any]:
        nav = await self.nav(force=True)
        data = nav.get("data") or {}
        if not data.get("isLogin"):
            return {"loggedIn": False}
        return {
            "loggedIn": True,
            "mid": data.get("mid"),
            "name": data.get("uname"),
            "avatar": data.get("face"),
            "vip": bool((data.get("vipStatus") or 0) == 1),
            "vipLabel": (((data.get("vip_label") or {}).get("text")) or ""),
            "coin": data.get("money"),
            "level": (data.get("level_info") or {}).get("current_level"),
            "sign": data.get("sign"),
        }

    def _parse_json(self, resp: httpx.Response, what: str) -> Any:
        content_type = resp.headers.get("content-type", "")
        if resp.status_code == 412:
            raise RiskControlError()
        if "json" not in content_type:
            text = resp.text[:200].replace("\n", " ")
            if resp.status_code in (403, 412) or "风控" in text:
                raise RiskControlError()
            raise UpstreamError(f"{what}返回了非 JSON 响应 (HTTP {resp.status_code}): {text}")
        try:
            return resp.json()
        except json.JSONDecodeError as exc:
            raise UpstreamError(f"{what}返回的 JSON 无法解析") from exc

    def _raise_for_code(self, payload: dict[str, Any], what: str, *, allow_login_required: bool = False) -> None:
        code = int(payload.get("code") or 0)
        if code == 0:
            return
        message = payload.get("message") or payload.get("msg") or f"错误码 {code}"
        if code in (-352, -412):
            raise RiskControlError(f"{what}: {message}")
        if code in (-101, -400) and allow_login_required:
            raise LoginRequiredError()
        if code in (-404, 62002, 62004, 62012):
            raise NotFoundError(message, code=code)
        raise UpstreamError(f"{what}: {message}", code=code)

    async def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        wbi: bool = False,
        referer: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
        need_login: bool = False,
        allow_login_required: bool = False,
        what: str = "请求",
        retry_risk: bool = True,
    ) -> dict[str, Any] | list[Any]:
        if need_login and not self.logged_in:
            raise LoginRequiredError()
        if not self._defaults:
            await self._refresh_device()
        query = dict(params or {})
        if wbi:
            mixin = await self._ensure_wbi()
            query = wbi_sign(query, mixin)
        for attempt in range(2 if retry_risk else 1):
            resp = await self._http.get(url, params=query, headers=self._headers(referer, extra_headers))
            try:
                payload = self._parse_json(resp, what)
            except RiskControlError:
                if attempt == 0 and retry_risk:
                    await self._refresh_device(force=True)
                    continue
                raise
            if isinstance(payload, list):
                return payload
            if not isinstance(payload, dict):
                raise UpstreamError(f"{what}返回了无法处理的 JSON 响应")
            try:
                self._raise_for_code(payload, what, allow_login_required=allow_login_required)
            except RiskControlError:
                if attempt == 0 and retry_risk:
                    await self._refresh_device(force=True)
                    continue
                raise
            return payload
        raise RiskControlError()

    async def post_json(
        self,
        url: str,
        *,
        data: Mapping[str, Any] | None = None,
        files: Any = None,
        wbi: bool = False,
        referer: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
        need_login: bool = False,
        what: str = "请求",
    ) -> dict[str, Any]:
        if need_login and not self.logged_in:
            raise LoginRequiredError()
        query = {}
        if wbi:
            mixin = await self._ensure_wbi()
            query = wbi_sign({}, mixin)
        headers = self._headers(referer, extra_headers)
        csrf = self._user_cookies.get("bili_jct", "")
        payload = dict(data or {})
        if csrf:
            payload.setdefault("csrf", csrf)
        resp = await self._http.post(url, params=query, data=payload, files=files, headers=headers)
        body = self._parse_json(resp, what)
        self._raise_for_code(body, what, allow_login_required=True)
        return body

    async def get_external_json(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        what: str = "外部请求",
    ) -> dict[str, Any] | list[Any]:
        """Fetch an operator-configured public endpoint without Bili cookies."""
        try:
            _status, _final_url, _headers, body = await self._fetch_external(
                url,
                params=params,
                headers={"User-Agent": self._ua, "Accept": "application/json"},
                allowed_hosts=None,
                max_redirects=0,
            )
            return json.loads(body)
        except UnsafeUrl:
            raise
        except (httpx.HTTPError, json.JSONDecodeError, ValueError) as exc:
            raise UpstreamError(f"{what}请求失败") from exc

    async def get_external_redirect(
        self,
        url: str,
        *,
        allowed_hosts: tuple[str, ...],
        timeout: float | None = None,
    ) -> tuple[int, str | None]:
        status, _final_url, headers, _body = await self._fetch_external(
            url,
            headers={"User-Agent": self._ua, "Accept": "*/*"},
            allowed_hosts=allowed_hosts,
            max_redirects=0,
            max_bytes=1024,
            timeout=timeout,
            allow_redirect_response=True,
        )
        return status, headers.get("location")

    async def _fetch_external(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        allowed_hosts: tuple[str, ...] | None = None,
        max_redirects: int = _MAX_EXTERNAL_REDIRECTS,
        max_bytes: int = _MAX_EXTERNAL_BYTES,
        timeout: float | None = None,
        allow_redirect_response: bool = False,
    ) -> tuple[int, str, dict[str, str], bytes]:
        if max_redirects < 0 or max_bytes <= 0:
            raise ValueError("外部请求限制无效")
        current = str(url).strip()
        visited: set[str] = set()
        redirects = 0
        request_headers = {
            str(key): str(value)
            for key, value in (headers or {}).items()
            if str(key).casefold() not in {"cookie", "origin", "authorization"}
        }
        request_timeout = timeout or self.settings.request_timeout
        while True:
            parts, ip = await resolve_public_host(current, allowed_hosts=allowed_hosts)
            canonical = parts.geturl()
            if canonical in visited:
                raise UnsafeUrl("外部请求检测到循环重定向")
            visited.add(canonical)
            async with _pinned_client(parts, ip, request_timeout) as external:
                request = external.build_request(
                    "GET",
                    current,
                    params=params if redirects == 0 else None,
                    headers=request_headers,
                )
                response: httpx.Response | None = None
                try:
                    response = await external.send(request, stream=True)
                    status = response.status_code
                    response_headers = dict(response.headers)
                    if status in _REDIRECT_STATUS_CODES:
                        location = response_headers.get("location")
                        if not location:
                            raise UnsafeUrl("外部请求重定向缺少目标")
                        if allow_redirect_response:
                            return status, str(response.url), response_headers, b""
                        redirects += 1
                        if redirects > max_redirects:
                            raise UnsafeUrl("外部请求重定向次数过多")
                        current = urllib.parse.urljoin(current, location)
                        continue
                    if status < 200 or status >= 300:
                        raise httpx.HTTPStatusError(
                            f"external request returned {status}", request=response.request, response=response
                        )
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes(262144):
                        total += len(chunk)
                        if total > max_bytes:
                            raise UnsafeUrl("外部响应超过大小限制")
                        chunks.append(chunk)
                    return status, str(response.url), response_headers, b"".join(chunks)
                finally:
                    if response is not None:
                        await response.aclose()

    async def fetch_bytes(self, url: str, *, referer: str | None = None, timeout: float | None = None) -> bytes:
        headers = {"User-Agent": self._ua, "Accept": "*/*"}
        if referer:
            headers["Referer"] = referer
        _status, _final_url, _headers, body = await self._fetch_external(
            url,
            headers=headers,
            allowed_hosts=ALLOWED_MEDIA_HOSTS,
            timeout=timeout,
        )
        return body

    async def open_media(self, url: str, range_header: str | None = None) -> httpx.Response:
        headers = {
            "User-Agent": self._ua,
            "Referer": WWW_REFERER,
            "Origin": "https://www.bilibili.com",
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        }
        if range_header:
            headers["Range"] = range_header
        request = self._media_http.build_request("GET", url, headers=headers)
        return await self._media_http.send(request, stream=True)

    async def open_media_pinned(
        self,
        url: str,
        range_header: str | None = None,
        *,
        allowed_hosts: tuple[str, ...] | None = ALLOWED_MEDIA_HOSTS,
    ) -> _OwnedResponse:
        """Open one media hop using the DNS result used for the connection."""
        parts, ip = await resolve_public_host(url, allowed_hosts=allowed_hosts)
        headers = {
            "User-Agent": self._ua,
            "Referer": WWW_REFERER,
            "Origin": "https://www.bilibili.com",
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        }
        if range_header:
            headers["Range"] = range_header
        external = _pinned_client(parts, ip, 60.0)
        response: httpx.Response | None = None
        try:
            request = external.build_request("GET", url, headers=headers)
            response = await external.send(request, stream=True)
            return _OwnedResponse(response, external)
        except BaseException:
            if response is not None:
                await response.aclose()
            await _close_owned_client(external)
            raise

    async def head_media(self, url: str) -> httpx.Response:
        headers = {
            "User-Agent": self._ua,
            "Referer": WWW_REFERER,
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        }
        return await self._media_http.head(url, headers=headers)

    async def close(self) -> None:
        await self._http.aclose()
        await self._media_http.aclose()
