from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from judol_scanner import cli as cli_module
from judol_scanner.cli import app
from judol_scanner.config import save_config
from judol_scanner.models import AppConfig, KeywordRule
from judol_scanner.scanner import PageScanner
from judol_scanner.storage import ScanStore


def _mock_handler(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    path = request.url.path
    ua = (request.headers.get("user-agent") or "").lower()

    if host == "slot-resmi.example" and path == "/direct-slot":
        html = """
        <html>
        <head><title>Slot Gacor Maxwin Resmi</title></head>
        <body>
            <a href="/register">Daftar Slot</a>
            <a href="/deposit">Deposit QRIS</a>
            <a href="https://mirror-resmi.example/register">Link Alternatif</a>
            <p>Deposit cepat via BCA, BRI, BNI, DANA, OVO, QRIS tanpa potongan. Withdraw 24 jam.</p>
            <iframe src="https://cdn.pragmatic-provider.example/game"></iframe>
        </body>
        </html>
        """
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    if host == "mirror-resmi.example":
        return httpx.Response(
            302,
            headers={"location": "https://slot-resmi.example/direct-slot"},
        )

    if host == "media-berita.example" and path == "/berita":
        html = """
        <html>
        <head><title>Siaran Pers Satgas Judi Online</title></head>
        <body>
            <p>Siaran pers resmi pemberantasan judi online oleh satgas judi online.</p>
        </body>
        </html>
        """
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    if host == "waf-site.example" and path == "/blocked":
        return httpx.Response(
            403,
            text="<html><body>Attention Required! | Cloudflare</body></html>",
            headers={"content-type": "text/html"},
        )

    if host == "cloaked-blog.example" and path == "/cloaked":
        if "googlebot" in ua:
            html = """
            <html>
            <head><title>Situs Slot Gacor Maxwin</title></head>
            <body>
                <p>Daftar slot gacor deposit pulsa QRIS BCA BRI DANA OVO withdraw cepat.</p>
                <iframe src="https://games.pgsoft-provider.example/slot"></iframe>
            </body>
            </html>
            """
        else:
            html = "<html><head><title>Catatan Harian</title></head><body><p>Blog biasa.</p></body></html>"
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    if host == "slot88-diblokir.xyz":
        return httpx.Response(
            200,
            text="<html><body><h1>Situs Diblokir</h1><p>Sesuai peraturan Kementerian Komunikasi dan Digital (TrustPositif).</p></body></html>",
            headers={"content-type": "text/html"},
        )

    return httpx.Response(404, text="<html><body>Not found</body></html>")


@pytest.mark.asyncio
async def test_scanner_e2e_transport_and_expansion(tmp_path: Path) -> None:
    cfg = AppConfig(
        keywords=[KeywordRule(pattern="slot gacor", type="literal", weight=25)],
        negative_context_phrases=["pemberantasan judi online", "satgas judi online", "siaran pers"],
    )
    transport = httpx.MockTransport(_mock_handler)
    scanner = PageScanner(cfg, check_cloaking=True, transport=transport)
    targets = [
        "https://slot-resmi.example/direct-slot",
        "https://mirror-resmi.example/",
        "https://media-berita.example/berita",
        "https://waf-site.example/blocked",
        "https://cloaked-blog.example/cloaked",
        "https://slot88-diblokir.xyz/daftar",
    ]

    results = await scanner.scan_batch(
        targets,
        mode="hybrid",
        max_depth=0,
        candidate_meta={
            "https://slot88-diblokir.xyz/daftar": {
                "title": "Slot Gacor Resmi",
                "snippet": "Daftar slot deposit QRIS",
                "source": "ddg",
            }
        },
    )
    by_url = {r.url: r for r in results}

    assert by_url["https://slot-resmi.example/direct-slot"].verdict == "confirmed"
    assert by_url["https://slot-resmi.example/direct-slot"].relationship_type == "direct"
    assert "mirror-resmi.example" in by_url["https://slot-resmi.example/direct-slot"].outbound_related_domains

    assert by_url["https://mirror-resmi.example/"].verdict == "confirmed"
    assert by_url["https://mirror-resmi.example/"].relationship_type == "mirror"
    assert by_url["https://mirror-resmi.example/"].redirect_chain == [
        "https://mirror-resmi.example/",
        "https://slot-resmi.example/direct-slot",
    ]

    assert by_url["https://media-berita.example/berita"].verdict == "clean"
    assert by_url["https://waf-site.example/blocked"].status == "blocked"
    assert by_url["https://cloaked-blog.example/cloaked"].verdict == "confirmed"
    assert any(
        e.rule_id == "cloaking_detected"
        for e in by_url["https://cloaked-blog.example/cloaked"].evidence
    )
    assert by_url["https://slot88-diblokir.xyz/daftar"].status == "isp_blocked"
    assert by_url["https://slot88-diblokir.xyz/daftar"].verdict == "confirmed"

    db_path = tmp_path / "e2e.db"
    with ScanStore(db_path) as store:
        store.upsert_many(results)
        assert store.stats()["confirmed"] == 4
        assert store.stats()["isp_blocked"] == 1
        assert store.stats()["blocked"] == 1


def test_cli_scan_keywords_and_export_md(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    cfg_path = tmp_path / "config.json"
    db_path = tmp_path / "scan.db"
    out_md = tmp_path / "judol-list.md"

    save_config(
        AppConfig(
            keywords=[KeywordRule(pattern="slot gacor", type="literal", weight=25)],
            negative_context_phrases=["satgas judi online", "siaran pers"],
        ),
        cfg_path,
    )

    orig_init = PageScanner.__init__

    def _patched_init(self, config, use_js=False, check_cloaking=False, transport=None):
        orig_init(
            self,
            config,
            use_js=use_js,
            check_cloaking=check_cloaking,
            transport=transport or httpx.MockTransport(_mock_handler),
        )

    monkeypatch.setattr(cli_module.PageScanner, "__init__", _patched_init)

    add_res = runner.invoke(
        app, ["keywords", "add", "pola gacor", "--weight", "20", "--config", str(cfg_path)]
    )
    assert add_res.exit_code == 0

    scan_res = runner.invoke(
        app,
        [
            "scan",
            "https://slot-resmi.example/direct-slot",
            "--mode",
            "keywordless",
            "--depth",
            "1",
            "--db",
            str(db_path),
            "--out",
            str(out_md),
            "--config",
            str(cfg_path),
        ],
    )
    assert scan_res.exit_code == 0, scan_res.output
    assert out_md.exists()
    content = out_md.read_text(encoding="utf-8")
    assert "`https://slot-resmi.example/direct-slot`" in content
    assert "## Penyedia Langsung (`direct`)" in content
    assert "## Mirror / Link Alternatif (`mirror`)" in content
    assert "`https://mirror-resmi.example/register`" in content

    stats_res = runner.invoke(app, ["stats", "--db", str(db_path)])
    assert stats_res.exit_code == 0


@pytest.mark.asyncio
async def test_streaming_pipeline_persists_one_by_one(tmp_path: Path) -> None:
    cfg = AppConfig(
        keywords=[KeywordRule(pattern="slot gacor", type="literal", weight=25)],
    )
    db_path = tmp_path / "stream.db"
    transport = httpx.MockTransport(_mock_handler)
    scanner = PageScanner(cfg, transport=transport)

    discovered_order: list[str] = []
    scanned_order: list[str] = []

    async def _mock_stream():
        yield (
            "https://slot-resmi.example/direct-slot",
            "ddg",
            {"title": "Slot Gacor", "source": "ddg"},
        )
        yield (
            "https://slot88-diblokir.xyz/daftar",
            "urlscan",
            {"title": "Slot Gacor Resmi", "source": "urlscan"},
        )

    with ScanStore(db_path) as store:
        def _on_discovered(url: str, origin: str, meta: dict[str, str]) -> bool:
            from judol_scanner.normalizer import extract_root_domain

            inserted = store.record_discovered(
                url, extract_root_domain(url), origin, title=meta.get("title", "")
            )
            # Confirm row is immediately readable in SQLite right when discovered
            assert store.stats()["total"] >= len(discovered_order) + 1
            discovered_order.append(url)
            return inserted

        def _on_res(res) -> None:
            store.upsert(res)
            scanned_order.append(res.url)

        await scanner.scan_stream(
            _mock_stream(),
            mode="hybrid",
            max_depth=1,
            on_discovered=_on_discovered,
            on_result=_on_res,
        )

        # Depth-1 expansion should also have discovered and scanned mirror-resmi.example/register
        assert "https://slot-resmi.example/direct-slot" in discovered_order
        assert "https://slot88-diblokir.xyz/daftar" in discovered_order
        assert "https://mirror-resmi.example/register" in discovered_order
        assert len(scanned_order) == len(discovered_order)
        st = store.stats()
        assert st["confirmed"] == 3
        assert st["discovered"] == 0
        assert st["isp_blocked"] == 1
