from __future__ import annotations

import asyncio
import socket
import ssl
from dataclasses import dataclass, field

import dns.resolver
import httpx

from judol_scanner.models import AppConfig, ScanResult
from judol_scanner.normalizer import extract_host, extract_root_domain, is_whitelisted, normalize_url
from judol_scanner.scanner import PageScanner
from judol_scanner.storage import ScanStore


@dataclass
class PivotReport:
    target_domain: str
    a_records: list[str] = field(default_factory=list)
    ns_records: list[str] = field(default_factory=list)
    cname_records: list[str] = field(default_factory=list)
    tls_san_domains: list[str] = field(default_factory=list)
    crtsh_domains: list[str] = field(default_factory=list)
    link_domains: list[str] = field(default_factory=list)
    fingerprint_domains: list[str] = field(default_factory=list)
    # All pivoted domains enter the scan queue before entering any final list (Rule P3).
    queued_candidates: list[str] = field(default_factory=list)


def _resolve_dns_sync(host: str) -> tuple[list[str], list[str], list[str]]:
    resolver = dns.resolver.Resolver()
    resolver.lifetime = 5.0
    a_recs: list[str] = []
    ns_recs: list[str] = []
    cname_recs: list[str] = []

    for rtype, bucket in (("A", a_recs), ("NS", ns_recs), ("CNAME", cname_recs)):
        try:
            answers = resolver.resolve(host, rtype)
            for rdata in answers:
                bucket.append(str(rdata).rstrip("."))
        except Exception:
            continue
    return a_recs, ns_recs, cname_recs


def _fetch_tls_sans_sync(host: str, timeout: float = 6.0) -> list[str]:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    sans: list[str] = []
    try:
        with socket.create_connection((host, 443), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                cert = ssock.getpeercert()
                if not cert:
                    return []
                for field_type, value in cert.get("subjectAltName", ()):
                    if field_type == "DNS":
                        cleaned = value.lstrip("*.").lower()
                        if cleaned and cleaned not in sans:
                            sans.append(cleaned)
    except Exception:
        return []
    return sans


async def _fetch_crtsh_for_domain(root_domain: str, limit: int = 30) -> list[str]:
    domains: list[str] = []
    seen: set[str] = {root_domain}
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                "https://crt.sh/",
                params={"q": f"%.{root_domain}", "output": "json"},
                headers={"User-Agent": "judol-scanner/0.1"},
            )
            if resp.status_code != 200:
                return []
            for entry in resp.json():
                for line in str(entry.get("name_value") or "").splitlines():
                    host = line.strip().lstrip("*.").lower()
                    if host and "." in host and host not in seen:
                        seen.add(host)
                        domains.append(host)
                        if len(domains) >= limit:
                            return domains
    except Exception:
        return domains
    return domains


async def run_pivot(
    domain_or_url: str,
    config: AppConfig,
    pivots: list[str],
    store: ScanStore | None = None,
    use_js: bool = False,
) -> tuple[PivotReport, ScanResult | None]:
    host = extract_host(domain_or_url)
    root = extract_root_domain(host) or host
    report = PivotReport(target_domain=root)
    pivot_set = {p.strip().lower() for p in pivots}
    primary_scan: ScanResult | None = None

    if "dns" in pivot_set:
        a_recs, ns_recs, cname_recs = await asyncio.to_thread(_resolve_dns_sync, host)
        report.a_records = a_recs
        report.ns_records = ns_recs
        report.cname_records = cname_recs

    if "ssl" in pivot_set:
        sans = await asyncio.to_thread(_fetch_tls_sans_sync, host)
        report.tls_san_domains = [
            d for d in sans if extract_root_domain(d) != root and not is_whitelisted(d, config.whitelist_domains)
        ]
        report.crtsh_domains = await _fetch_crtsh_for_domain(root)

    if "links" in pivot_set or "redirect" in pivot_set or "fingerprint" in pivot_set:
        scanner = PageScanner(config, use_js=use_js)
        results = await scanner.scan_batch(
            [normalize_url(domain_or_url)],
            max_depth=0,
            source_label="pivot_seed",
        )
        if results:
            primary_scan = results[0]
            if store:
                store.upsert(primary_scan)
            related: list[str] = []
            for d in primary_scan.outbound_related_domains:
                if d != root and d not in related:
                    related.append(d)
            for hop in primary_scan.redirect_chain:
                hop_root = extract_root_domain(hop)
                if hop_root and hop_root != root and hop_root not in related:
                    related.append(hop_root)
            report.link_domains = related

            if "fingerprint" in pivot_set and store:
                report.fingerprint_domains = store.find_related_by_fingerprint(
                    root, primary_scan.fingerprints
                )

    candidates: list[str] = []
    seen_cand: set[str] = {root}
    for bucket in (
        report.link_domains,
        report.tls_san_domains,
        report.crtsh_domains,
        report.fingerprint_domains,
    ):
        for dom in bucket:
            cand_root = extract_root_domain(dom) or dom
            if not cand_root or cand_root in seen_cand:
                continue
            if is_whitelisted(dom, config.whitelist_domains):
                continue
            seen_cand.add(cand_root)
            norm = normalize_url(dom)
            if norm:
                candidates.append(norm)

    report.queued_candidates = candidates
    return report, primary_scan
