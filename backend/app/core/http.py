"""Polite async HTTP: per-host token buckets, retries, and a persistent response cache.

Rate limits are the real bottleneck of this tool (OpenAlex 8/s, Semantic Scholar 1/s,
arXiv 1 request per 3s), so the client is built around them rather than around retries.
"""

from __future__ import annotations

import asyncio
import hashlib
import random
import time
from typing import Any

import httpx
import orjson

from ..config import settings
from ..store import cache_get, cache_put
from . import activity

# host -> requests per second (sustained) ; burst handled separately
HOST_RATES: dict[str, float] = {
    "api.openalex.org": 8.0,
    "api.semanticscholar.org": 1.0,
    "api.crossref.org": 5.0,
    "www.ebi.ac.uk": 8.0,
    "export.arxiv.org": 0.32,  # arXiv asks for 1 request / 3s
    "eutils.ncbi.nlm.nih.gov": 3.0,  # NCBI cap without an API key
    "doaj.org": 2.0,
    "api.archives-ouvertes.fr": 2.0,
    "pub.orcid.org": 6.0,  # public API allows 24/s; stay polite
    "arxiv.org": 1.0,  # PDF downloads, separate from the export.arxiv.org API
    "api.unpaywall.org": 5.0,  # free OA location lookup, one call per DOI
    "query.wikidata.org": 1.0,  # SPARQL endpoint; one query covers up to 50 ISSNs
    # AI writers (one short completion per draft; the key rule is: never cached)
    "openrouter.ai": 2.0,
    "api.groq.com": 4.0,
    "integrate.api.nvidia.com": 4.0,
    "api.openai.com": 4.0,
}
DEFAULT_RATE = 2.0


class Bucket:
    """Token bucket. Waiters queue on the lock, which keeps bursts from stampeding."""

    def __init__(self, rate: float) -> None:
        self.rate = rate
        self.capacity = max(1.0, min(4.0, rate))
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def take(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return
                await asyncio.sleep((1.0 - self.tokens) / self.rate)


_buckets: dict[str, Bucket] = {}
_client: httpx.AsyncClient | None = None


def bucket_for(host: str) -> Bucket:
    if host not in _buckets:
        _buckets[host] = Bucket(HOST_RATES.get(host, DEFAULT_RATE))
    return _buckets[host]


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0),
            limits=httpx.Limits(max_connections=24, max_keepalive_connections=12),
            headers={"User-Agent": settings.user_agent, "Accept-Encoding": "gzip, deflate"},
            follow_redirects=True,
        )
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


class FetchError(RuntimeError):
    def __init__(self, url: str, status: int | None, detail: str,
                 retry_after: float | None = None) -> None:
        self.url, self.status, self.detail = url, status, detail
        self.retry_after = retry_after
        super().__init__(f"{status or 'ERR'} {url}: {detail}")


def _breaker_allow(host: str) -> bool:
    try:
        from ..autonomy import breaker

        return breaker.allow(host)
    except Exception:  # noqa: BLE001 — breaker storage must never break a fetch
        return True


def _breaker_record(host: str, ok: bool, error: str = "") -> None:
    try:
        from ..autonomy import breaker

        if ok:
            breaker.record_success(host)
        else:
            breaker.record_failure(host, error)
    except Exception:  # noqa: BLE001
        pass


def parse_retry_after_value(header: str | None) -> float | None:
    if not header:
        return None
    try:
        from ..autonomy.queue import parse_retry_after

        return parse_retry_after(header)
    except Exception:  # noqa: BLE001
        return None


def _retry_delay(header: str | None, attempt: int) -> float:
    try:
        from ..autonomy.queue import parse_retry_after

        parsed = parse_retry_after(header)
    except Exception:  # noqa: BLE001
        parsed = None
    if parsed is not None:
        return min(parsed, 60.0)
    if header:
        try:
            return min(float(header), 60.0)
        except ValueError:
            pass
    return 1.5 * (attempt + 1)


# httpx treats an explicit timeout=None as "no timeout", which is not what a caller
# passing no timeout means. Keep the client's own default unless one was requested.
_UNSET: Any = object()


async def send(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    timeout: Any = _UNSET,
    **kwargs: Any,
) -> httpx.Response:
    """One HTTP request, recorded in the run's live activity feed.

    Every harvester, enrichment pass and URL probe goes through here, so the run view
    can show the exact resources being read while the job runs.
    """
    started = time.monotonic()
    call: dict[str, Any] = {"params": params}
    if timeout is not _UNSET:
        call["timeout"] = timeout
    host = httpx.URL(url).host or ""
    try:
        from ..autonomy import health as api_health

        if not api_health.budget_allow(host):
            raise FetchError(url, None, f"daily API budget reached for {host}")
    except FetchError:
        raise
    except Exception:  # noqa: BLE001 — budget storage must never break a request
        api_health = None  # type: ignore[assignment]
    try:
        response = await client().request(method, url, **call, **kwargs)
    except httpx.HTTPError as exc:
        activity.record(
            url, params=params, method=method,
            ms=int((time.monotonic() - started) * 1000),
            error=type(exc).__name__,
        )
        raise
    try:
        if api_health is not None:
            api_health.budget_use(host)
    except Exception:  # noqa: BLE001
        pass
    activity.record(
        url, params=params, method=method, status=response.status_code,
        ms=int((time.monotonic() - started) * 1000),
    )
    return response


def _cache_key(url: str, params: dict[str, Any] | None) -> str:
    raw = url + "|" + orjson.dumps(params or {}, option=orjson.OPT_SORT_KEYS).decode()
    return hashlib.sha256(raw.encode()).hexdigest()


async def fetch(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    ttl: int | None = None,
    as_text: bool = False,
    retries: int = 2,
) -> tuple[Any, bool]:
    """GET url. Returns (parsed_body_or_text, was_cached). Raises FetchError."""
    key = _cache_key(url, params)
    ttl = settings.cache_ttl_seconds if ttl is None else ttl
    if ttl > 0:
        hit = cache_get(key, ttl)
        if hit is not None:
            activity.record(url, params=params, cached=True)
            return (hit if as_text else orjson.loads(hit)), True

    host = httpx.URL(url).host or ""
    if not _breaker_allow(host):
        raise FetchError(url, None, f"circuit open for {host}")
    limit = bucket_for(host)
    last_error = "unknown error"

    for attempt in range(retries + 1):
        await limit.take()
        try:
            response = await send("GET", url, params=params, headers=headers)
        except httpx.HTTPError as exc:  # timeouts, connection resets, DNS
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt == retries:
                _breaker_record(host, False, last_error)
                raise FetchError(url, None, last_error) from exc
            await asyncio.sleep(1.5 * (attempt + 1) + random.random())
            continue

        if response.status_code == 200:
            body = response.text
            if ttl > 0:
                cache_put(key, body)
            _breaker_record(host, True)
            return (body if as_text else orjson.loads(body)), False

        if response.status_code in (429, 500, 502, 503, 504):
            retry_after = response.headers.get("retry-after")
            delay = _retry_delay(retry_after, attempt)
            last_error = f"HTTP {response.status_code}"
            if attempt < retries:
                await asyncio.sleep(min(delay, 12.0) + random.random())
                continue

        snippet = response.text[:200].replace("\n", " ")
        if response.status_code >= 500:
            _breaker_record(host, False, last_error)
        raise FetchError(url, response.status_code, snippet or last_error,
                         retry_after=parse_retry_after_value(response.headers.get("retry-after")))

    _breaker_record(host, False, last_error)
    raise FetchError(url, None, last_error)


async def fetch_bytes(
    url: str, *, retries: int = 1, max_bytes: int | None = None, timeout: float | None = None
) -> bytes:
    """GET a binary resource (PDF). The caller caches extracted data, not the bytes.

    ``max_bytes`` skips oversized files: a 40 MB scanned PDF is not worth the download
    when we only read its first pages, and a skipped file costs nothing.
    """
    host = httpx.URL(url).host or ""
    if not _breaker_allow(host):
        raise FetchError(url, None, f"circuit open for {host}")
    limit = bucket_for(host)
    last_error = "unknown error"

    for attempt in range(retries + 1):
        await limit.take()
        try:
            response = await send("GET", url, timeout=timeout)
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt == retries:
                _breaker_record(host, False, last_error)
                raise FetchError(url, None, last_error) from exc
            await asyncio.sleep(1.5 * (attempt + 1) + random.random())
            continue

        if response.status_code == 200:
            _breaker_record(host, True)
            if max_bytes is not None and len(response.content) > max_bytes:
                return b""  # too large to read cheaply; not evidence of anything
            return response.content

        if response.status_code in (429, 500, 502, 503, 504):
            retry_after = response.headers.get("retry-after")
            delay = _retry_delay(retry_after, attempt)
            last_error = f"HTTP {response.status_code}"
            if attempt < retries:
                await asyncio.sleep(min(delay, 12.0) + random.random())
                continue

        snippet = response.text[:200].replace("\n", " ")
        if response.status_code >= 500:
            _breaker_record(host, False, last_error)
        raise FetchError(url, response.status_code, snippet or last_error,
                         retry_after=parse_retry_after_value(response.headers.get("retry-after")))

    _breaker_record(host, False, last_error)
    raise FetchError(url, None, last_error)


async def get_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    ttl: int | None = None,
    headers: dict[str, str] | None = None,
    retries: int = 2,
) -> tuple[dict[str, Any], bool]:
    data, cached = await fetch(url, params=params, ttl=ttl, headers=headers, retries=retries)
    if not isinstance(data, dict):
        raise FetchError(url, 200, "expected a JSON object")
    return data, cached


async def post_json(
    url: str,
    *,
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
    retries: int = 1,
) -> dict[str, Any]:
    """POST a JSON body and parse the reply. Never cached: a chat completion is a
    one-shot, billed event, and its answer must not be replayed from disk."""
    host = httpx.URL(url).host or ""
    if not _breaker_allow(host):
        raise FetchError(url, None, f"circuit open for {host}")
    limit = bucket_for(host)
    last_error = "unknown error"

    for attempt in range(retries + 1):
        await limit.take()
        try:
            response = await send("POST", url, json=body, headers=headers, timeout=timeout)
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt == retries:
                _breaker_record(host, False, last_error)
                raise FetchError(url, None, last_error) from exc
            await asyncio.sleep(1.0 * (attempt + 1))
            continue

        if 200 <= response.status_code < 300:
            try:
                data = orjson.loads(response.text)
            except orjson.JSONDecodeError as exc:
                raise FetchError(url, 200, "expected a JSON reply") from exc
            if not isinstance(data, dict):
                raise FetchError(url, 200, "expected a JSON reply")
            _breaker_record(host, True)
            return data

        if response.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            retry_after = response.headers.get("retry-after")
            delay = _retry_delay(retry_after, attempt)
            await asyncio.sleep(min(delay, 10.0))
            continue

        snippet = response.text[:300].replace("\n", " ")
        if response.status_code >= 500:
            _breaker_record(host, False, last_error)
        raise FetchError(url, response.status_code, snippet or last_error,
                         retry_after=parse_retry_after_value(response.headers.get("retry-after")))

    _breaker_record(host, False, last_error)
    raise FetchError(url, None, last_error)
