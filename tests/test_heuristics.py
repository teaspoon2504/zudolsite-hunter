from judol_scanner.heuristics import evaluate_offline_candidate, evaluate_page
from judol_scanner.models import AppConfig, FingerprintData, KeywordRule, PageExtract


def _sample_config() -> AppConfig:
    return AppConfig(
        keywords=[
            KeywordRule(pattern="slot gacor", type="literal", weight=25),
            KeywordRule(pattern="judi online", type="literal", weight=10),
            KeywordRule(pattern=r"deposit\s+(qris|dana|pulsa)", type="regex", weight=25),
        ],
        negative_context_phrases=[
            "pemberantasan judi online",
            "satgas judi online",
            "siaran pers",
        ],
    )


def test_keywordless_detects_direct_gambling_without_user_keywords() -> None:
    cfg = AppConfig(keywords=[], use_builtin_heuristics=True)
    page = PageExtract(
        target_url="https://zeus88.xyz/",
        final_url="https://zeus88.xyz/",
        title="Daftar & Login Resmi",
        body_text=(
            "Daftar dan login sekarang. Deposit minimal 10rb via BCA, BRI, DANA, OVO, QRIS. "
            "Withdraw cepat 24 jam, bonus new member."
        ),
        action_links=["https://zeus88.xyz/register", "https://zeus88.xyz/deposit"],
        iframe_srcs=["https://games.pragmatic-cdn.example/slot/launch"],
        fingerprints=FingerprintData(livechat_ids=["998877"]),
    )

    result = evaluate_page(page, cfg, mode="keywordless")
    assert result.verdict == "confirmed"
    assert result.relationship_type == "direct"
    assert result.score >= 60
    assert any(e.rule_id == "payment_transaction_cluster" for e in result.evidence)
    assert any(e.rule_id == "game_provider_iframe" for e in result.evidence)


def test_compromised_institutional_amp_site_classified_correctly() -> None:
    cfg = _sample_config()
    page = PageExtract(
        target_url="https://kampus-uji.ac.id/jurnal/slot-gacor",
        final_url="https://kampus-uji.ac.id/jurnal/slot-gacor",
        title="S.L.O.T G4C0R Hari Ini",
        body_text="Link alternatif daftar slot gacor deposit qris dana bca bri.",
        amp_url="https://amp-mirror.xyz/page",
        outbound_urls=["https://amp-mirror.xyz/register"],
    )

    result = evaluate_page(page, cfg, mode="hybrid")
    assert result.verdict == "confirmed"
    assert result.relationship_type == "compromised"
    assert any(e.rule_id == "amp_cross_domain_injection" for e in result.evidence)


def test_news_article_is_not_confirmed_gambling() -> None:
    cfg = _sample_config()
    page = PageExtract(
        target_url="https://media-uji.example/berita/satgas-blokir-judol",
        final_url="https://media-uji.example/berita/satgas-blokir-judol",
        title="Siaran Pers Pemberantasan Judi Online",
        body_text=(
            "Siaran pers resmi: Satgas judi online terus melakukan pemberantasan judi online "
            "dan mengedukasi masyarakat mengenai bahaya istilah slot gacor."
        ),
    )

    result = evaluate_page(page, cfg, mode="hybrid")
    assert result.verdict == "clean"
    assert result.score < cfg.thresholds.review


def test_keyword_only_generic_hits_capped_below_confirmed() -> None:
    cfg = AppConfig(
        keywords=[
            KeywordRule(pattern="slot gacor", type="literal", weight=35),
            KeywordRule(pattern="maxwin", type="literal", weight=35),
        ],
        use_builtin_heuristics=False,
    )
    page = PageExtract(
        target_url="https://blog-biasa.example/tulisan",
        final_url="https://blog-biasa.example/tulisan",
        title="Istilah Viral Internet",
        body_text="Artikel ini membahas arti kata slot gacor dan maxwin di media sosial.",
    )

    result = evaluate_page(page, cfg, mode="keyword")
    assert result.verdict == "review"
    assert result.score < cfg.thresholds.confirmed
    assert any(e.rule_id == "keyword_only_cap" for e in result.evidence)


def test_offline_candidate_preserves_isp_blocked_gambling_domain() -> None:
    cfg = _sample_config()
    gambling_blocked = evaluate_offline_candidate(
        target_url="https://slotmaxwin88.xyz/register",
        status="isp_blocked",
        config=cfg,
        title="Slot Gacor Maxwin Deposit QRIS",
        source="ddg",
    )
    assert gambling_blocked.verdict == "confirmed"
    assert gambling_blocked.status == "isp_blocked"
    assert gambling_blocked.relationship_type == "direct"

    non_gambling_dead = evaluate_offline_candidate(
        target_url="https://aranela.example/",
        status="error",
        config=cfg,
        title="",
        source="ddg",
    )
    assert non_gambling_dead.verdict == "clean"
    assert non_gambling_dead.score == 0
