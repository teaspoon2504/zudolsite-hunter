from __future__ import annotations

import re
from urllib.parse import urlsplit

from judol_scanner.models import (
    AppConfig,
    EvidenceItem,
    PageExtract,
    RelationshipType,
    ScanMode,
    ScanResult,
    VerdictType,
)
from judol_scanner.normalizer import (
    build_searchable_variants,
    extract_root_domain,
    is_institutional_domain,
    is_whitelisted,
)

_PAYMENT_TERMS = (
    "bca",
    "bri",
    "bni",
    "mandiri",
    "cimb",
    "danamon",
    "permata",
    "dana",
    "ovo",
    "gopay",
    "linkaja",
    "shopeepay",
    "qris",
    "pulsa",
)

_TRANSACTION_TERMS = (
    "deposit",
    "withdraw",
    "wd ",
    "depo ",
    "minimal deposit",
    "tanpa potongan",
    "bonus new member",
    "cashback",
    "rollingan",
)

_AUTH_ACTION_TERMS = (
    "daftar",
    "register",
    "login",
    "masuk",
    "link alternatif",
    "claim bonus",
    "klaim bonus",
)

_MIRROR_ACTION_PATH_RE = re.compile(
    r"^/(?:register|daftar|login|masuk|deposit|promo|promosi|slot|togel|rtp|link-?alternatif)/?$",
    re.IGNORECASE,
)

_GAMBLING_PATH_RE = re.compile(
    r"/(?:slot|gacor|togel|casino|livecasino|sbobet|rtp|maxwin|promo|promosi|register|daftar|deposit|link-?alternatif|amp)\b",
    re.IGNORECASE,
)

_GAMBLING_DOMAIN_STEMS = (
    "slot",
    "gacor",
    "maxwin",
    "togel",
    "toto",
    "jp88",
    "bet88",
    "win88",
    "hoki88",
    "dewa",
    "zeus",
    "olympus",
    "scatter",
    "pragmatic",
    "pgsoft",
    "sbobet",
    "joker123",
    "casino",
    "judol",
    "cuan88",
    "jackpot",
    "rtp",
)

_ABUSE_TLDS = (
    ".xyz",
    ".top",
    ".site",
    ".online",
    ".vip",
    ".click",
    ".live",
    ".fun",
    ".bet",
    ".casino",
    ".cfd",
    ".sbs",
    ".icu",
    ".pro",
    ".shop",
    ".buzz",
)

_GAME_PROVIDER_RE = re.compile(
    r"(?:pragmatic|pgsoft|pg-?soft|habanero|spadegaming|joker123|microgaming|playtech|sbobet|evolution|sexygaming|ioncasino|idnplay|idnpoker|slot|casino|togel)",
    re.IGNORECASE,
)

# Built-in baseline phrases separated from custom user keywords for keywordless mode.
_BASELINE_PHRASES: tuple[tuple[str, int], ...] = (
    ("slot gacor", 25),
    ("rtp live", 20),
    ("link alternatif", 15),
    ("maxwin", 20),
    ("scatter hitam", 25),
    ("pola gacor", 20),
    ("togel online", 25),
    ("situs slot", 25),
    ("daftar slot", 25),
    ("bandar togel", 25),
    ("deposit pulsa", 20),
    ("deposit qris", 15),
    ("bonus new member", 15),
    ("pragmatic play", 20),
    ("pg soft", 20),
    ("live casino", 20),
    ("sbobet", 25),
    ("jackpot progresif", 20),
)


def _domain_looks_gambling(domain: str) -> list[str]:
    lowered = domain.lower()
    hits = [stem for stem in _GAMBLING_DOMAIN_STEMS if stem in lowered]
    return hits


def _detect_outbound_gambling_domains(
    outbound_urls: list[str],
    own_root: str,
    whitelist: list[str],
) -> list[str]:
    related: list[str] = []
    seen: set[str] = set()
    for url in outbound_urls:
        root = extract_root_domain(url)
        if not root or root == own_root or root in seen:
            continue
        if is_whitelisted(root, whitelist):
            continue
        parsed = urlsplit(url)
        path_and_host = f"{parsed.hostname or ''}{parsed.path or ''}"
        if _domain_looks_gambling(root) or _GAMBLING_PATH_RE.search(path_and_host):
            seen.add(root)
            related.append(root)
    return related


def evaluate_page(
    page: PageExtract,
    config: AppConfig,
    mode: ScanMode | None = None,
    discovered_from: list[str] | None = None,
) -> ScanResult:
    active_mode: ScanMode = mode or config.scan_mode
    target_root = extract_root_domain(page.target_url)
    final_root = extract_root_domain(page.final_url) or target_root

    combined_raw = " ".join(
        part
        for part in (
            page.target_url,
            page.final_url,
            page.title,
            page.meta_description,
            page.meta_keywords,
            " ".join(page.anchor_texts[:200]),
            page.body_text[:40000],
        )
        if part
    )
    norm_text, deob_text = build_searchable_variants(combined_raw)
    title_norm, title_deob = build_searchable_variants(
        f"{page.title} {page.meta_description} {page.meta_keywords}"
    )

    evidence: list[EvidenceItem] = []
    keyword_score = 0
    structural_score = 0
    has_direct_ui_signal = False
    has_cross_domain_redirect = False
    has_cross_domain_amp = False
    has_high_confidence_gambling_signal = False

    # 1. User-configured keyword matching (keyword and hybrid modes)
    if active_mode in ("keyword", "hybrid"):
        for idx, rule in enumerate(config.keywords):
            if not rule.enabled:
                continue
            matched = False
            match_detail = ""
            if rule.type == "literal":
                pat_norm, pat_deob = build_searchable_variants(rule.pattern)
                if pat_norm and (pat_norm in norm_text or pat_deob in deob_text):
                    matched = True
                    match_detail = f"Kata kunci '{rule.pattern}' ditemukan pada halaman"
            else:
                try:
                    regex = re.compile(rule.pattern, re.IGNORECASE)
                except re.error:
                    continue
                m = regex.search(norm_text) or regex.search(deob_text)
                if m:
                    matched = True
                    snippet = m.group(0)[:60]
                    match_detail = f"Pola regex '{rule.pattern}' cocok dengan '{snippet}'"
            if matched:
                keyword_score += rule.weight
                evidence.append(
                    EvidenceItem(
                        rule_id=f"user_kw_{idx + 1}",
                        source="keyword",
                        weight=rule.weight,
                        detail=match_detail,
                    )
                )

    # 2. Structural and behavioral heuristics (keywordless and hybrid modes)
    if active_mode in ("keywordless", "hybrid"):
        # 2a. Payment methods combined with transaction/auth UI terms
        payment_hits = sorted({p for p in _PAYMENT_TERMS if re.search(rf"\b{re.escape(p)}\b", norm_text)})
        tx_hits = sorted({t.strip() for t in _TRANSACTION_TERMS if t in norm_text})
        auth_hits = sorted({a for a in _AUTH_ACTION_TERMS if a in norm_text})

        if len(payment_hits) >= 2 and (tx_hits or len(auth_hits) >= 2):
            weight = 25 if len(payment_hits) >= 3 and tx_hits else 18
            structural_score += weight
            has_direct_ui_signal = True
            has_high_confidence_gambling_signal = True
            evidence.append(
                EvidenceItem(
                    rule_id="payment_transaction_cluster",
                    source="heuristic",
                    weight=weight,
                    detail=(
                        f"Kombinasi metode pembayaran ({', '.join(payment_hits[:5])}) "
                        f"dengan istilah transaksi/daftar ({', '.join((tx_hits + auth_hits)[:4])})"
                    ),
                )
            )

        # 2b. Action links and login/register/RTP paths
        gambling_actions = [
            url for url in page.action_links if _GAMBLING_PATH_RE.search(url)
        ]
        if len(gambling_actions) >= 2 or (
            len(page.action_links) >= 2 and any(k in norm_text for k in ("rtp", "slot", "togel", "jackpot"))
        ):
            structural_score += 20
            has_direct_ui_signal = True
            evidence.append(
                EvidenceItem(
                    rule_id="action_links_pattern",
                    source="heuristic",
                    weight=20,
                    detail=f"Ditemukan {len(page.action_links)} tautan aksi daftar/login/link alternatif",
                )
            )

        # 2c. External game provider iframes
        provider_iframes = [src for src in page.iframe_srcs if _GAME_PROVIDER_RE.search(src)]
        if provider_iframes:
            structural_score += 25
            has_direct_ui_signal = True
            has_high_confidence_gambling_signal = True
            evidence.append(
                EvidenceItem(
                    rule_id="game_provider_iframe",
                    source="heuristic",
                    weight=25,
                    detail=f"Embed iframe penyedia permainan: {provider_iframes[0][:80]}",
                )
            )

        # 2d. Cross-domain redirect
        if target_root and final_root and target_root != final_root:
            has_cross_domain_redirect = True
            final_path = urlsplit(page.final_url).path or "/"
            final_domain_hits = _domain_looks_gambling(final_root)
            if final_domain_hits or _GAMBLING_PATH_RE.search(final_path) or is_institutional_domain(target_root):
                weight = 30 if (final_domain_hits or is_institutional_domain(target_root)) else 20
                structural_score += weight
                has_high_confidence_gambling_signal = True
                evidence.append(
                    EvidenceItem(
                        rule_id="redirect_cross_domain",
                        source="heuristic",
                        weight=weight,
                        detail=f"Pengalihan lintas domain dari {target_root} ke {final_root} ({final_path})",
                    )
                )

        # 2e. Cross-domain AMP injection
        if page.amp_url:
            amp_root = extract_root_domain(page.amp_url)
            if amp_root and amp_root != target_root and amp_root != final_root:
                has_cross_domain_amp = True
                structural_score += 25
                has_high_confidence_gambling_signal = True
                evidence.append(
                    EvidenceItem(
                        rule_id="amp_cross_domain_injection",
                        source="heuristic",
                        weight=25,
                        detail=f"Tag amphtml mengarah ke domain eksternal berbeda ({amp_root})",
                    )
                )

        # 2f. Cloaking signal
        if page.cloaking_detected:
            structural_score += 30
            has_high_confidence_gambling_signal = True
            evidence.append(
                EvidenceItem(
                    rule_id="cloaking_detected",
                    source="heuristic",
                    weight=30,
                    detail=page.cloaking_detail or "Perbedaan respons antara User-Agent browser dan crawler",
                )
            )

        # 2g. Domain naming and TLD heuristic
        domain_hits = _domain_looks_gambling(final_root)
        has_abuse_tld = any(final_root.endswith(tld) for tld in _ABUSE_TLDS)
        if domain_hits:
            weight = 25 if (len(domain_hits) >= 2 or has_abuse_tld) else 15
            structural_score += weight
            evidence.append(
                EvidenceItem(
                    rule_id="gambling_domain_pattern",
                    source="heuristic",
                    weight=weight,
                    detail=f"Nama domain '{final_root}' memuat pola judol ({', '.join(domain_hits[:3])})",
                )
            )

        # 2h. Livechat / WhatsApp / Telegram CS combined with gambling/register terms
        if (page.fingerprints.livechat_ids or page.fingerprints.contact_handles) and (
            tx_hits or auth_hits or domain_hits
        ):
            structural_score += 12
            handles_sample = (page.fingerprints.livechat_ids + page.fingerprints.contact_handles)[:3]
            evidence.append(
                EvidenceItem(
                    rule_id="cs_widget_contact_cluster",
                    source="heuristic",
                    weight=12,
                    detail=f"Widget livechat/kontak CS ({', '.join(handles_sample)}) berdekatan dengan aksi daftar/deposit",
                )
            )

        # 2i. Built-in baseline signature (for keywordless mode or when user has no enabled keywords)
        has_enabled_user_kw = any(k.enabled for k in config.keywords)
        should_run_baseline = config.use_builtin_heuristics and (
            active_mode == "keywordless" or not has_enabled_user_kw
        )
        if should_run_baseline:
            baseline_hits: list[str] = []
            baseline_total = 0
            for phrase, w in _BASELINE_PHRASES:
                if phrase in norm_text or phrase in deob_text or phrase in title_norm or phrase in title_deob:
                    baseline_hits.append(phrase)
                    baseline_total += w
            if baseline_hits:
                capped = min(baseline_total, 45)
                structural_score += capped
                evidence.append(
                    EvidenceItem(
                        rule_id="builtin_baseline_signature",
                        source="heuristic",
                        weight=capped,
                        detail=f"Indikator bawaan cocok ({', '.join(baseline_hits[:5])})",
                    )
                )

    raw_score = keyword_score + structural_score

    # 3. False-positive guardrails (news / official / informative context)
    neg_hits = [p for p in config.negative_context_phrases if p.lower() in norm_text]
    if neg_hits and not has_high_confidence_gambling_signal:
        penalty = min(len(neg_hits) * 25, 50)
        raw_score -= penalty
        evidence.append(
            EvidenceItem(
                rule_id="negative_context_penalty",
                source="context",
                weight=-penalty,
                detail=f"Konteks informatif/berita terdeteksi ({', '.join(neg_hits[:3])})",
            )
        )

    # Cap generic keyword-only matches with zero structural signals below auto-confirm threshold.
    has_non_baseline_structure = any(
        ev.source == "heuristic" and ev.rule_id != "builtin_baseline_signature"
        for ev in evidence
    )
    kw_match_count = sum(1 for ev in evidence if ev.source == "keyword")
    if (
        not has_non_baseline_structure
        and not has_high_confidence_gambling_signal
        and kw_match_count <= 2
        and raw_score >= config.thresholds.confirmed
    ):
        cap_target = max(config.thresholds.review, config.thresholds.confirmed - 5)
        reduction = raw_score - cap_target
        raw_score = cap_target
        evidence.append(
            EvidenceItem(
                rule_id="keyword_only_cap",
                source="context",
                weight=-reduction,
                detail="Skor dibatasi ke kategori review karena hanya cocok keyword tanpa sinyal struktur halaman",
            )
        )

    final_score = max(0, min(100, raw_score))

    if final_score >= config.thresholds.confirmed:
        verdict: VerdictType = "confirmed"
    elif final_score >= config.thresholds.review:
        verdict = "review"
    else:
        verdict = "clean"

    outbound_related = _detect_outbound_gambling_domains(
        page.outbound_urls,
        own_root=final_root,
        whitelist=config.whitelist_domains,
    )

    # 4. Relationship classification
    relationship: RelationshipType = "unknown"
    if verdict != "clean":
        target_path = urlsplit(page.target_url).path or "/"
        is_mirror_action_path = bool(_MIRROR_ACTION_PATH_RE.match(target_path))
        if (
            is_institutional_domain(target_root)
            or has_cross_domain_amp
            or (
                has_cross_domain_redirect
                and not _domain_looks_gambling(target_root)
                and target_path not in ("", "/")
                and not is_mirror_action_path
            )
        ):
            relationship = "compromised"
        elif has_cross_domain_redirect:
            relationship = "mirror"
        elif has_direct_ui_signal or _domain_looks_gambling(final_root):
            relationship = "direct"
        elif outbound_related:
            relationship = "affiliate"
        else:
            relationship = "direct" if verdict == "confirmed" else "affiliate"

    return ScanResult(
        url=page.target_url,
        final_url=page.final_url,
        root_domain=target_root or final_root,
        status="completed",
        http_status=page.http_status,
        title=page.title[:200],
        scan_mode=active_mode,
        score=final_score,
        verdict=verdict,
        relationship_type=relationship,
        discovered_from=discovered_from or [],
        redirect_chain=page.redirect_chain or [page.target_url],
        outbound_related_domains=outbound_related,
        fingerprints=page.fingerprints,
        evidence=evidence,
    )


def evaluate_offline_candidate(
    target_url: str,
    status: str,
    config: AppConfig,
    mode: ScanMode | None = None,
    title: str = "",
    snippet: str = "",
    source: str = "",
    discovered_from: list[str] | None = None,
    error: str | None = None,
) -> ScanResult:
    """Score an unreachable or ISP-blocked URL using domain patterns and discovery metadata.

    Prevents real gambling domains blocked by an ISP from being discarded as clean (0).
    """
    active_mode: ScanMode = mode or config.scan_mode
    root = extract_root_domain(target_url)
    combined = " ".join(part for part in (target_url, title, snippet) if part)
    norm_text, deob_text = build_searchable_variants(combined)

    evidence: list[EvidenceItem] = []
    score = 0

    domain_hits = _domain_looks_gambling(root)
    has_abuse_tld = any(root.endswith(tld) for tld in _ABUSE_TLDS)
    if domain_hits:
        w = 35 if (len(domain_hits) >= 2 or has_abuse_tld) else 25
        score += w
        evidence.append(
            EvidenceItem(
                rule_id="offline_domain_pattern",
                source="heuristic",
                weight=w,
                detail=f"Nama domain '{root}' memuat pola judol ({', '.join(domain_hits[:3])})",
            )
        )

    path = urlsplit(target_url).path or "/"
    if _GAMBLING_PATH_RE.search(path):
        score += 15
        evidence.append(
            EvidenceItem(
                rule_id="offline_url_path",
                source="heuristic",
                weight=15,
                detail=f"Jalur URL memuat pola judol ({path[:60]})",
            )
        )

    # Check user keywords and baseline phrases against search title/snippet metadata.
    if title or snippet:
        kw_hits: list[str] = []
        kw_score = 0
        if active_mode in ("keyword", "hybrid"):
            for rule in config.keywords:
                if not rule.enabled:
                    continue
                matched = False
                if rule.type == "literal":
                    pn, pd = build_searchable_variants(rule.pattern)
                    if pn and (pn in norm_text or pd in deob_text):
                        matched = True
                else:
                    try:
                        if re.search(rule.pattern, norm_text, re.I) or re.search(rule.pattern, deob_text, re.I):
                            matched = True
                    except re.error:
                        continue
                if matched:
                    kw_hits.append(rule.pattern)
                    kw_score += rule.weight

        if config.use_builtin_heuristics and (active_mode == "keywordless" or not kw_hits):
            for phrase, w in _BASELINE_PHRASES:
                if phrase in norm_text or phrase in deob_text:
                    kw_hits.append(phrase)
                    kw_score += w

        if kw_hits:
            capped = min(kw_score, 45)
            score += capped
            evidence.append(
                EvidenceItem(
                    rule_id="offline_search_metadata",
                    source="heuristic",
                    weight=capped,
                    detail=f"Metadata pencarian/judul cocok ({', '.join(kw_hits[:4])})",
                )
            )

    if source == "feeds":
        score += 45
        evidence.append(
            EvidenceItem(
                rule_id="public_gambling_feed",
                source="heuristic",
                weight=45,
                detail="Tercatat pada daftar publik komunitas situs judi online",
            )
        )
    elif source == "urlscan" and (domain_hits or title):
        score += 20
        evidence.append(
            EvidenceItem(
                rule_id="urlscan_indexed",
                source="heuristic",
                weight=20,
                detail="Terindeks hidup pada urlscan.io",
            )
        )

    if status == "isp_blocked" and (domain_hits or evidence):
        score += 20
        evidence.append(
            EvidenceItem(
                rule_id="isp_block_signal",
                source="heuristic",
                weight=20,
                detail="Domain dialihkan ke halaman blokir ISP/TrustPositif",
            )
        )

    neg_hits = [p for p in config.negative_context_phrases if p.lower() in norm_text]
    if neg_hits:
        penalty = min(len(neg_hits) * 25, 50)
        score -= penalty
        evidence.append(
            EvidenceItem(
                rule_id="negative_context_penalty",
                source="context",
                weight=-penalty,
                detail=f"Konteks informatif/berita pada metadata ({', '.join(neg_hits[:3])})",
            )
        )

    final_score = max(0, min(100, score))
    if final_score >= config.thresholds.confirmed:
        verdict: VerdictType = "confirmed"
    elif final_score >= config.thresholds.review:
        verdict = "review"
    else:
        verdict = "clean"

    relationship: RelationshipType = "unknown"
    if verdict != "clean":
        if is_institutional_domain(root):
            relationship = "compromised"
        else:
            relationship = "direct"

    return ScanResult(
        url=target_url,
        final_url=None,
        root_domain=root,
        status=status,  # type: ignore[arg-type]
        title=title[:200],
        scan_mode=active_mode,
        score=final_score,
        verdict=verdict,
        relationship_type=relationship,
        discovered_from=discovered_from or [],
        redirect_chain=[target_url],
        evidence=evidence,
        error=error,
    )
