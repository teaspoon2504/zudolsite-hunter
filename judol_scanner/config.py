from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import yaml

from judol_scanner.models import AppConfig, KeywordRule
from judol_scanner.normalizer import normalize_url

DEFAULT_CONFIG_PATH = Path("config.json")

_URL_RE = re.compile(r"https?://[^\s`\"'<>)\]]+", re.IGNORECASE)
_DOMAIN_TOKEN_RE = re.compile(
    r"\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}\b",
    re.IGNORECASE,
)


def load_config(path: Path | str | None = None) -> AppConfig:
    target = Path(path) if path else DEFAULT_CONFIG_PATH
    if not target.exists():
        return AppConfig()
    raw = target.read_text(encoding="utf-8")
    if target.suffix.lower() in (".yaml", ".yml"):
        data = yaml.safe_load(raw) or {}
    else:
        data = json.loads(raw)
    return AppConfig.model_validate(data)


def save_config(config: AppConfig, path: Path | str | None = None) -> Path:
    target = Path(path) if path else DEFAULT_CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    data = config.model_dump(mode="json")
    if target.suffix.lower() in (".yaml", ".yml"):
        target.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    else:
        target.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return target


def parse_keywords_file(path: Path | str, default_weight: int = 20) -> list[KeywordRule]:
    """Import keywords from .json, .yaml, .csv, .md, or .txt files."""
    src = Path(path)
    text = src.read_text(encoding="utf-8")
    suffix = src.suffix.lower()

    if suffix == ".json":
        parsed = json.loads(text)
        items = parsed.get("keywords", parsed) if isinstance(parsed, dict) else parsed
        return [
            KeywordRule.model_validate(item)
            if isinstance(item, dict)
            else KeywordRule(pattern=str(item).strip(), weight=default_weight)
            for item in items
            if item
        ]

    if suffix in (".yaml", ".yml"):
        parsed = yaml.safe_load(text) or []
        items = parsed.get("keywords", parsed) if isinstance(parsed, dict) else parsed
        return [
            KeywordRule.model_validate(item)
            if isinstance(item, dict)
            else KeywordRule(pattern=str(item).strip(), weight=default_weight)
            for item in items
            if item
        ]

    if suffix == ".csv":
        rules: list[KeywordRule] = []
        reader = csv.DictReader(text.splitlines())
        if reader.fieldnames and "pattern" in [f.lower() for f in reader.fieldnames]:
            for row in reader:
                lowered = {k.lower(): (v or "").strip() for k, v in row.items() if k}
                pat = lowered.get("pattern", "")
                if not pat:
                    continue
                ktype = lowered.get("type", "literal")
                if ktype not in ("literal", "regex"):
                    ktype = "literal"
                weight = int(lowered.get("weight") or default_weight)
                enabled = lowered.get("enabled", "true").lower() not in ("false", "0", "no")
                rules.append(
                    KeywordRule(pattern=pat, type=ktype, weight=weight, enabled=enabled)
                )
            return rules

    # Plain .md or .txt list parsing
    rules = []
    seen: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("```"):
            continue
        if re.match(r"^\|?[\s:-]+\|[\s|:-]*$", stripped):
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip().strip("`") for c in stripped.strip("|").split("|")]
            candidate = cells[0] if cells else ""
            if candidate.lower() in ("keyword", "pattern", "kata kunci", "kata"):
                continue
        else:
            candidate = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", stripped).strip().strip("`")
        if candidate and candidate.lower() not in seen:
            seen.add(candidate.lower())
            rules.append(KeywordRule(pattern=candidate, weight=default_weight))
    return rules


def parse_urls_from_file(path: Path | str) -> list[str]:
    """Extract normalized URLs or domains from .md, .txt, .csv, or .json files."""
    src = Path(path)
    text = src.read_text(encoding="utf-8")
    suffix = src.suffix.lower()
    found: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        norm = normalize_url(raw)
        if norm and norm not in seen:
            seen.add(norm)
            found.append(norm)

    if suffix == ".json":
        parsed = json.loads(text)
        if isinstance(parsed, list):
            for entry in parsed:
                if isinstance(entry, str):
                    _add(entry)
                elif isinstance(entry, dict):
                    for key in ("url", "final_url", "domain", "root_domain"):
                        if entry.get(key):
                            _add(str(entry[key]))
                            break
        return found

    if suffix == ".csv":
        reader = csv.DictReader(text.splitlines())
        if reader.fieldnames:
            for row in reader:
                lowered = {k.lower(): (v or "").strip() for k, v in row.items() if k}
                for key in ("url", "final_url", "alamat", "domain", "root_domain"):
                    if lowered.get(key):
                        _add(lowered[key])
                        break
        if found:
            return found

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("```"):
            continue
        if re.match(r"^\|?[\s:-]+\|[\s|:-]*$", stripped):
            continue
        urls_in_line = _URL_RE.findall(stripped)
        if urls_in_line:
            for match in urls_in_line:
                _add(match)
            continue
        cleaned = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", stripped).strip()
        if cleaned.startswith("|"):
            cells = [c.strip().strip("`") for c in cleaned.strip("|").split("|")]
            cleaned = cells[0] if cells else ""
        cleaned = cleaned.strip("`")
        # Support hosts-file lines like "0.0.0.0 badsite.example"
        parts = cleaned.split()
        if len(parts) == 2 and parts[0] in ("0.0.0.0", "127.0.0.1"):
            cleaned = parts[1]
        # Support AdGuard syntax like "||badsite.example^"
        if cleaned.startswith("||") and cleaned.endswith("^"):
            cleaned = cleaned[2:-1]
        if _DOMAIN_TOKEN_RE.fullmatch(cleaned):
            _add(cleaned)
    return found


def parse_queries_from_file(path: Path | str) -> list[str]:
    src = Path(path)
    queries: list[str] = []
    seen: set[str] = set()
    for line in src.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cleaned = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", stripped).strip().strip("`")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            queries.append(cleaned)
    return queries
