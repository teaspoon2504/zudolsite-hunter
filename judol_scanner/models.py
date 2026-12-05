from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

ScanMode = Literal["keyword", "keywordless", "hybrid"]
KeywordType = Literal["literal", "regex"]
VerdictType = Literal["clean", "review", "confirmed"]
RelationshipType = Literal[
    "direct",
    "mirror",
    "compromised",
    "affiliate",
    "shared_infra",
    "unknown",
]
ScanStatus = Literal[
    "discovered",
    "completed",
    "blocked",
    "isp_blocked",
    "error",
    "skipped_whitelist",
]
EvidenceSource = Literal["keyword", "heuristic", "context", "pivot"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class KeywordRule(BaseModel):
    pattern: str
    type: KeywordType = "literal"
    weight: int = Field(default=20, ge=1, le=100)
    enabled: bool = True


class ThresholdsConfig(BaseModel):
    review: int = Field(default=30, ge=1, le=100)
    confirmed: int = Field(default=60, ge=1, le=100)


class DefaultExportConfig(BaseModel):
    format: Literal["md", "csv", "json", "hosts", "adguard", "pihole", "aduankonten"] = "md"
    md_style: Literal["table", "list"] = "table"
    granularity: Literal["url", "domain"] = "url"
    include_relationships: list[str] = Field(default_factory=lambda: ["direct", "mirror"])


class LimitsConfig(BaseModel):
    max_depth: int = Field(default=2, ge=0, le=5)
    max_redirects: int = Field(default=5, ge=0, le=15)
    max_body_mb: float = Field(default=5.0, gt=0.1, le=50.0)
    timeout_seconds: float = Field(default=15.0, gt=1.0, le=120.0)
    requests_per_second_per_domain: float = Field(default=2.0, gt=0.1, le=50.0)
    max_workers: int = Field(default=20, ge=1, le=100)


class AppConfig(BaseModel):
    scan_mode: ScanMode = "hybrid"
    use_builtin_heuristics: bool = True
    thresholds: ThresholdsConfig = Field(default_factory=ThresholdsConfig)
    default_export: DefaultExportConfig = Field(default_factory=DefaultExportConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    discovery_queries: list[str] = Field(default_factory=list)
    urlscan_queries: list[str] = Field(
        default_factory=lambda: [
            'page.title:"slot gacor"',
            'page.title:"rtp live"',
            'page.title:"link alternatif" AND page.title:"slot"',
            'page.title:"togel online"',
            'page.title:"maxwin"',
            'page.title:"daftar slot"',
            'page.title:"pragmatic play"',
        ]
    )
    public_feeds: list[str] = Field(
        default_factory=lambda: [
            "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/domains/gambling.onlydomains.txt",
        ]
    )
    ct_patterns: list[str] = Field(
        default_factory=lambda: [
            "%slotgacor%",
            "%maxwin%",
            "%slot88%",
            "%gacor88%",
            "%hoki88%",
            "%jp88%",
            "%togel%",
            "%scatter%",
            "%zeus88%",
        ]
    )
    keywords: list[KeywordRule] = Field(default_factory=list)
    whitelist_domains: list[str] = Field(default_factory=list)
    negative_context_phrases: list[str] = Field(default_factory=list)


class EvidenceItem(BaseModel):
    rule_id: str
    source: EvidenceSource
    weight: int
    detail: str


class FingerprintData(BaseModel):
    favicon_sha256: str | None = None
    template_hash: str | None = None
    livechat_ids: list[str] = Field(default_factory=list)
    analytics_ids: list[str] = Field(default_factory=list)
    contact_handles: list[str] = Field(default_factory=list)


class PageExtract(BaseModel):
    target_url: str
    final_url: str
    http_status: int | None = None
    redirect_chain: list[str] = Field(default_factory=list)
    title: str = ""
    meta_description: str = ""
    meta_keywords: str = ""
    body_text: str = ""
    anchor_texts: list[str] = Field(default_factory=list)
    outbound_urls: list[str] = Field(default_factory=list)
    amp_url: str | None = None
    iframe_srcs: list[str] = Field(default_factory=list)
    form_actions: list[str] = Field(default_factory=list)
    action_links: list[str] = Field(default_factory=list)
    cloaking_detected: bool = False
    cloaking_detail: str | None = None
    fingerprints: FingerprintData = Field(default_factory=FingerprintData)


class ScanResult(BaseModel):
    first_seen_at: str = Field(default_factory=utc_now_iso)
    last_seen_at: str = Field(default_factory=utc_now_iso)
    url: str
    final_url: str | None = None
    root_domain: str
    status: ScanStatus = "completed"
    http_status: int | None = None
    title: str = ""
    scan_mode: ScanMode = "hybrid"
    score: int = Field(default=0, ge=0, le=100)
    verdict: VerdictType = "clean"
    relationship_type: RelationshipType = "unknown"
    discovered_from: list[str] = Field(default_factory=list)
    redirect_chain: list[str] = Field(default_factory=list)
    outbound_related_domains: list[str] = Field(default_factory=list)
    fingerprints: FingerprintData = Field(default_factory=FingerprintData)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    error: str | None = None
