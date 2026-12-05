from judol_scanner.normalizer import (
    deobfuscate_text,
    extract_root_domain,
    is_institutional_domain,
    is_whitelisted,
    normalize_url,
)


def test_normalize_url_strips_tracking_and_fragment() -> None:
    raw = "HTTPS://Example.COM:443//promo/?utm_source=ads&id=12&fbclid=xyz#daftar"
    assert normalize_url(raw) == "https://example.com/promo/?id=12"


def test_normalize_url_adds_scheme_for_bare_domain() -> None:
    assert normalize_url("situs-uji.example") == "https://situs-uji.example/"


def test_extract_root_domain_handles_indonesian_tlds() -> None:
    assert extract_root_domain("https://sub.kampus.ac.id/amp/") == "kampus.ac.id"
    assert extract_root_domain("https://portal.pemda.go.id/") == "pemda.go.id"
    assert extract_root_domain("https://m.slot88.xyz/login") == "slot88.xyz"
    assert (
        extract_root_domain("https://situs-slot-gacor.pages.dev/")
        == "situs-slot-gacor.pages.dev"
    )


def test_institutional_domain_detection() -> None:
    assert is_institutional_domain("kampus.ac.id") is True
    assert is_institutional_domain("pemda.go.id") is True
    assert is_institutional_domain("slot88.xyz") is False


def test_whitelist_matches_root_and_subdomains() -> None:
    wl = ["komdigi.go.id", "detik.com"]
    assert is_whitelisted("https://news.detik.com/berita", wl) is True
    assert is_whitelisted("https://komdigi.go.id/", wl) is True
    assert is_whitelisted("https://detik-slot.example/", wl) is False


def test_deobfuscate_text_folds_punctuation_leetspeak_and_homoglyphs() -> None:
    # Includes Cyrillic 'о' (\u043e) and 'а' (\u0430)
    tricky = "S.L.O.T G4C0R \u0430\u043e m-a-x-w-i-n!"
    result = deobfuscate_text(tricky)
    assert "slot" in result
    assert "gacor" in result
    assert "maxwin" in result
