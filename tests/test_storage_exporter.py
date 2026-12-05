import json
from pathlib import Path

from judol_scanner.exporter import export_results, render_markdown
from judol_scanner.models import EvidenceItem, FingerprintData, ScanResult
from judol_scanner.storage import ScanStore


def test_sqlite_store_deduplicates_and_merges_origins(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    with ScanStore(db_path) as store:
        r1 = ScanResult(
            url="https://slot-a.example/register",
            root_domain="slot-a.example",
            score=80,
            verdict="confirmed",
            relationship_type="direct",
            discovered_from=["ddg"],
            fingerprints=FingerprintData(template_hash="abcd1234", livechat_ids=["LC-99"]),
            evidence=[EvidenceItem(rule_id="test", source="heuristic", weight=80, detail="bukti")],
        )
        r2 = ScanResult(
            url="https://slot-a.example/register",
            root_domain="slot-a.example",
            score=85,
            verdict="confirmed",
            relationship_type="direct",
            discovered_from=["crtsh"],
            fingerprints=FingerprintData(template_hash="abcd1234", livechat_ids=["LC-99"]),
        )
        r3 = ScanResult(
            url="https://mirror-b.example/",
            root_domain="mirror-b.example",
            score=75,
            verdict="confirmed",
            relationship_type="mirror",
            discovered_from=["slot-a.example"],
            fingerprints=FingerprintData(template_hash="abcd1234", livechat_ids=["LC-99"]),
        )

        store.upsert(r1)
        store.upsert(r2)
        store.upsert(r3)

        rows = store.query(verdicts=["confirmed"])
        assert len(rows) == 2
        merged = next(r for r in rows if r.root_domain == "slot-a.example")
        assert merged.discovered_from == ["ddg", "crtsh"]
        assert merged.score == 85

        fp_related = store.find_related_by_fingerprint("slot-a.example", r1.fingerprints)
        assert fp_related == ["mirror-b.example"]


def test_exporters_markdown_csv_json_and_blocklist_safety(tmp_path: Path) -> None:
    items = [
        ScanResult(
            url="https://direct-a.example/daftar",
            root_domain="direct-a.example",
            score=85,
            verdict="confirmed",
            relationship_type="direct",
            discovered_from=["ddg"],
        ),
        ScanResult(
            url="https://direct-a.example/login",
            root_domain="direct-a.example",
            score=70,
            verdict="confirmed",
            relationship_type="direct",
            discovered_from=["crawl"],
        ),
        ScanResult(
            url="https://kampus-sah.ac.id/injeksi",
            root_domain="kampus-sah.ac.id",
            score=78,
            verdict="confirmed",
            relationship_type="compromised",
            discovered_from=["ddg"],
        ),
    ]

    md_table = render_markdown(items, md_style="table", granularity="domain")
    assert "`direct-a.example`" in md_table
    # Duplicate domain collapsed for direct, while compromised stays URL-level and separated
    assert md_table.count("| `direct-a.example` |") == 1
    assert "`https://kampus-sah.ac.id/injeksi`" in md_table
    assert "\u2014" not in md_table

    md_path = export_results(items, tmp_path / "judol-list.md", fmt="md", md_style="list")
    assert md_path.exists()
    assert "- `https://direct-a.example/daftar`" in md_path.read_text(encoding="utf-8")

    csv_path = export_results(items, tmp_path / "judol.csv", fmt="csv")
    assert "relationship_type" in csv_path.read_text(encoding="utf-8")

    json_path = export_results(items, tmp_path / "judol.json", fmt="json")
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(parsed) == 3

    hosts_path = export_results(items, tmp_path / "hosts.txt", fmt="hosts")
    hosts_text = hosts_path.read_text(encoding="utf-8")
    assert "0.0.0.0 direct-a.example" in hosts_text
    assert "kampus-sah.ac.id" not in hosts_text
