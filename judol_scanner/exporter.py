from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Literal

from judol_scanner.models import ScanResult, utc_now_iso
from judol_scanner.normalizer import extract_root_domain

ExportFormat = Literal["md", "csv", "json", "hosts", "adguard", "pihole", "aduankonten"]
MdStyle = Literal["table", "list"]
Granularity = Literal["url", "domain"]

_ROLE_LABELS: tuple[tuple[str, str], ...] = (
    ("direct", "Penyedia Langsung (`direct`)"),
    ("mirror", "Mirror / Link Alternatif (`mirror`)"),
    ("compromised", "Situs Sah yang Disusupi (`compromised`)"),
    ("affiliate", "Situs Afiliasi / Promosi (`affiliate`)"),
    ("shared_infra", "Infrastruktur Bersama (`shared_infra`)"),
    ("unknown", "Lainnya (`unknown`)"),
)


def _deduplicate_results(
    results: list[ScanResult],
    granularity: Granularity,
) -> list[ScanResult]:
    deduped: list[ScanResult] = []
    seen: set[str] = set()
    # Keep highest-scoring entry when collapsing by domain.
    ordered = sorted(results, key=lambda r: (-r.score, r.url))
    for item in ordered:
        # Compromised sites stay on URL granularity so legitimate root domains are not collapsed.
        if granularity == "domain" and item.relationship_type != "compromised":
            key = item.root_domain or extract_root_domain(item.url)
        else:
            key = item.url
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def render_markdown(
    results: list[ScanResult],
    md_style: MdStyle = "table",
    granularity: Granularity = "url",
    title: str = "Daftar Situs Judi Online Terdeteksi",
) -> str:
    deduped = _deduplicate_results(results, granularity)
    confirmed = [r for r in deduped if r.verdict == "confirmed"]
    review = [r for r in deduped if r.verdict == "review"]

    lines: list[str] = [
        f"# {title}",
        "",
        f"Terakhir diperbarui: {utc_now_iso()}",
        f"Total terkonfirmasi: {len(confirmed)}",
        f"Total perlu tinjauan: {len(review)}",
        "",
    ]

    if not deduped:
        lines.append("Belum ada alamat situs judi online yang memenuhi kriteria ekspor.")
        return "\n".join(lines) + "\n"

    def _render_section(heading: str, items: list[ScanResult]) -> None:
        if not items:
            return
        lines.append(f"## {heading}")
        lines.append("")
        if md_style == "list":
            for r in items:
                target_val = (
                    r.root_domain
                    if (granularity == "domain" and r.relationship_type != "compromised")
                    else r.url
                )
                origin = r.discovered_from[0] if r.discovered_from else "-"
                lines.append(
                    f"- `{target_val}` (skor {r.score}, status `{r.status}`, sumber `{_escape_md_cell(origin)}`, ditemukan {r.first_seen_at[:10]})"
                )
            lines.append("")
            return

        lines.append("| Alamat | Domain | Skor | Status | Sumber Temuan | Pertama Ditemukan |")
        lines.append("|---|---|---|---|---|---|")
        for r in items:
            target_val = (
                r.root_domain
                if (granularity == "domain" and r.relationship_type != "compromised")
                else r.url
            )
            origin = r.discovered_from[0] if r.discovered_from else "-"
            lines.append(
                f"| `{_escape_md_cell(target_val)}` "
                f"| `{_escape_md_cell(r.root_domain)}` "
                f"| {r.score} "
                f"| `{r.status}` "
                f"| `{_escape_md_cell(origin)}` "
                f"| {r.first_seen_at[:10]} |"
            )
        lines.append("")

    for role_code, role_label in _ROLE_LABELS:
        bucket = [r for r in confirmed if r.relationship_type == role_code]
        _render_section(role_label, bucket)

    if review:
        _render_section("Perlu Tinjauan Manual (`review`)", review)

    return "\n".join(lines).rstrip() + "\n"


def render_csv(results: list[ScanResult], granularity: Granularity = "url") -> str:
    deduped = _deduplicate_results(results, granularity)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "url",
            "domain",
            "relationship_type",
            "score",
            "verdict",
            "status",
            "discovered_from",
            "final_url",
            "evidence_summary",
            "first_seen_at",
            "last_seen_at",
        ]
    )
    for r in deduped:
        ev_summary = "; ".join(f"{e.rule_id}({e.weight:+d}): {e.detail}" for e in r.evidence)
        writer.writerow(
            [
                r.url,
                r.root_domain,
                r.relationship_type,
                r.score,
                r.verdict,
                r.status,
                "; ".join(r.discovered_from),
                r.final_url or "",
                ev_summary,
                r.first_seen_at,
                r.last_seen_at,
            ]
        )
    return buf.getvalue()


def render_json(results: list[ScanResult], granularity: Granularity = "url") -> str:
    deduped = _deduplicate_results(results, granularity)
    payload = [r.model_dump(mode="json") for r in deduped]
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _eligible_blocklist_domains(results: list[ScanResult]) -> list[str]:
    """Only direct and mirror confirmed sites are eligible for full-domain DNS blocklists."""
    domains: list[str] = []
    seen: set[str] = set()
    for r in sorted(results, key=lambda x: x.root_domain):
        if r.verdict != "confirmed":
            continue
        if r.relationship_type not in ("direct", "mirror"):
            continue
        dom = r.root_domain
        if dom and dom not in seen:
            seen.add(dom)
            domains.append(dom)
    return domains


def render_hosts(results: list[ScanResult]) -> str:
    domains = _eligible_blocklist_domains(results)
    lines = [
        f"# Judol Scanner hosts blocklist ({utc_now_iso()})",
        f"# Total domain: {len(domains)} (hanya tipe direct dan mirror)",
        "",
    ]
    lines.extend(f"0.0.0.0 {d}" for d in domains)
    return "\n".join(lines).rstrip() + "\n"


def render_adguard(results: list[ScanResult]) -> str:
    domains = _eligible_blocklist_domains(results)
    lines = [
        f"! Judol Scanner AdGuard filter ({utc_now_iso()})",
        f"! Total domain: {len(domains)} (hanya tipe direct dan mirror)",
        "",
    ]
    lines.extend(f"||{d}^" for d in domains)
    return "\n".join(lines).rstrip() + "\n"


def render_pihole(results: list[ScanResult]) -> str:
    domains = _eligible_blocklist_domains(results)
    lines = [
        f"# Judol Scanner Pi-hole domain list ({utc_now_iso()})",
        f"# Total domain: {len(domains)} (hanya tipe direct dan mirror)",
        "",
    ]
    lines.extend(domains)
    return "\n".join(lines).rstrip() + "\n"


def render_aduankonten(results: list[ScanResult]) -> str:
    deduped = _deduplicate_results(
        [r for r in results if r.verdict == "confirmed"],
        granularity="url",
    )
    lines = [
        "# Daftar Siap Lapor Aduan Konten (Komdigi)",
        "",
        f"Tanggal ekspor: {utc_now_iso()}",
        f"Total URL terkonfirmasi: {len(deduped)}",
        "",
        "| URL | Domain | Jenis Keterkaitan | Skor | Bukti Ringkas |",
        "|---|---|---|---|---|",
    ]
    for r in deduped:
        summary = "; ".join(e.detail for e in r.evidence[:3])
        lines.append(
            f"| `{_escape_md_cell(r.url)}` "
            f"| `{_escape_md_cell(r.root_domain)}` "
            f"| `{r.relationship_type}` "
            f"| {r.score} "
            f"| {_escape_md_cell(summary)} |"
        )
    return "\n".join(lines).rstrip() + "\n"


def export_results(
    results: list[ScanResult],
    output_path: Path | str,
    fmt: ExportFormat = "md",
    md_style: MdStyle = "table",
    granularity: Granularity = "url",
) -> Path:
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    if fmt == "md":
        content = render_markdown(results, md_style=md_style, granularity=granularity)
    elif fmt == "csv":
        content = render_csv(results, granularity=granularity)
    elif fmt == "json":
        content = render_json(results, granularity=granularity)
    elif fmt == "hosts":
        content = render_hosts(results)
    elif fmt == "adguard":
        content = render_adguard(results)
    elif fmt == "pihole":
        content = render_pihole(results)
    elif fmt == "aduankonten":
        content = render_aduankonten(results)
    else:
        raise ValueError(f"Format ekspor tidak didukung: {fmt}")

    dest.write_text(content, encoding="utf-8")
    return dest
