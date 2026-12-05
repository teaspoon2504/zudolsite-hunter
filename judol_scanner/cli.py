from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from judol_scanner.config import (
    DEFAULT_CONFIG_PATH,
    load_config,
    parse_keywords_file,
    parse_queries_from_file,
    parse_urls_from_file,
    save_config,
)
from judol_scanner.discovery import DiscoveredCandidate, stream_candidates
from judol_scanner.exporter import ExportFormat, Granularity, MdStyle, export_results
from judol_scanner.models import KeywordRule, ScanMode, ScanResult, utc_now_iso
from judol_scanner.normalizer import extract_root_domain, normalize_url
from judol_scanner.pivot import run_pivot
from judol_scanner.scanner import PageScanner
from judol_scanner.storage import DEFAULT_DB_PATH, ScanStore

app = typer.Typer(
    name="judol-scan",
    help="Pencari, pemindai, dan pengumpul daftar situs judi online ke file Markdown, CSV, dan JSON.",
    no_args_is_help=True,
)
keywords_app = typer.Typer(help="Kelola daftar keyword deteksi pada file konfigurasi.")
app.add_typer(keywords_app, name="keywords")

console = Console()


def _print_scan_summary(results: list[ScanResult]) -> None:
    table = Table(title="Ringkasan Hasil Pemindaian")
    table.add_column("Verdict", style="bold")
    table.add_column("Peran")
    table.add_column("Skor", justify="right")
    table.add_column("Status")
    table.add_column("Alamat")

    verdict_style = {
        "confirmed": "red",
        "review": "yellow",
        "clean": "green",
    }
    ordered = sorted(results, key=lambda r: (-r.score, r.url))
    for r in ordered[:50]:
        style = verdict_style.get(r.verdict, "white")
        table.add_row(
            f"[{style}]{r.verdict}[/{style}]",
            r.relationship_type,
            str(r.score),
            r.status,
            r.url,
        )
    console.print(table)
    if len(results) > 50:
        console.print(f"Menampilkan 50 teratas dari total {len(results)} alamat.")


@app.command()
def discover(
    queries: Optional[Path] = typer.Option(
        None, "--queries", "-q", help="File daftar query pencarian (.md atau .txt)."
    ),
    source: str = typer.Option(
        "ddg,urlscan,crtsh,feeds",
        "--source",
        "-s",
        help="Sumber dipisah koma: ddg, urlscan, crtsh, feeds, serpapi, google_cse.",
    ),
    limit: int = typer.Option(
        500, "--limit", "-l", help="Batas maksimum alamat kandidat (0 = tanpa batas)."
    ),
    all_feeds: bool = typer.Option(
        False,
        "--all-feeds",
        help="Ambil semua domain dari public feed, tidak hanya pola judol Indonesia.",
    ),
    db: Path = typer.Option(
        DEFAULT_DB_PATH, "--db", help="Database SQLite lokal; setiap temuan langsung disimpan."
    ),
    out: Path = typer.Option(
        Path("kandidat.md"), "--out", "-o", help="File output daftar kandidat (.md)."
    ),
    config_path: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", "-c", help="Lokasi file konfigurasi."
    ),
) -> None:
    """Cari kandidat situs judi online dan langsung simpan satu per satu ke database SQLite."""
    cfg = load_config(config_path)
    query_list = parse_queries_from_file(queries) if queries else None
    source_list = [s.strip() for s in source.split(",") if s.strip()]
    candidates: list[DiscoveredCandidate] = []
    source_counts: dict[str, int] = {}
    inserted_new = 0

    with ScanStore(db) as store:
        async def _run_discover() -> None:
            nonlocal inserted_new
            with Progress(
                SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console
            ) as progress:
                task_id = progress.add_task(
                    f"Mencari via {', '.join(source_list)} (langsung simpan ke {db})...",
                    total=None,
                )
                async for cand in stream_candidates(
                    cfg,
                    sources=source_list,
                    queries=query_list,
                    limit=limit,
                    all_feeds=all_feeds,
                    source_counts=source_counts,
                ):
                    root = extract_root_domain(cand.url) or cand.url
                    if store.record_discovered(cand.url, root, cand.source, title=cand.title):
                        inserted_new += 1
                    candidates.append(cand)
                    progress.update(
                        task_id,
                        description=(
                            f"Ketemu {len(candidates)} (baru di DB: {inserted_new}) | "
                            f"terakhir: {root} [{cand.source}]"
                        ),
                    )

        try:
            asyncio.run(_run_discover())
        except KeyboardInterrupt:
            console.print("\n[yellow]Dihentikan pengguna. Seluruh temuan sejauh ini sudah tersimpan di database.[/yellow]")

    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Daftar Kandidat Situs untuk Dipindai",
        "",
        f"Waktu pencarian: {utc_now_iso()}",
        f"Sumber aktif: {', '.join(source_list)}",
        f"Total kandidat: {len(candidates)}",
        "",
        "| Alamat | Sumber | Query / Pola | Judul |",
        "|---|---|---|---|",
    ]
    for cand in candidates:
        safe_q = cand.query.replace("|", "\\|")
        safe_t = cand.title.replace("|", "\\|")[:80]
        lines.append(f"| `{cand.url}` | `{cand.source}` | `{safe_q}` | {safe_t} |")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    breakdown = ", ".join(f"{k}={v}" for k, v in source_counts.items())
    console.print(f"Rincian per sumber: {breakdown}")
    console.print(
        f"Ditemukan {len(candidates)} kandidat unik ({inserted_new} baru masuk ke `{db}`). Daftar ditulis ke `{out}`."
    )


@app.command()
def scan(
    target: str = typer.Argument(
        ..., help="URL/domain tunggal atau path ke file daftar alamat (.md, .txt, .csv, .json)."
    ),
    mode: Optional[ScanMode] = typer.Option(
        None, "--mode", "-m", help="Mode scan: keyword, keywordless, atau hybrid."
    ),
    depth: Optional[int] = typer.Option(
        None, "--depth", "-d", help="Kedalaman ekspansi tautan keluar dan redirect."
    ),
    js: bool = typer.Option(
        False, "--js", help="Aktifkan rendering JavaScript dengan Playwright (opsional)."
    ),
    cloaking: bool = typer.Option(
        False, "--cloaking", help="Bandingkan respons User-Agent browser dan crawler/Referer."
    ),
    db: Path = typer.Option(
        DEFAULT_DB_PATH, "--db", "--merge", help="Database SQLite lokal untuk merge hasil."
    ),
    out: Optional[Path] = typer.Option(
        None, "--out", "-o", help="Jika diisi, langsung ekspor hasil ke file (.md/.csv/.json)."
    ),
    fmt: Optional[ExportFormat] = typer.Option(
        None, "--format", "-f", help="Format ekspor saat --out dipakai."
    ),
    style: MdStyle = typer.Option("table", "--style", help="Gaya Markdown: table atau list."),
    granularity: Granularity = typer.Option(
        "url", "--granularity", help="Tingkat alamat: url atau domain."
    ),
    include_review: bool = typer.Option(
        False, "--include-review", help="Sertakan kategori review saat mengekspor."
    ),
    config_path: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", "-c", help="Lokasi file konfigurasi."
    ),
) -> None:
    """Pindai satu alamat atau daftar alamat dari file, simpan ke SQLite, dan opsional ekspor."""
    cfg = load_config(config_path)
    target_path = Path(target)
    if target_path.exists() and target_path.is_file():
        urls = parse_urls_from_file(target_path)
        source_label = target_path.name
    else:
        norm = normalize_url(target)
        urls = [norm] if norm else []
        source_label = "cli_target"

    if not urls:
        console.print("[red]Tidak ada URL valid untuk dipindai.[/red]")
        raise typer.Exit(code=1)

    scanner = PageScanner(cfg, use_js=js, check_cloaking=cloaking)
    store = ScanStore(db)
    scanned_count = 0

    try:
        with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console) as progress:
            task_id = progress.add_task(f"Memindai {len(urls)} alamat awal...", total=None)

            def _on_result(res: ScanResult) -> None:
                nonlocal scanned_count
                scanned_count += 1
                store.upsert(res)
                progress.update(
                    task_id,
                    description=f"Memindai... selesai {scanned_count} alamat ({res.root_domain}: {res.verdict})",
                )

            results = asyncio.run(
                scanner.scan_batch(
                    urls,
                    mode=mode,
                    max_depth=depth,
                    source_label=source_label,
                    on_result=_on_result,
                )
            )
    finally:
        store.close()

    _print_scan_summary(results)
    console.print(f"Total dipindai: {len(results)}. Disimpan dan digabungkan ke `{db}`.")

    if out:
        chosen_fmt = fmt or _infer_format(out, cfg.default_export.format)
        verdicts = ["confirmed", "review"] if include_review else ["confirmed"]
        with ScanStore(db) as read_store:
            export_items = read_store.query(verdicts=verdicts)
        export_results(export_items, out, fmt=chosen_fmt, md_style=style, granularity=granularity)
        console.print(f"File hasil diekspor ke `{out}` ({len(export_items)} entri).")


@app.command()
def hunt(
    mode: ScanMode = typer.Option(
        "hybrid", "--mode", "-m", help="Mode scan: hybrid, keyword, atau keywordless."
    ),
    source: Optional[str] = typer.Option(
        None,
        "--source",
        "-s",
        help="Sumber discovery (default: ddg,urlscan,crtsh,feeds untuk hybrid/keyword; urlscan,crtsh,feeds untuk keywordless).",
    ),
    seed: Optional[Path] = typer.Option(
        None, "--seed", help="File seed URL/domain tambahan (.md, .txt, .csv)."
    ),
    limit: int = typer.Option(
        500, "--limit", "-l", help="Batas jumlah kandidat dari discovery (0 = tanpa batas)."
    ),
    all_feeds: bool = typer.Option(
        False,
        "--all-feeds",
        help="Ambil seluruh domain dari public gambling feeds, bukan hanya pola judol Indonesia.",
    ),
    depth: int = typer.Option(1, "--depth", "-d", help="Kedalaman penelusuran tautan terkait."),
    workers: Optional[int] = typer.Option(
        None, "--workers", "-w", help="Jumlah worker scan paralel (default dari config.json)."
    ),
    timeout: Optional[float] = typer.Option(
        None, "--timeout", help="Timeout HTTP per halaman dalam detik (default dari config.json)."
    ),
    rescan: bool = typer.Option(
        False, "--rescan", help="Pindai ulang URL yang sudah pernah dipindai di database."
    ),
    resume: bool = typer.Option(
        True,
        "--resume/--no-resume",
        help="Lanjutkan memindai URL berstatus discovered dari sesi sebelumnya.",
    ),
    js: bool = typer.Option(False, "--js", help="Aktifkan rendering JS dengan Playwright."),
    cloaking: bool = typer.Option(False, "--cloaking", help="Aktifkan pemeriksaan cloaking UA/Referer."),
    db: Path = typer.Option(DEFAULT_DB_PATH, "--db", help="Database SQLite lokal."),
    out: Path = typer.Option(
        Path("judol-list.md"), "--out", "-o", help="File koleksi akhir (default judol-list.md)."
    ),
    style: MdStyle = typer.Option("table", "--style", help="Gaya Markdown: table atau list."),
    granularity: Granularity = typer.Option("url", "--granularity", help="Tingkat alamat: url atau domain."),
    include_review: bool = typer.Option(
        True, "--include-review/--confirmed-only", help="Sertakan bagian review pada file Markdown."
    ),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c", help="Lokasi file konfigurasi."),
) -> None:
    """Cari, langsung simpan satu per satu ke database, pindai paralel secara real-time, lalu ekspor ke .md."""
    cfg = load_config(config_path)
    if workers is not None:
        cfg.limits.max_workers = max(1, workers)
    if timeout is not None:
        cfg.limits.timeout_seconds = max(2.0, timeout)

    if source:
        sources = [s.strip() for s in source.split(",") if s.strip()]
    else:
        sources = ["urlscan", "crtsh", "feeds"] if mode == "keywordless" else ["ddg", "urlscan", "crtsh", "feeds"]

    seed_urls: list[str] = []
    if seed and seed.exists():
        seed_urls.extend(parse_urls_from_file(seed))

    source_counts: dict[str, int] = {}
    discovered_total = 0
    scanned_total = 0
    confirmed_session = 0
    review_session = 0
    results: list[ScanResult] = []
    interrupted = False

    scanner = PageScanner(cfg, use_js=js, check_cloaking=cloaking)

    with ScanStore(db) as store:
        pending_from_db = store.query(statuses=["discovered"]) if resume else []

        async def _combined_stream():
            for row in pending_from_db:
                origin = row.discovered_from[0] if row.discovered_from else "resume"
                yield (row.url, origin, {"title": row.title, "source": origin})
            for su in seed_urls:
                yield (su, "seed", {"source": "seed"})
            async for cand in stream_candidates(
                cfg,
                sources=sources,
                limit=limit,
                all_feeds=all_feeds,
                source_counts=source_counts,
            ):
                yield (
                    cand.url,
                    cand.source,
                    {"title": cand.title, "snippet": cand.snippet, "source": cand.source},
                )

        with Progress(
            SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console
        ) as progress:
            task_id = progress.add_task(
                f"Streaming cari & pindai ({', '.join(sources)}) -> langsung simpan ke {db}...",
                total=None,
            )

            def _on_discovered(url: str, origin: str, meta: dict[str, str]) -> bool:
                nonlocal discovered_total
                discovered_total += 1
                root = extract_root_domain(url) or url
                inserted = store.record_discovered(
                    url,
                    root,
                    origin,
                    title=meta.get("title", ""),
                    scan_mode=mode,
                )
                progress.update(
                    task_id,
                    description=(
                        f"Masuk DB: {discovered_total} | Dipindai: {scanned_total} | "
                        f"Confirmed: {confirmed_session} | Review: {review_session} | + {root}"
                    ),
                )
                return inserted

            def _should_skip(url: str) -> bool:
                if rescan:
                    return False
                return store.has_been_scanned(url)

            def _on_res(r: ScanResult) -> None:
                nonlocal scanned_total, confirmed_session, review_session
                scanned_total += 1
                if r.verdict == "confirmed":
                    confirmed_session += 1
                elif r.verdict == "review":
                    review_session += 1
                store.upsert(r)
                progress.update(
                    task_id,
                    description=(
                        f"Masuk DB: {discovered_total} | Dipindai: {scanned_total} | "
                        f"Confirmed: {confirmed_session} | Review: {review_session} | "
                        f"{r.root_domain} ({r.verdict}/{r.status})"
                    ),
                )

            try:
                results = asyncio.run(
                    scanner.scan_stream(
                        _combined_stream(),
                        mode=mode,
                        max_depth=depth,
                        on_discovered=_on_discovered,
                        on_result=_on_res,
                        should_skip=_should_skip,
                    )
                )
            except KeyboardInterrupt:
                interrupted = True
                console.print(
                    "\n[yellow]Dihentikan pengguna. Seluruh temuan yang masuk sudah tersimpan di SQLite; mengekspor hasil...[/yellow]"
                )

        verdicts = ["confirmed", "review"] if include_review else ["confirmed"]
        export_items = store.query(verdicts=verdicts)
        db_stats = store.stats()

    if results:
        _print_scan_summary(results)

    chosen_fmt = _infer_format(out, "md")
    export_results(export_items, out, fmt=chosen_fmt, md_style=style, granularity=granularity)
    breakdown = ", ".join(f"{k}={v}" for k, v in source_counts.items())
    if breakdown:
        console.print(f"Rincian discovery: {breakdown}")
    console.print(
        f"Status DB `{db}`: total={db_stats['total']}, confirmed={db_stats['confirmed']}, "
        f"review={db_stats['review']}, antrean_belum_dipindai={db_stats['discovered']}."
    )
    console.print(f"File koleksi disimpan ke `{out}` ({len(export_items)} entri).")
    if interrupted:
        raise typer.Exit(code=0)


@app.command()
def relate(
    domain: str = typer.Argument(..., help="Domain atau URL yang ingin ditelusuri keterkaitannya."),
    pivot: str = typer.Option(
        "links,redirect,ssl,dns,fingerprint",
        "--pivot",
        "-p",
        help="Metode pivot dipisah koma: links, redirect, ssl, dns, fingerprint.",
    ),
    scan_queued: bool = typer.Option(
        False,
        "--scan-queued",
        help="Langsung pindai seluruh kandidat hasil pivot (Aturan P3: wajib scan sebelum masuk koleksi).",
    ),
    db: Path = typer.Option(DEFAULT_DB_PATH, "--db", help="Database SQLite lokal."),
    out: Optional[Path] = typer.Option(
        None, "--out", "-o", help="Simpan daftar kandidat atau hasil scan pivot ke file .md."
    ),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c", help="Lokasi file konfigurasi."),
) -> None:
    """Cari website lain yang terkait lewat tautan, redirect, DNS, sertifikat SSL, dan sidik jari halaman."""
    cfg = load_config(config_path)
    pivots = [p.strip() for p in pivot.split(",") if p.strip()]

    with ScanStore(db) as store:
        report, _ = asyncio.run(run_pivot(domain, cfg, pivots=pivots, store=store))

        table = Table(title=f"Hasil Pivot Keterkaitan: {report.target_domain}")
        table.add_column("Jenis Sinyal", style="bold")
        table.add_column("Temuan")
        table.add_row("DNS A", ", ".join(report.a_records) or "-")
        table.add_row("DNS NS", ", ".join(report.ns_records) or "-")
        table.add_row("DNS CNAME", ", ".join(report.cname_records) or "-")
        table.add_row("TLS SAN", ", ".join(report.tls_san_domains[:10]) or "-")
        table.add_row("crt.sh", ", ".join(report.crtsh_domains[:10]) or "-")
        table.add_row("Tautan / Redirect", ", ".join(report.link_domains[:10]) or "-")
        table.add_row("Sidik Jari Lokal", ", ".join(report.fingerprint_domains[:10]) or "-")
        console.print(table)
        console.print(
            f"Total kandidat antrean scan hasil pivot: {len(report.queued_candidates)} "
            "(tidak otomatis masuk koleksi sebelum dipindai)."
        )

        if scan_queued and report.queued_candidates:
            scanner = PageScanner(cfg)
            scanned = asyncio.run(
                scanner.scan_batch(
                    report.queued_candidates,
                    max_depth=0,
                    source_label=f"pivot:{report.target_domain}",
                    on_result=store.upsert,
                )
            )
            _print_scan_summary(scanned)
            if out:
                export_results(
                    [r for r in scanned if r.verdict in ("confirmed", "review")],
                    out,
                    fmt=_infer_format(out, "md"),
                )
                console.print(f"Hasil scan pivot diekspor ke `{out}`.")
        elif out:
            lines = [
                f"# Kandidat Pivot dari `{report.target_domain}`",
                "",
                f"Waktu: {utc_now_iso()}",
                "",
            ]
            lines.extend(f"- `{u}`" for u in report.queued_candidates)
            out.write_text("\n".join(lines) + "\n", encoding="utf-8")
            console.print(f"Daftar kandidat pivot disimpan ke `{out}`.")


@app.command(name="export")
def export_cmd(
    db: Path = typer.Argument(DEFAULT_DB_PATH, help="Database SQLite sumber."),
    fmt: ExportFormat = typer.Option(
        "md",
        "--format",
        "-f",
        help="Format output: md, csv, json, hosts, adguard, pihole, aduankonten.",
    ),
    style: MdStyle = typer.Option("table", "--style", help="Gaya Markdown: table atau list."),
    granularity: Granularity = typer.Option(
        "url", "--granularity", help="Tingkat alamat: url atau domain."
    ),
    verdict: str = typer.Option(
        "confirmed",
        "--verdict",
        "-v",
        help="Filter verdict dipisah koma: confirmed, review, clean, atau all.",
    ),
    relationship: Optional[str] = typer.Option(
        None,
        "--relationship",
        "-r",
        help="Filter peran dipisah koma: direct, mirror, compromised, affiliate.",
    ),
    out: Path = typer.Option(
        Path("judol-list.md"), "--out", "-o", help="Path file hasil ekspor."
    ),
) -> None:
    """Ekspor koleksi alamat dari database SQLite lokal ke file .md, .csv, .json, atau format lain."""
    if not db.exists():
        console.print(f"[red]Database `{db}` tidak ditemukan.[/red]")
        raise typer.Exit(code=1)

    verdicts = None if verdict.lower() == "all" else [v.strip() for v in verdict.split(",") if v.strip()]
    relationships = (
        [r.strip() for r in relationship.split(",") if r.strip()] if relationship else None
    )

    with ScanStore(db) as store:
        items = store.query(verdicts=verdicts, relationships=relationships)

    export_results(items, out, fmt=fmt, md_style=style, granularity=granularity)
    console.print(f"Berhasil mengekspor {len(items)} entri ke `{out}` (format={fmt}).")


@app.command()
def stats(
    db: Path = typer.Option(DEFAULT_DB_PATH, "--db", help="Database SQLite lokal."),
) -> None:
    """Tampilkan ringkasan jumlah alamat tersimpan di database lokal."""
    if not db.exists():
        console.print(f"Database `{db}` belum ada.")
        return
    with ScanStore(db) as store:
        data = store.stats()
    table = Table(title=f"Statistik Koleksi ({db})")
    table.add_column("Kategori")
    table.add_column("Jumlah", justify="right")
    for k, v in data.items():
        table.add_row(k, str(v))
    console.print(table)


@keywords_app.command("list")
def kw_list(
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c"),
) -> None:
    """Tampilkan daftar keyword aktif dan nonaktif."""
    cfg = load_config(config_path)
    table = Table(title=f"Daftar Keyword ({config_path})")
    table.add_column("#", justify="right")
    table.add_column("Pola")
    table.add_column("Tipe")
    table.add_column("Bobot", justify="right")
    table.add_column("Aktif")
    for idx, kw in enumerate(cfg.keywords, start=1):
        table.add_row(str(idx), kw.pattern, kw.type, str(kw.weight), "ya" if kw.enabled else "tidak")
    console.print(table)


@keywords_app.command("add")
def kw_add(
    pattern: str = typer.Argument(..., help="Kata kunci atau pola regex."),
    weight: int = typer.Option(20, "--weight", "-w", min=1, max=100),
    regex: bool = typer.Option(False, "--regex", help="Tandai sebagai pola regular expression."),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c"),
) -> None:
    """Tambahkan keyword baru ke file konfigurasi."""
    cfg = load_config(config_path)
    for existing in cfg.keywords:
        if existing.pattern.lower() == pattern.lower():
            existing.weight = weight
            existing.type = "regex" if regex else "literal"
            existing.enabled = True
            save_config(cfg, config_path)
            console.print(f"Keyword `{pattern}` diperbarui (bobot={weight}).")
            return
    cfg.keywords.append(
        KeywordRule(pattern=pattern, type="regex" if regex else "literal", weight=weight, enabled=True)
    )
    save_config(cfg, config_path)
    console.print(f"Keyword `{pattern}` ditambahkan ke `{config_path}`.")


@keywords_app.command("remove")
def kw_remove(
    pattern: str = typer.Argument(..., help="Kata kunci yang ingin dihapus."),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c"),
) -> None:
    """Hapus keyword dari file konfigurasi."""
    cfg = load_config(config_path)
    before = len(cfg.keywords)
    cfg.keywords = [k for k in cfg.keywords if k.pattern.lower() != pattern.lower()]
    if len(cfg.keywords) == before:
        console.print(f"Keyword `{pattern}` tidak ditemukan.")
        raise typer.Exit(code=1)
    save_config(cfg, config_path)
    console.print(f"Keyword `{pattern}` dihapus dari `{config_path}`.")


@keywords_app.command("import")
def kw_import(
    file_path: Path = typer.Argument(..., help="File sumber keyword (.md, .txt, .csv, .json, .yaml)."),
    weight: int = typer.Option(20, "--weight", "-w", help="Bobot bawaan jika file tidak memuat bobot."),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c"),
) -> None:
    """Impor daftar keyword dari file luar ke file konfigurasi."""
    cfg = load_config(config_path)
    incoming = parse_keywords_file(file_path, default_weight=weight)
    existing_patterns = {k.pattern.lower() for k in cfg.keywords}
    added = 0
    for rule in incoming:
        if rule.pattern.lower() not in existing_patterns:
            cfg.keywords.append(rule)
            existing_patterns.add(rule.pattern.lower())
            added += 1
    save_config(cfg, config_path)
    console.print(f"Berhasil mengimpor {added} keyword baru dari `{file_path}`.")


@keywords_app.command("export")
def kw_export(
    out: Path = typer.Argument(..., help="Path file tujuan (.md atau .json)."),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c"),
) -> None:
    """Ekspor daftar keyword saat ini ke file .md atau .json."""
    cfg = load_config(config_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".json":
        import json

        out.write_text(
            json.dumps([k.model_dump() for k in cfg.keywords], indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    else:
        lines = [
            "# Daftar Keyword Judol Scanner",
            "",
            "| Pattern | Tipe | Bobot | Aktif |",
            "|---|---|---|---|",
        ]
        for k in cfg.keywords:
            lines.append(f"| `{k.pattern}` | `{k.type}` | {k.weight} | {'ya' if k.enabled else 'tidak'} |")
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    console.print(f"Daftar keyword diekspor ke `{out}`.")


def _infer_format(path: Path, default_fmt: ExportFormat) -> ExportFormat:
    ext = path.suffix.lower()
    if ext == ".md":
        return "md"
    if ext == ".csv":
        return "csv"
    if ext == ".json":
        return "json"
    return default_fmt


if __name__ == "__main__":
    app()
