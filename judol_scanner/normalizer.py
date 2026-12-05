from __future__ import annotations

import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import tldextract

# Use the bundled Public Suffix List snapshot so domain parsing works offline.
_EXTRACTOR = tldextract.TLDExtract(suffix_list_urls=())

_TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "ref",
    "ref_src",
    "source",
}

_SHARED_HOSTING_ROOTS = {
    "pages.dev",
    "netlify.app",
    "netlify.lol",
    "vercel.app",
    "github.io",
    "gitlab.io",
    "blogspot.com",
    "wordpress.com",
    "sites.google.com",
    "web.app",
    "firebaseapp.com",
    "hosted.app",
    "workers.dev",
    "surge.sh",
    "carrd.co",
    "weebly.com",
    "wixsite.com",
}

_INSTITUTIONAL_SUFFIXES = (
    ".ac.id",
    ".go.id",
    ".sch.id",
    ".mil.id",
    ".or.id",
    ".desa.id",
    ".ponpes.id",
    ".edu",
    ".gov",
    ".edu.au",
    ".gov.uk",
    ".ac.uk",
)

_HOMOGLYPH_MAP = str.maketrans(
    {
        "\u0430": "a",  # Cyrillic a
        "\u0435": "e",  # Cyrillic e
        "\u043e": "o",  # Cyrillic o
        "\u0440": "p",  # Cyrillic r
        "\u0441": "c",  # Cyrillic s
        "\u0443": "y",  # Cyrillic u
        "\u0445": "x",  # Cyrillic h
        "\u0456": "i",  # Cyrillic i
        "\u0455": "s",  # Cyrillic dze
        "\u0458": "j",  # Cyrillic je
        "\u03b1": "a",  # Greek alpha
        "\u03bf": "o",  # Greek omicron
        "\u03c1": "p",  # Greek rho
        "\u217c": "l",
        "\u0131": "i",
    }
)

_LEET_MAP = str.maketrans(
    {
        "0": "o",
        "1": "i",
        "3": "e",
        "4": "a",
        "5": "s",
        "7": "t",
        "@": "a",
        "$": "s",
        "!": "i",
    }
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff\u00ad]")
_OBFUSCATED_TOKEN_RE = re.compile(r"\b(?:[a-z0-9@!$][._\-*+]){2,}[a-z0-9@!$]\b")
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_url(raw_url: str) -> str:
    candidate = raw_url.strip().strip("`<>\"'(),;")
    if not candidate:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", candidate):
        candidate = f"https://{candidate}"

    parsed = urlsplit(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return ""

    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname or "." not in hostname:
        return ""

    port = parsed.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        netloc = hostname
    elif port:
        netloc = f"{hostname}:{port}"
    else:
        netloc = hostname

    path = parsed.path or "/"
    path = re.sub(r"/{2,}", "/", path)

    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not (k.lower().startswith("utm_") or k.lower() in _TRACKING_PARAMS)
    ]
    query = urlencode(filtered_qs, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


def extract_host(url_or_host: str) -> str:
    text = url_or_host.strip().strip("`")
    if not text:
        return ""
    if "://" not in text:
        text = f"https://{text}"
    parsed = urlsplit(text)
    return (parsed.hostname or "").lower().rstrip(".")


def extract_root_domain(url_or_host: str) -> str:
    host = extract_host(url_or_host)
    if not host:
        return ""
    ext = _EXTRACTOR(host)
    if ext.domain and ext.suffix:
        reg = f"{ext.domain}.{ext.suffix}".lower()
        # Preserve the full tenant subdomain on shared static-hosting platforms.
        if reg in _SHARED_HOSTING_ROOTS and ext.subdomain:
            return host
        return reg
    return host


def is_institutional_domain(domain: str) -> bool:
    lowered = domain.lower().rstrip(".")
    return any(lowered.endswith(suffix) for suffix in _INSTITUTIONAL_SUFFIXES)


def is_whitelisted(url_or_host: str, whitelist_domains: list[str]) -> bool:
    host = extract_host(url_or_host)
    root = extract_root_domain(host)
    if not host:
        return False
    for entry in whitelist_domains:
        clean = extract_host(entry)
        if not clean:
            continue
        if host == clean or root == clean or host.endswith(f".{clean}"):
            return True
    return False


def normalize_text(text: str) -> str:
    if not text:
        return ""
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    cleaned = unicodedata.normalize("NFKC", cleaned).lower()
    cleaned = cleaned.translate(_HOMOGLYPH_MAP)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def deobfuscate_text(text: str) -> str:
    """Produce a normalized, punctuation-collapsed, leetspeak-folded text variant."""
    base = normalize_text(text)
    if not base:
        return ""

    # Collapse punctuated tokens like s.l.o.t or g-a-c-o-r into slot or gacor.
    collapsed = _OBFUSCATED_TOKEN_RE.sub(
        lambda m: re.sub(r"[._\-*+]", "", m.group(0)),
        base,
    )
    leet_folded = collapsed.translate(_LEET_MAP)
    return _WHITESPACE_RE.sub(" ", leet_folded).strip()


def build_searchable_variants(text: str) -> tuple[str, str]:
    """Return both standard normalized text and de-obfuscated text."""
    norm = normalize_text(text)
    deob = deobfuscate_text(norm)
    return norm, deob
