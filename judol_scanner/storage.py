from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from judol_scanner.models import EvidenceItem, FingerprintData, ScanResult, utc_now_iso

DEFAULT_DB_PATH = Path("judol_scanner.db")


class ScanStore:
    def __init__(self, path: Path | str = DEFAULT_DB_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS scan_results (
                url TEXT PRIMARY KEY,
                final_url TEXT,
                root_domain TEXT NOT NULL,
                status TEXT NOT NULL,
                http_status INTEGER,
                title TEXT,
                scan_mode TEXT NOT NULL,
                score INTEGER NOT NULL,
                verdict TEXT NOT NULL,
                relationship_type TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                discovered_from_json TEXT NOT NULL,
                redirect_chain_json TEXT NOT NULL,
                outbound_related_json TEXT NOT NULL,
                fingerprints_json TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                error TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_scan_verdict ON scan_results (verdict);
            CREATE INDEX IF NOT EXISTS idx_scan_domain ON scan_results (root_domain);
            CREATE INDEX IF NOT EXISTS idx_scan_relationship ON scan_results (relationship_type);
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> ScanStore:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @staticmethod
    def _merge_unique(existing: list[str], incoming: list[str]) -> list[str]:
        merged = list(existing)
        seen = set(existing)
        for item in incoming:
            if item and item not in seen:
                seen.add(item)
                merged.append(item)
        return merged

    def record_discovered(
        self,
        url: str,
        root_domain: str,
        source: str,
        title: str = "",
        scan_mode: str = "hybrid",
    ) -> bool:
        """Persist a newly discovered URL immediately into SQLite.

        Returns True if a brand-new row was inserted, False if it already existed
        (in which case only discovered_from and last_seen_at are updated without
        overwriting any completed scan result).
        """
        cur = self._conn.execute(
            "SELECT discovered_from_json FROM scan_results WHERE url = ?",
            (url,),
        )
        row = cur.fetchone()
        now = utc_now_iso()

        if row:
            old_from = json.loads(row["discovered_from_json"])
            merged_from = self._merge_unique(old_from, [source] if source else [])
            self._conn.execute(
                """
                UPDATE scan_results
                SET last_seen_at = ?, discovered_from_json = ?
                WHERE url = ?
                """,
                (now, json.dumps(merged_from, ensure_ascii=False), url),
            )
            self._conn.commit()
            return False

        self._conn.execute(
            """
            INSERT INTO scan_results (
                url, final_url, root_domain, status, http_status, title,
                scan_mode, score, verdict, relationship_type,
                first_seen_at, last_seen_at,
                discovered_from_json, redirect_chain_json, outbound_related_json,
                fingerprints_json, evidence_json, error
            ) VALUES (?, ?, ?, 'discovered', NULL, ?, ?, 0, 'clean', 'unknown', ?, ?, ?, ?, '[]', ?, '[]', NULL)
            """,
            (
                url,
                None,
                root_domain,
                title[:200],
                scan_mode,
                now,
                now,
                json.dumps([source] if source else [], ensure_ascii=False),
                json.dumps([url], ensure_ascii=False),
                FingerprintData().model_dump_json(),
            ),
        )
        self._conn.commit()
        return True

    def has_been_scanned(self, url: str) -> bool:
        row = self._conn.execute(
            "SELECT status FROM scan_results WHERE url = ?",
            (url,),
        ).fetchone()
        if not row:
            return False
        return row["status"] != "discovered"

    def upsert(self, result: ScanResult) -> None:
        cur = self._conn.execute(
            "SELECT first_seen_at, discovered_from_json, outbound_related_json FROM scan_results WHERE url = ?",
            (result.url,),
        )
        row = cur.fetchone()
        now = utc_now_iso()

        if row:
            first_seen = row["first_seen_at"]
            old_from = json.loads(row["discovered_from_json"])
            old_out = json.loads(row["outbound_related_json"])
            merged_from = self._merge_unique(old_from, result.discovered_from)
            merged_out = self._merge_unique(old_out, result.outbound_related_domains)
        else:
            first_seen = result.first_seen_at or now
            merged_from = list(dict.fromkeys(result.discovered_from))
            merged_out = list(dict.fromkeys(result.outbound_related_domains))

        last_seen = result.last_seen_at or now

        self._conn.execute(
            """
            INSERT INTO scan_results (
                url, final_url, root_domain, status, http_status, title,
                scan_mode, score, verdict, relationship_type,
                first_seen_at, last_seen_at,
                discovered_from_json, redirect_chain_json, outbound_related_json,
                fingerprints_json, evidence_json, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                final_url = excluded.final_url,
                root_domain = excluded.root_domain,
                status = excluded.status,
                http_status = excluded.http_status,
                title = excluded.title,
                scan_mode = excluded.scan_mode,
                score = excluded.score,
                verdict = excluded.verdict,
                relationship_type = excluded.relationship_type,
                first_seen_at = ?,
                last_seen_at = excluded.last_seen_at,
                discovered_from_json = excluded.discovered_from_json,
                redirect_chain_json = excluded.redirect_chain_json,
                outbound_related_json = excluded.outbound_related_json,
                fingerprints_json = excluded.fingerprints_json,
                evidence_json = excluded.evidence_json,
                error = excluded.error
            """,
            (
                result.url,
                result.final_url,
                result.root_domain,
                result.status,
                result.http_status,
                result.title,
                result.scan_mode,
                result.score,
                result.verdict,
                result.relationship_type,
                first_seen,
                last_seen,
                json.dumps(merged_from, ensure_ascii=False),
                json.dumps(result.redirect_chain, ensure_ascii=False),
                json.dumps(merged_out, ensure_ascii=False),
                result.fingerprints.model_dump_json(),
                json.dumps([e.model_dump() for e in result.evidence], ensure_ascii=False),
                result.error,
                first_seen,
            ),
        )
        self._conn.commit()

    def upsert_many(self, results: list[ScanResult]) -> None:
        for res in results:
            self.upsert(res)

    @staticmethod
    def _row_to_model(row: sqlite3.Row) -> ScanResult:
        return ScanResult(
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            url=row["url"],
            final_url=row["final_url"],
            root_domain=row["root_domain"],
            status=row["status"],
            http_status=row["http_status"],
            title=row["title"] or "",
            scan_mode=row["scan_mode"],
            score=row["score"],
            verdict=row["verdict"],
            relationship_type=row["relationship_type"],
            discovered_from=json.loads(row["discovered_from_json"]),
            redirect_chain=json.loads(row["redirect_chain_json"]),
            outbound_related_domains=json.loads(row["outbound_related_json"]),
            fingerprints=FingerprintData.model_validate_json(row["fingerprints_json"]),
            evidence=[EvidenceItem.model_validate(x) for x in json.loads(row["evidence_json"])],
            error=row["error"],
        )

    def query(
        self,
        verdicts: list[str] | None = None,
        relationships: list[str] | None = None,
        statuses: list[str] | None = None,
    ) -> list[ScanResult]:
        clauses: list[str] = []
        params: list[str] = []
        if verdicts:
            placeholders = ",".join("?" for _ in verdicts)
            clauses.append(f"verdict IN ({placeholders})")
            params.extend(verdicts)
        if relationships:
            placeholders = ",".join("?" for _ in relationships)
            clauses.append(f"relationship_type IN ({placeholders})")
            params.extend(relationships)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM scan_results {where_sql} ORDER BY score DESC, url ASC"
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_model(r) for r in rows]

    def find_related_by_fingerprint(
        self,
        target_root: str,
        fingerprints: FingerprintData,
    ) -> list[str]:
        """Return other root_domains in local DB sharing template, favicon, livechat, or contacts."""
        all_rows = self.query(statuses=["completed"])
        matched_domains: list[str] = []
        seen: set[str] = {target_root}

        lc_set = set(fingerprints.livechat_ids)
        ga_set = set(fingerprints.analytics_ids)
        ct_set = set(fingerprints.contact_handles)

        for row in all_rows:
            if row.root_domain in seen:
                continue
            fp = row.fingerprints
            shared = (
                (fingerprints.favicon_sha256 and fp.favicon_sha256 == fingerprints.favicon_sha256)
                or (fingerprints.template_hash and fp.template_hash == fingerprints.template_hash)
                or bool(lc_set and lc_set.intersection(fp.livechat_ids))
                or bool(ga_set and ga_set.intersection(fp.analytics_ids))
                or bool(ct_set and ct_set.intersection(fp.contact_handles))
            )
            if shared:
                seen.add(row.root_domain)
                matched_domains.append(row.root_domain)
        return matched_domains

    def stats(self) -> dict[str, int]:
        counts = {
            "total": 0,
            "discovered": 0,
            "confirmed": 0,
            "review": 0,
            "clean": 0,
            "isp_blocked": 0,
            "blocked": 0,
            "error": 0,
        }
        rows = self._conn.execute(
            "SELECT verdict, status, COUNT(*) as c FROM scan_results GROUP BY verdict, status"
        ).fetchall()
        for row in rows:
            c = int(row["c"])
            counts["total"] += c
            if row["status"] == "discovered":
                counts["discovered"] += c
                continue
            if row["verdict"] in ("confirmed", "review", "clean"):
                counts[row["verdict"]] += c
            if row["status"] in ("isp_blocked", "blocked", "error"):
                counts[row["status"]] += c
        return counts
