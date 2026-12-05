from __future__ import annotations

import asyncio
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from judol_scanner.models import AppConfig
from judol_scanner.normalizer import extract_root_domain, is_whitelisted, normalize_url

_DDG_BACKENDS = "duckduckgo,brave,yahoo,startpage,mojeek"

_ID_GAMBLING_FEED_RE = re.compile(
    r"(?:slot|gacor|togel|toto|maxwin|hoki|dewa|judi|judol|bet88|jp88|win88|zeus|"
    r"sbobet|bola88|poker88|domino|cuan|olympus|pragmatic|pgsoft|scatter|kakek|"
    r"raja88|sultan88|indo88|mpo\d+|qq\d+|rtp|bonus88|spin88|jackpot)",
    re.IGNORECASE,
)


@dataclass
class DiscoveredCandidate:
    url: str
    source: str
    query: str = ""
    title: str = ""
    snippet: str = ""


def _search_ddg_page_sync(query: str, max_results: int, page_num: int) -> list[dict[str, str]]:
    from ddgs import DDGS

    with DDGS(timeout=15) as ddgs:
        try:
            batch = ddgs.text(
                query,
                region="id-id",
                backend=_DDG_BACKENDS,
                max_results=max_results,
                page=page_num,
            )
        except Exception:
            try:
                batch = ddgs.text(
                    query,
                    region="id-id",
                    max_results=max_results,
                    page=page_num,
                )
            except Exception:
                return []
    out: list[dict[str, str]] = []
    for item in batch or []:
        href = str(item.get("href") or item.get("link") or item.get("url") or "").strip()
        if not href:
            continue
        out.append(
            {
                "href": href,
                "title": str(item.get("title") or "").strip(),
                "snippet": str(item.get("body") or item.get("snippet") or "").strip(),
            }
        )
    return out


async def iter_ddg(
    queries: list[str],
    limit_per_query: int = 40,
    pages: int = 2,
    whitelist: list[str] | None = None,
) -> AsyncIterator[DiscoveredCandidate]:
    whitelist = whitelist or []
    seen: set[str] = set()

    for query in queries:
        per_query_count = 0
        for page_num in range(1, pages + 1):
            try:
                raw_items = await asyncio.to_thread(
                    _search_ddg_page_sync, query, limit_per_query, page_num
                )
            except Exception:
                break
            if not raw_items:
                break
            new_in_page = 0
            for item in raw_items:
                norm = normalize_url(item["href"])
                if not norm or norm in seen or is_whitelisted(norm, whitelist):
                    continue
                seen.add(norm)
                new_in_page += 1
                per_query_count += 1
                yield DiscoveredCandidate(
                    url=norm,
                    source="ddg",
                    query=query,
                    title=item["title"],
                    snippet=item["snippet"],
                )
                if per_query_count >= limit_per_query:
                    break
            if new_in_page == 0 or per_query_count >= limit_per_query:
                break
        await asyncio.sleep(0.5)


async def iter_urlscan(
    queries: list[str],
    limit_per_query: int = 100,
    whitelist: list[str] | None = None,
    api_key: str | None = None,
) -> AsyncIterator[DiscoveredCandidate]:
    whitelist = whitelist or []
    key = api_key or os.environ.get("URLSCAN_API_KEY")
    headers = {"User-Agent": "judol-scanner/0.1"}
    if key:
        headers["API-Key"] = key
    seen_domains: set[str] = set()

    async with httpx.AsyncClient(timeout=25.0, headers=headers) as client:
        for query in queries:
            try:
                resp = await client.get(
                    "https://urlscan.io/api/v1/search/",
                    params={"q": query, "size": min(limit_per_query, 100)},
                )
                if resp.status_code != 200:
                    continue
                payload = resp.json()
            except Exception:
                continue

            for hit in payload.get("results", []):
                page = hit.get("page") or {}
                task = hit.get("task") or {}
                raw_url = str(page.get("url") or task.get("url") or "").strip()
                norm = normalize_url(raw_url)
                if not norm or is_whitelisted(norm, whitelist):
                    continue
                root = extract_root_domain(norm)
                if not root or root in seen_domains:
                    continue
                seen_domains.add(root)
                title = str(page.get("title") or "").strip()
                server = str(page.get("server") or "").strip()
                ip = str(page.get("ip") or "").strip()
                yield DiscoveredCandidate(
                    url=norm,
                    source="urlscan",
                    query=query,
                    title=title,
                    snippet=f"urlscan ip={ip} server={server}".strip(),
                )
            await asyncio.sleep(0.6)


async def iter_serpapi(
    queries: list[str],
    limit_per_query: int = 50,
    whitelist: list[str] | None = None,
    api_key: str | None = None,
) -> AsyncIterator[DiscoveredCandidate]:
    key = api_key or os.environ.get("SERPAPI_API_KEY")
    if not key:
        return
    whitelist = whitelist or []
    seen: set[str] = set()

    async with httpx.AsyncClient(timeout=20.0) as client:
        for query in queries:
            try:
                resp = await client.get(
                    "https://serpapi.com/search.json",
                    params={
                        "engine": "google",
                        "q": query,
                        "hl": "id",
                        "gl": "id",
                        "num": min(limit_per_query, 100),
                        "api_key": key,
                    },
                )
                if resp.status_code != 200:
                    continue
                payload = resp.json()
            except Exception:
                continue

            for item in payload.get("organic_results", []):
                norm = normalize_url(str(item.get("link") or ""))
                if norm and norm not in seen and not is_whitelisted(norm, whitelist):
                    seen.add(norm)
                    yield DiscoveredCandidate(
                        url=norm,
                        source="serpapi",
                        query=query,
                        title=str(item.get("title") or ""),
                        snippet=str(item.get("snippet") or ""),
                    )


async def iter_google_cse(
    queries: list[str],
    limit_per_query: int = 10,
    whitelist: list[str] | None = None,
    api_key: str | None = None,
    cx: str | None = None,
) -> AsyncIterator[DiscoveredCandidate]:
    key = api_key or os.environ.get("GOOGLE_CSE_API_KEY")
    engine_id = cx or os.environ.get("GOOGLE_CSE_CX")
    if not key or not engine_id:
        return
    whitelist = whitelist or []
    seen: set[str] = set()

    async with httpx.AsyncClient(timeout=20.0) as client:
        for query in queries:
            try:
                resp = await client.get(
                    "https://www.googleapis.com/customsearch/v1",
                    params={
                        "key": key,
                        "cx": engine_id,
                        "q": query,
                        "num": min(limit_per_query, 10),
                    },
                )
                if resp.status_code != 200:
                    continue
                payload = resp.json()
            except Exception:
                continue

            for item in payload.get("items", []):
                norm = normalize_url(str(item.get("link") or ""))
                if norm and norm not in seen and not is_whitelisted(norm, whitelist):
                    seen.add(norm)
                    yield DiscoveredCandidate(
                        url=norm,
                        source="google_cse",
                        query=query,
                        title=str(item.get("title") or ""),
                        snippet=str(item.get("snippet") or ""),
                    )


async def iter_crtsh(
    patterns: list[str],
    limit_per_pattern: int = 80,
    whitelist: list[str] | None = None,
) -> AsyncIterator[DiscoveredCandidate]:
    whitelist = whitelist or []
    seen_domains: set[str] = set()

    async with httpx.AsyncClient(timeout=40.0) as client:
        for pattern in patterns:
            entries = None
            for attempt in range(2):
                try:
                    resp = await client.get(
                        "https://crt.sh/",
                        params={"q": pattern, "output": "json"},
                        headers={"User-Agent": "judol-scanner/0.1"},
                    )
                    if resp.status_code == 200:
                        entries = resp.json()
                        break
                except Exception:
                    pass
                if attempt == 0:
                    await asyncio.sleep(1.5)
            if not entries:
                continue

            added = 0
            for entry in entries:
                if limit_per_pattern > 0 and added >= limit_per_pattern:
                    break
                name_value = str(entry.get("name_value") or "")
                for line in name_value.splitlines():
                    host = line.strip().lstrip("*.").lower()
                    if not host or "." not in host or " " in host:
                        continue
                    root = extract_root_domain(host)
                    if not root or root in seen_domains or is_whitelisted(host, whitelist):
                        continue
                    seen_domains.add(root)
                    norm = normalize_url(host)
                    if norm:
                        yield DiscoveredCandidate(url=norm, source="crtsh", query=pattern)
                        added += 1
                        if limit_per_pattern > 0 and added >= limit_per_pattern:
                            break
            await asyncio.sleep(1.0)


async def iter_public_feeds(
    feed_urls: list[str],
    limit: int = 300,
    indonesian_only: bool = True,
    whitelist: list[str] | None = None,
) -> AsyncIterator[DiscoveredCandidate]:
    """Stream public open-source gambling lists line-by-line and yield matches immediately."""
    whitelist = whitelist or []
    seen_domains: set[str] = set()
    emitted = 0

    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        for feed_url in feed_urls:
            feed_name = feed_url.rsplit("/", 1)[-1]
            try:
                async with client.stream(
                    "GET", feed_url, headers={"User-Agent": "judol-scanner/0.1"}
                ) as resp:
                    if resp.status_code != 200:
                        continue
                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip().lower()
                        if not line or line.startswith(("#", "!", "/")):
                            continue
                        if line.startswith("||") and line.endswith("^"):
                            line = line[2:-1]
                        parts = line.split()
                        host = (
                            parts[1]
                            if len(parts) == 2 and parts[0] in ("0.0.0.0", "127.0.0.1")
                            else parts[0]
                        )
                        if "." not in host:
                            continue
                        if indonesian_only and not _ID_GAMBLING_FEED_RE.search(host):
                            continue
                        root = extract_root_domain(host)
                        if not root or root in seen_domains or is_whitelisted(host, whitelist):
                            continue
                        seen_domains.add(root)
                        norm = normalize_url(host)
                        if norm:
                            emitted += 1
                            yield DiscoveredCandidate(
                                url=norm,
                                source="feeds",
                                query=feed_name,
                                snippet="Public community gambling blocklist",
                            )
                            if limit > 0 and emitted >= limit:
                                return
            except Exception:
                continue


async def stream_candidates(
    config: AppConfig,
    sources: list[str],
    queries: list[str] | None = None,
    ct_patterns: list[str] | None = None,
    limit: int = 500,
    all_feeds: bool = False,
    source_counts: dict[str, int] | None = None,
) -> AsyncIterator[DiscoveredCandidate]:
    """Run all selected discovery sources concurrently and yield each unique URL immediately."""
    active_queries = queries if queries is not None else list(config.discovery_queries)
    active_ct = ct_patterns if ct_patterns is not None else list(config.ct_patterns)
    active_urlscan = list(config.urlscan_queries)

    if not active_queries and config.keywords:
        active_queries = [k.pattern for k in config.keywords if k.enabled and k.type == "literal"][:10]

    unlimited = limit <= 0
    per_query = 50 if unlimited else max(25, min(60, limit // max(len(active_queries), 1) + 15))
    ddg_pages = 3 if (unlimited or limit >= 300) else 2
    per_ct = 0 if unlimited else max(40, limit // max(len(active_ct), 1) + 20)
    feed_limit = 0 if unlimited else max(200, limit)

    iterators: list[tuple[str, AsyncIterator[DiscoveredCandidate]]] = []
    for src in sources:
        src_clean = src.strip().lower()
        if source_counts is not None:
            source_counts.setdefault(src_clean, 0)
        if src_clean == "ddg" and active_queries:
            iterators.append(
                (src_clean, iter_ddg(active_queries, per_query, ddg_pages, config.whitelist_domains))
            )
        elif src_clean == "urlscan" and active_urlscan:
            iterators.append(
                (src_clean, iter_urlscan(active_urlscan, 100, config.whitelist_domains))
            )
        elif src_clean == "serpapi" and active_queries:
            iterators.append(
                (src_clean, iter_serpapi(active_queries, per_query, config.whitelist_domains))
            )
        elif src_clean == "google_cse" and active_queries:
            iterators.append(
                (src_clean, iter_google_cse(active_queries, 10, config.whitelist_domains))
            )
        elif src_clean == "crtsh" and active_ct:
            iterators.append(
                (src_clean, iter_crtsh(active_ct, per_ct, config.whitelist_domains))
            )
        elif src_clean == "feeds" and config.public_feeds:
            iterators.append(
                (
                    src_clean,
                    iter_public_feeds(
                        config.public_feeds,
                        limit=feed_limit,
                        indonesian_only=not all_feeds,
                        whitelist=config.whitelist_domains,
                    ),
                )
            )

    if not iterators:
        return

    queue: asyncio.Queue[tuple[str, DiscoveredCandidate | None]] = asyncio.Queue(maxsize=256)
    stop_event = asyncio.Event()

    async def _pump(src_name: str, aiter: AsyncIterator[DiscoveredCandidate]) -> None:
        try:
            async for item in aiter:
                if stop_event.is_set():
                    break
                await queue.put((src_name, item))
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            await queue.put((src_name, None))

    tasks = [asyncio.create_task(_pump(name, it)) for name, it in iterators]
    finished = 0
    seen: set[str] = set()
    yielded = 0

    try:
        while finished < len(tasks):
            src_name, item = await queue.get()
            if item is None:
                finished += 1
                continue
            if item.url in seen:
                continue
            seen.add(item.url)
            if source_counts is not None:
                source_counts[src_name] = source_counts.get(src_name, 0) + 1
            yielded += 1
            yield item
            if not unlimited and yielded >= limit:
                stop_event.set()
                break
    finally:
        stop_event.set()
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def discover_candidates(
    config: AppConfig,
    sources: list[str],
    queries: list[str] | None = None,
    ct_patterns: list[str] | None = None,
    limit: int = 500,
    all_feeds: bool = False,
) -> tuple[list[DiscoveredCandidate], dict[str, int]]:
    source_counts: dict[str, int] = {}
    collected: list[DiscoveredCandidate] = []
    async for cand in stream_candidates(
        config,
        sources=sources,
        queries=queries,
        ct_patterns=ct_patterns,
        limit=limit,
        all_feeds=all_feeds,
        source_counts=source_counts,
    ):
        collected.append(cand)
    return collected, source_counts
