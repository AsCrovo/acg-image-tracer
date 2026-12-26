"""SQLite perceptual-hash cache to avoid duplicate AI/search quota consumption."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .image_hash import hamming_distance


@dataclass(slots=True)
class CacheRecord:
    sha256: str
    dhash: int
    stage1: dict[str, Any] | None
    stage2: dict[str, Any] | None
    matched_by: str  # "sha256" | "dhash"
    hamming_dist: int


class TraceCache:
    """Thread-safe SQLite store indexed by SHA256 and 64-bit dHash."""

    def __init__(self, db_path: str = "./tracer_cache.db", max_entries: int = 5000) -> None:
        self._db_path = db_path
        self._max_entries = max(100, int(max_entries))
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            if self._db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trace_cache (
                    sha256 TEXT PRIMARY KEY,
                    dhash_hex TEXT NOT NULL,
                    stage1_json TEXT,
                    stage2_json TEXT,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_trace_cache_updated ON trace_cache(updated_at DESC)"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _parse_json(raw: str | None) -> dict[str, Any] | None:
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    def lookup(self, sha256: str, dhash: int, max_hamming: int = 4) -> CacheRecord | None:
        """Look up by exact SHA256 first, then perceptual dHash Hamming distance."""
        with self._lock:
            row = self._conn.execute(
                "SELECT sha256, dhash_hex, stage1_json, stage2_json FROM trace_cache WHERE sha256 = ?",
                (sha256,),
            ).fetchone()
            if row is not None:
                return CacheRecord(
                    sha256=row["sha256"],
                    dhash=int(row["dhash_hex"], 16),
                    stage1=self._parse_json(row["stage1_json"]),
                    stage2=self._parse_json(row["stage2_json"]),
                    matched_by="sha256",
                    hamming_dist=0,
                )

            if dhash == 0 or max_hamming < 0:
                return None

            rows = self._conn.execute(
                "SELECT sha256, dhash_hex FROM trace_cache ORDER BY updated_at DESC LIMIT ?",
                (self._max_entries,),
            ).fetchall()

            best_sha = ""
            best_dist = max_hamming + 1
            for candidate in rows:
                cand_dhash = int(candidate["dhash_hex"], 16)
                if cand_dhash == 0:
                    continue
                dist = hamming_distance(dhash, cand_dhash)
                if dist <= max_hamming and dist < best_dist:
                    best_dist = dist
                    best_sha = candidate["sha256"]
                    if dist == 0:
                        break

            if best_sha:
                best_row = self._conn.execute(
                    "SELECT sha256, dhash_hex, stage1_json, stage2_json FROM trace_cache WHERE sha256 = ?",
                    (best_sha,),
                ).fetchone()
                if best_row is not None:
                    return CacheRecord(
                        sha256=best_row["sha256"],
                        dhash=int(best_row["dhash_hex"], 16),
                        stage1=self._parse_json(best_row["stage1_json"]),
                        stage2=self._parse_json(best_row["stage2_json"]),
                        matched_by="dhash",
                        hamming_dist=best_dist,
                    )
            return None

    def _prune_locked(self) -> None:
        self._conn.execute(
            """
            DELETE FROM trace_cache
            WHERE sha256 NOT IN (
                SELECT sha256 FROM trace_cache ORDER BY updated_at DESC, rowid DESC LIMIT ?
            )
            """,
            (self._max_entries,),
        )

    def save_stage1(self, sha256: str, dhash: int, stage1_data: dict[str, Any]) -> None:
        now = int(time.time())
        dhash_hex = f"{dhash & 0xFFFFFFFFFFFFFFFF:016x}"
        payload = json.dumps(stage1_data, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO trace_cache (sha256, dhash_hex, stage1_json, stage2_json, updated_at)
                VALUES (?, ?, ?, NULL, ?)
                ON CONFLICT(sha256) DO UPDATE SET
                    dhash_hex = excluded.dhash_hex,
                    stage1_json = excluded.stage1_json,
                    updated_at = excluded.updated_at
                """,
                (sha256, dhash_hex, payload, now),
            )
            self._prune_locked()
            self._conn.commit()

    def save_stage2(self, sha256: str, dhash: int, stage2_data: dict[str, Any]) -> None:
        now = int(time.time())
        dhash_hex = f"{dhash & 0xFFFFFFFFFFFFFFFF:016x}"
        payload = json.dumps(stage2_data, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO trace_cache (sha256, dhash_hex, stage1_json, stage2_json, updated_at)
                VALUES (?, ?, NULL, ?, ?)
                ON CONFLICT(sha256) DO UPDATE SET
                    dhash_hex = excluded.dhash_hex,
                    stage2_json = excluded.stage2_json,
                    updated_at = excluded.updated_at
                """,
                (sha256, dhash_hex, payload, now),
            )
            self._prune_locked()
            self._conn.commit()

    def stats(self) -> dict[str, int]:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM trace_cache").fetchone()[0]
            stage2_count = self._conn.execute(
                "SELECT COUNT(*) FROM trace_cache WHERE stage2_json IS NOT NULL"
            ).fetchone()[0]
            return {"total_entries": int(total), "stage2_entries": int(stage2_count)}
