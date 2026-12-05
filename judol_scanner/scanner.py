from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections.abc import AsyncIterator, Callable
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from judol_scanner.heuristics import evaluate_offline_candidate, evaluate_page
from judol_scanner.models import (
    AppConfig,
    FingerprintData,
    PageExtract,
    ScanMode,
    ScanResult,
)
from judol_scanner.normalizer import (
    extract_root_domain,
    is_whitelisted,
    normalize_url,
)

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
CRAWLER_USER_AGENT = (
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
)

_BLOCK_STATUS_CODES = {403, 429}
_CAPTCHA_MARKERS = (
    "cf-turnstile",
    "g-recaptcha",
    "h-captcha",
    "verify you are human",
    "attention required! | cloudflare",
    "just a moment...",
    "ddos-guard",
    "checking your browser",
    "please complete the security check",
)

_META_REFRESH_RE = re.compile(
    r"^\s*\d+\s*;\s*url\s*=\s*['\"]?([^'\";\s]+)['\"]?",
    re.IGNORECASE,
)
_JS_REDIRECT_RE = re.compile(
    r"(?:window|top|self)\.location(?:\.href)?\s*=\s*['\"](https?://[^'\"]+)['\"]"
    r"|location\.replace\(\s*['\"](https?://[^'\"]+)['\"]\s*\)",
    re.IGNORECASE,
)

_LIVECHAT_RES = (
    re.compile(r"embed\.tawk\.to/([a-zA-Z0-9]+)/", re.IGNORECASE),
    re.compile(r"livechatinc\.com.*?license['\"]?\s*[:=]\s*['\"]?(\d+)", re.IGNORECASE),
    re.compile(r"CRISP_WEBSITE_ID\s*=\s*['\"]([a-zA-Z0-9-]+)['\"]", re.IGNORECASE),
)
_ANALYTICS_RES = (
    re.compile(r"\b(G-[A-Z0-9]{6,12}|UA-\d{4,10}-\d{1,4}|GTM-[A-Z0-9]{4,10})\b"),
)
_CONTACT_RES = (
    re.compile(r"(?:wa\.me/|api\.whatsapp\.com/send\?phone=)(\d{8,16})", re.IGNORECASE),
    re.compile(r"(?:t\.me|telegram\.me)/([a-zA-Z0-9_]{4,32})", re.IGNORECASE),
)
_ACTION_ANCHOR_RE = re.compile(
    r"(?:daftar|register|login|masuk|link\s*alternatif|rtp|deposit|promo|klaim)",
    re.IGNORECASE,
)


_ISP_BLOCK_HOST_MARKERS = (
    "internetpositif",
    "trustpositif",
    "aduankonten",
    "blockpage",
    "internetbaik",
    "mercusuar.uzone.id",
    "lamanlabuh",
    "xl.co.id",
    "axiata",
)
_ISP_BLOCK_BODY_MARKERS = (
    "internet positif",
    "trustpositif",
    "trust positif",
    "situs diblokir",
    "akses diblokir",
    "undang-undang nomor 19 tahun 2016",
    "peraturan menteri komunikasi dan informatika",
    "kementerian komunikasi dan informatika",
    "kementerian komunikasi dan digital",
    "aduankonten.id",
    "internet baik",
)


def _is_isp_blocked_response(final_url: str, body_preview: str) -> bool:
    host = (urlsplit(final_url).hostname or "").lower()
    if any(marker in host for marker in _ISP_BLOCK_HOST_MARKERS):
        return True
    lowered = body_preview[:10000].lower()
    if len(body_preview) < 35000 and any(marker in lowered for marker in _ISP_BLOCK_BODY_MARKERS):
        if any(k in lowered for k in ("diblokir", "blokir", "block", "trustpositif", "internet positif")):
            return True
    return False


def _is_blocked_response(status_code: int, headers: httpx.Headers, body_preview: str) -> bool:
    if status_code in _BLOCK_STATUS_CODES:
        return True
    if headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    lowered = body_preview[:8000].lower()
    if status_code in (401, 503) and any(marker in lowered for marker in _CAPTCHA_MARKERS):
        return True
    if any(marker in lowered for marker in _CAPTCHA_MARKERS):
        # Confirm it is a gate page (short body) rather than an article mentioning captcha.
        if len(body_preview) < 15000:
            return True
    return False


def _extract_client_redirect(html: str, current_url: str) -> str | None:
    soup = BeautifulSoup(html[:16000], "lxml")
    for meta in soup.find_all("meta", attrs={"http-equiv": re.compile(r"^refresh$", re.I)}):
        content = str(meta.get("content") or "")
        match = _META_REFRESH_RE.search(content)
        if match:
            target = normalize_url(urljoin(current_url, match.group(1)))
            if target and target != current_url:
                return target
    if len(html) < 25000:
        js_match = _JS_REDIRECT_RE.search(html)
        if js_match:
            raw_target = js_match.group(1) or js_match.group(2)
            target = normalize_url(urljoin(current_url, raw_target))
            if target and target != current_url:
                return target
    return None


def parse_html_to_extract(
    target_url: str,
    final_url: str,
    http_status: int | None,
    redirect_chain: list[str],
    html: str,
) -> PageExtract:
    soup = BeautifulSoup(html, "lxml")

    title = soup.title.get_text(" ", strip=True) if soup.title else ""

    meta_desc = ""
    meta_kw = ""
    for meta in soup.find_all("meta"):
        name = str(meta.get("name") or meta.get("property") or "").lower()
        content = str(meta.get("content") or "").strip()
        if not content:
            continue
        if name in ("description", "og:description") and not meta_desc:
            meta_desc = content
        elif name == "keywords" and not meta_kw:
            meta_kw = content

    amp_url: str | None = None
    amp_link = soup.find("link", rel=lambda v: v and "amphtml" in (v if isinstance(v, list) else [v]))
    if amp_link and amp_link.get("href"):
        amp_url = normalize_url(urljoin(final_url, str(amp_link["href"])))

    favicon_url: str | None = None
    icon_link = soup.find("link", rel=lambda v: v and any("icon" in str(x).lower() for x in (v if isinstance(v, list) else [v])))
    if icon_link and icon_link.get("href"):
        favicon_url = normalize_url(urljoin(final_url, str(icon_link["href"])))

    iframe_srcs: list[str] = []
    for iframe in soup.find_all("iframe", src=True):
        resolved = normalize_url(urljoin(final_url, str(iframe["src"])))
        if resolved:
            iframe_srcs.append(resolved)

    form_actions: list[str] = []
    for form in soup.find_all("form", action=True):
        resolved = normalize_url(urljoin(final_url, str(form["action"])))
        if resolved:
            form_actions.append(resolved)

    anchor_texts: list[str] = []
    outbound_urls: list[str] = []
    action_links: list[str] = []
    seen_outbound: set[str] = set()
    seen_actions: set[str] = set()
    final_root = extract_root_domain(final_url)

    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        resolved = normalize_url(urljoin(final_url, href))
        if not resolved:
            continue
        text = a.get_text(" ", strip=True)
        if text:
            anchor_texts.append(text[:120])
        if _ACTION_ANCHOR_RE.search(text) or _ACTION_ANCHOR_RE.search(urlsplit(resolved).path):
            if resolved not in seen_actions:
                seen_actions.add(resolved)
                action_links.append(resolved)
        link_root = extract_root_domain(resolved)
        if link_root and link_root != final_root and resolved not in seen_outbound:
            seen_outbound.add(resolved)
            outbound_urls.append(resolved)

    # Extract livechat, analytics, and contact handles before removing script tags.
    livechat_ids: list[str] = []
    for pattern in _LIVECHAT_RES:
        for hit in pattern.findall(html):
            if hit not in livechat_ids:
                livechat_ids.append(hit)

    analytics_ids: list[str] = []
    for pattern in _ANALYTICS_RES:
        for hit in pattern.findall(html):
            if hit not in analytics_ids:
                analytics_ids.append(hit)

    contact_handles: list[str] = []
    for pattern in _CONTACT_RES:
        for hit in pattern.findall(html):
            if hit not in contact_handles:
                contact_handles.append(hit)

    # Structural template hash based on top-level tag skeleton (first 120 elements).
    skeleton_tags = [tag.name for tag in soup.find_all(True)[:120]]
    template_hash = (
        hashlib.sha256(" ".join(skeleton_tags).encode("utf-8")).hexdigest()[:16]
        if skeleton_tags
        else None
    )

    for noisy in soup(["script", "style", "noscript", "svg"]):
        noisy.decompose()
    body_text = soup.get_text(" ", strip=True)

    favicon_hash = (
        hashlib.sha256(favicon_url.encode("utf-8")).hexdigest()[:16]
        if favicon_url
        else None
    )

    return PageExtract(
        target_url=target_url,
        final_url=final_url,
        http_status=http_status,
        redirect_chain=redirect_chain,
        title=title,
        meta_description=meta_desc,
        meta_keywords=meta_kw,
        body_text=body_text,
        anchor_texts=anchor_texts,
        outbound_urls=outbound_urls,
        amp_url=amp_url,
        iframe_srcs=iframe_srcs,
        form_actions=form_actions,
        action_links=action_links,
        fingerprints=FingerprintData(
            favicon_sha256=favicon_hash,
            template_hash=template_hash,
            livechat_ids=livechat_ids[:10],
            analytics_ids=analytics_ids[:10],
            contact_handles=contact_handles[:10],
        ),
    )


class DomainRateLimiter:
    def __init__(self, requests_per_second: float) -> None:
        self._interval = 1.0 / max(requests_per_second, 0.1)
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_hit: dict[str, float] = {}

    async def wait(self, domain: str) -> None:
        lock = self._locks.setdefault(domain, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            prev = self._last_hit.get(domain, 0.0)
            wait_for = self._interval - (now - prev)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_hit[domain] = time.monotonic()


class PageScanner:
    def __init__(
        self,
        config: AppConfig,
        use_js: bool = False,
        check_cloaking: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self.use_js = use_js
        self.check_cloaking = check_cloaking
        self._transport = transport
        self._rate_limiter = DomainRateLimiter(config.limits.requests_per_second_per_domain)
        self._max_bytes = int(config.limits.max_body_mb * 1024 * 1024)

    async def _fetch_once(
        self,
        client: httpx.AsyncClient,
        url: str,
        user_agent: str,
        referer: str | None = None,
    ) -> tuple[str, int | None, list[str], str, bool]:
        """Follow redirects manually up to max_redirects with streaming size limit.

        Returns (final_url, status_code, redirect_chain, html_text, is_blocked).
        """
        current = url
        chain = [current]
        seen = {current}
        headers = {
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        if referer:
            headers["Referer"] = referer

        for _ in range(self.config.limits.max_redirects + 1):
            domain = extract_root_domain(current) or "unknown"
            await self._rate_limiter.wait(domain)

            async with client.stream("GET", current, headers=headers, follow_redirects=False) as resp:
                status = resp.status_code

                if status in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location:
                        return current, status, chain, "", False
                    nxt = normalize_url(urljoin(current, location))
                    if not nxt or nxt in seen or len(chain) > self.config.limits.max_redirects:
                        return current, status, chain, "", False
                    seen.add(nxt)
                    chain.append(nxt)
                    current = nxt
                    continue

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    chunks.append(chunk)
                    total += len(chunk)
                    if total >= self._max_bytes:
                        break
                raw_bytes = b"".join(chunks)
                encoding = resp.encoding or "utf-8"
                body = raw_bytes.decode(encoding, errors="replace")

                if _is_blocked_response(status, resp.headers, body):
                    return current, status, chain, "", True

                # Follow meta-refresh or simple JS redirect if still within hop budget.
                if len(chain) <= self.config.limits.max_redirects:
                    client_next = _extract_client_redirect(body, current)
                    if client_next and client_next not in seen:
                        seen.add(client_next)
                        chain.append(client_next)
                        current = client_next
                        continue

                return current, status, chain, body, False

        return current, None, chain, "", False

    async def _fetch_with_playwright(self, url: str) -> tuple[str, int | None, list[str], str, bool]:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Flag --js memerlukan Playwright. Pasang dengan: "
                "uv pip install 'judol-scanner[js]' && playwright install chromium"
            ) from exc

        chain = [url]
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                user_agent=BROWSER_USER_AGENT,
                ignore_https_errors=True,
            )
            page = await context.new_page()
            await page.route(
                "**/*.{png,jpg,jpeg,gif,webp,woff,woff2,mp4,webm,mp3}",
                lambda route: route.abort(),
            )
            try:
                response = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=int(self.config.limits.timeout_seconds * 1000),
                )
                await page.wait_for_timeout(1200)
                final_url = normalize_url(page.url) or url
                if final_url != url:
                    chain.append(final_url)
                status = response.status if response else None
                html = await page.content()
                blocked = False
                if status in _BLOCK_STATUS_CODES:
                    blocked = True
                elif any(m in html[:8000].lower() for m in _CAPTCHA_MARKERS) and len(html) < 15000:
                    blocked = True
                return final_url, status, chain, html, blocked
            finally:
                await context.close()
                await browser.close()

    async def scan_one(
        self,
        client: httpx.AsyncClient,
        raw_url: str,
        mode: ScanMode | None = None,
        discovered_from: list[str] | None = None,
        metadata: dict[str, str] | None = None,
    ) -> tuple[ScanResult, list[str]]:
        """Scan a single URL and return (ScanResult, candidate_expansion_urls)."""
        active_mode: ScanMode = mode or self.config.scan_mode
        url = normalize_url(raw_url)
        root = extract_root_domain(url)
        meta = metadata or {}

        if not url or not root:
            return (
                ScanResult(
                    url=raw_url,
                    root_domain=root or raw_url,
                    status="error",
                    scan_mode=active_mode,
                    discovered_from=discovered_from or [],
                    error="URL tidak valid",
                ),
                [],
            )

        if is_whitelisted(url, self.config.whitelist_domains):
            return (
                ScanResult(
                    url=url,
                    final_url=url,
                    root_domain=root,
                    status="skipped_whitelist",
                    scan_mode=active_mode,
                    verdict="clean",
                    discovered_from=discovered_from or [],
                ),
                [],
            )

        try:
            if self.use_js:
                final_url, status_code, chain, html, blocked = await self._fetch_with_playwright(url)
            else:
                final_url, status_code, chain, html, blocked = await self._fetch_once(
                    client, url, user_agent=BROWSER_USER_AGENT
                )
        except Exception as exc:
            err_text = f"{type(exc).__name__}: {exc}"
            offline_res = evaluate_offline_candidate(
                target_url=url,
                status="error",
                config=self.config,
                mode=active_mode,
                title=meta.get("title", ""),
                snippet=meta.get("snippet", ""),
                source=meta.get("source", ""),
                discovered_from=discovered_from,
                error=err_text,
            )
            return offline_res, []

        if blocked:
            offline_res = evaluate_offline_candidate(
                target_url=url,
                status="blocked",
                config=self.config,
                mode=active_mode,
                title=meta.get("title", ""),
                snippet=meta.get("snippet", ""),
                source=meta.get("source", ""),
                discovered_from=discovered_from,
                error="Terblokir CAPTCHA atau proteksi akses (HTTP 403/429)",
            )
            offline_res.http_status = status_code
            offline_res.final_url = final_url
            offline_res.redirect_chain = chain
            return offline_res, []

        if _is_isp_blocked_response(final_url or url, html):
            offline_res = evaluate_offline_candidate(
                target_url=url,
                status="isp_blocked",
                config=self.config,
                mode=active_mode,
                title=meta.get("title", ""),
                snippet=meta.get("snippet", ""),
                source=meta.get("source", ""),
                discovered_from=discovered_from,
                error=f"Dialihkan ke halaman blokir ISP ({final_url or url})",
            )
            offline_res.http_status = status_code
            offline_res.final_url = final_url
            offline_res.redirect_chain = chain
            return offline_res, []

        if final_url and is_whitelisted(final_url, self.config.whitelist_domains):
            return (
                ScanResult(
                    url=url,
                    final_url=final_url,
                    root_domain=root,
                    status="skipped_whitelist",
                    http_status=status_code,
                    scan_mode=active_mode,
                    redirect_chain=chain,
                    discovered_from=discovered_from or [],
                ),
                [],
            )

        extract = parse_html_to_extract(
            target_url=url,
            final_url=final_url or url,
            http_status=status_code,
            redirect_chain=chain,
            html=html,
        )

        # Optional cloaking check: compare against Googlebot UA + search engine Referer.
        if self.check_cloaking and not self.use_js:
            try:
                bot_final, bot_status, _, bot_html, bot_blocked = await self._fetch_once(
                    client,
                    url,
                    user_agent=CRAWLER_USER_AGENT,
                    referer="https://www.google.com/",
                )
                if not bot_blocked and bot_html:
                    bot_extract = parse_html_to_extract(
                        target_url=url,
                        final_url=bot_final or url,
                        http_status=bot_status,
                        redirect_chain=[url, bot_final] if bot_final != url else [url],
                        html=bot_html,
                    )
                    browser_eval = evaluate_page(extract, self.config, mode=active_mode)
                    bot_eval = evaluate_page(bot_extract, self.config, mode=active_mode)
                    if (
                        extract_root_domain(bot_final) != extract_root_domain(final_url)
                        or (bot_eval.score - browser_eval.score >= 25)
                        or (browser_eval.score - bot_eval.score >= 25)
                    ):
                        # Keep whichever extract shows the richer gambling evidence, flagged as cloaked.
                        if bot_eval.score > browser_eval.score:
                            extract = bot_extract
                        extract.cloaking_detected = True
                        extract.cloaking_detail = (
                            f"Cloaking terdeteksi: skor browser={browser_eval.score} "
                            f"vs crawler/referer={bot_eval.score}"
                        )
            except Exception:
                pass

        result = evaluate_page(
            extract,
            self.config,
            mode=active_mode,
            discovered_from=discovered_from,
        )

        # Gather high-signal expansion URLs if this page is confirmed or review.
        expansion: list[str] = []
        if result.verdict in ("confirmed", "review"):
            candidates: list[str] = []
            if extract.amp_url and extract_root_domain(extract.amp_url) != root:
                candidates.append(extract.amp_url)
            if final_url and extract_root_domain(final_url) != root:
                candidates.append(final_url)
            candidates.extend(extract.action_links[:10])
            for out_url in extract.outbound_urls[:20]:
                if extract_root_domain(out_url) in result.outbound_related_domains:
                    candidates.append(out_url)
            seen_exp: set[str] = {url, final_url}
            for cand in candidates:
                norm_c = normalize_url(cand)
                if norm_c and norm_c not in seen_exp and not is_whitelisted(norm_c, self.config.whitelist_domains):
                    seen_exp.add(norm_c)
                    expansion.append(norm_c)

        return result, expansion

    async def scan_batch(
        self,
        seed_urls: list[str],
        mode: ScanMode | None = None,
        max_depth: int | None = None,
        source_label: str = "manual",
        on_result: Callable[[ScanResult], None] | None = None,
        candidate_meta: dict[str, dict[str, str]] | None = None,
    ) -> list[ScanResult]:
        depth_limit = self.config.limits.max_depth if max_depth is None else max_depth
        semaphore = asyncio.Semaphore(self.config.limits.max_workers)
        timeout = httpx.Timeout(self.config.limits.timeout_seconds)
        meta_map = candidate_meta or {}

        visited: set[str] = set()
        results: list[ScanResult] = []
        current_layer: list[tuple[str, str]] = []

        for raw in seed_urls:
            norm = normalize_url(raw)
            if norm and norm not in visited:
                visited.add(norm)
                origin = meta_map.get(norm, {}).get("source") or source_label
                current_layer.append((norm, origin))

        client_kwargs: dict = {
            "timeout": timeout,
            "verify": False,
            "http2": self._transport is None,
            "limits": httpx.Limits(
                max_connections=self.config.limits.max_workers * 2,
                max_keepalive_connections=self.config.limits.max_workers,
            ),
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            for depth in range(depth_limit + 1):
                if not current_layer:
                    break

                next_layer: list[tuple[str, str]] = []

                async def _worker(target_url: str, origin: str) -> tuple[ScanResult, list[str]]:
                    async with semaphore:
                        return await self.scan_one(
                            client,
                            target_url,
                            mode=mode,
                            discovered_from=[origin],
                            metadata=meta_map.get(target_url),
                        )

                tasks = [_worker(u, orig) for u, orig in current_layer]
                for coro in asyncio.as_completed(tasks):
                    res, expansion = await coro
                    results.append(res)
                    if on_result:
                        on_result(res)
                    if depth < depth_limit:
                        for exp_url in expansion:
                            if exp_url not in visited:
                                visited.add(exp_url)
                                next_layer.append((exp_url, res.url))

                current_layer = next_layer

        return results

    async def scan_stream(
        self,
        candidate_stream: AsyncIterator[tuple[str, str, dict[str, str]]],
        mode: ScanMode | None = None,
        max_depth: int | None = None,
        on_discovered: Callable[[str, str, dict[str, str]], bool] | None = None,
        on_result: Callable[[ScanResult], None] | None = None,
        should_skip: Callable[[str], bool] | None = None,
    ) -> list[ScanResult]:
        """Consume candidates in real time: persist each discovery immediately and scan concurrently.

        Each item from candidate_stream is (url, source_label, metadata_dict).
        """
        depth_limit = self.config.limits.max_depth if max_depth is None else max_depth
        timeout = httpx.Timeout(self.config.limits.timeout_seconds)
        worker_count = self.config.limits.max_workers

        # Queue entries: (url, depth, origin, metadata)
        queue: asyncio.Queue[tuple[str, int, str, dict[str, str]]] = asyncio.Queue()
        visited: set[str] = set()
        results: list[ScanResult] = []
        producer_done = False

        client_kwargs: dict = {
            "timeout": timeout,
            "verify": False,
            "http2": self._transport is None,
            "limits": httpx.Limits(
                max_connections=worker_count * 2,
                max_keepalive_connections=worker_count,
            ),
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        async with httpx.AsyncClient(**client_kwargs) as client:

            async def _enqueue(url: str, depth: int, origin: str, meta: dict[str, str]) -> None:
                norm = normalize_url(url)
                if not norm or norm in visited:
                    return
                visited.add(norm)
                if on_discovered:
                    on_discovered(norm, origin, meta)
                if should_skip and should_skip(norm):
                    return
                await queue.put((norm, depth, origin, meta))

            async def _producer() -> None:
                nonlocal producer_done
                try:
                    async for raw_url, origin, meta in candidate_stream:
                        await _enqueue(raw_url, 0, origin, meta)
                finally:
                    producer_done = True

            async def _worker() -> None:
                while True:
                    try:
                        url, depth, origin, meta = await asyncio.wait_for(queue.get(), timeout=0.4)
                    except asyncio.TimeoutError:
                        if producer_done and queue.empty():
                            return
                        continue

                    try:
                        res, expansion = await self.scan_one(
                            client,
                            url,
                            mode=mode,
                            discovered_from=[origin],
                            metadata=meta,
                        )
                        results.append(res)
                        if on_result:
                            on_result(res)
                        if depth < depth_limit:
                            for exp_url in expansion:
                                await _enqueue(exp_url, depth + 1, res.url, {"source": res.url})
                    finally:
                        queue.task_done()

            producer_task = asyncio.create_task(_producer())
            worker_tasks = [asyncio.create_task(_worker()) for _ in range(worker_count)]

            try:
                await producer_task
                await queue.join()
            finally:
                producer_done = True
                if not producer_task.done():
                    producer_task.cancel()
                for wt in worker_tasks:
                    if not wt.done():
                        wt.cancel()
                await asyncio.gather(producer_task, *worker_tasks, return_exceptions=True)

        return results
