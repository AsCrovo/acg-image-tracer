"""SQLite persistence for cross-batch perceptual caching and checkpointed pause/resume."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .scanner import ScannedImage, hamming_distance


@dataclass(slots=True)
class CachedImageSearch:
    sha256: str
    dhash: int
    engine_hits: list[dict[str, Any]]
    scored: dict[str, Any]
    matched_by: str


@dataclass(slots=True)
class StoredBatchItem:
    run_id: str
    file_path: str
    file_name: str
    file_size: int
    width: int
    height: int
    sha256: str
    dhash_hex: str
    duplicate_of: str | None
    ai_local_note: str
    filename_clue: dict[str, Any]
    status: str  # "pending" | "done" | "error"
    engine_hits: list[dict[str, Any]]
    scored: dict[str, Any]


class PcTracerStore:
    """Thread-safe SQLite store backing cross-batch dHash cache and resumable batch runs."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS image_cache (
                    sha256 TEXT PRIMARY KEY,
                    dhash_hex TEXT NOT NULL,
                    engine_hits_json TEXT NOT NULL,
                    scored_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pc_cache_updated ON image_cache(updated_at DESC);

                CREATE TABLE IF NOT EXISTS batch_runs (
                    run_id TEXT PRIMARY KEY,
                    input_summary TEXT NOT NULL,
                    output_dir TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS batch_items (
                    run_id TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    width INTEGER NOT NULL,
                    height INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    dhash_hex TEXT NOT NULL,
                    duplicate_of TEXT,
                    ai_local_note TEXT NOT NULL,
                    filename_clue_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL,
                    engine_hits_json TEXT NOT NULL,
                    scored_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (run_id, file_path)
                );
                """
            )
            cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(batch_items)").fetchall()
            }
            if "filename_clue_json" not in cols:
                self._conn.execute(
                    "ALTER TABLE batch_items ADD COLUMN filename_clue_json TEXT NOT NULL DEFAULT '{}'"
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def lookup_cache(self, sha256: str, dhash: int, max_hamming: int = 4) -> CachedImageSearch | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT sha256, dhash_hex, engine_hits_json, scored_json FROM image_cache WHERE sha256 = ?",
                (sha256,),
            ).fetchone()
            if row is not None:
                return CachedImageSearch(
                    sha256=row["sha256"],
                    dhash=int(row["dhash_hex"], 16),
                    engine_hits=json.loads(row["engine_hits_json"]),
                    scored=json.loads(row["scored_json"]),
                    matched_by="sha256",
                )
            if dhash == 0 or max_hamming < 0:
                return None

            rows = self._conn.execute(
                "SELECT sha256, dhash_hex, engine_hits_json, scored_json FROM image_cache ORDER BY updated_at DESC LIMIT 8000"
            ).fetchall()
            best_row = None
            best_dist = max_hamming + 1
            for cand in rows:
                cand_dhash = int(cand["dhash_hex"], 16)
                if cand_dhash == 0:
                    continue
                dist = hamming_distance(dhash, cand_dhash)
                if dist <= max_hamming and dist < best_dist:
                    best_dist = dist
                    best_row = cand
                    if dist == 0:
                        break
            if best_row is not None:
                return CachedImageSearch(
                    sha256=best_row["sha256"],
                    dhash=int(best_row["dhash_hex"], 16),
                    engine_hits=json.loads(best_row["engine_hits_json"]),
                    scored=json.loads(best_row["scored_json"]),
                    matched_by=f"dhash(dist={best_dist})",
                )
            return None

    def save_cache(
        self,
        sha256: str,
        dhash: int,
        engine_hits: list[dict[str, Any]],
        scored: dict[str, Any],
    ) -> None:
        now = int(time.time())
        dhash_hex = f"{dhash & 0xFFFFFFFFFFFFFFFF:016x}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO image_cache (sha256, dhash_hex, engine_hits_json, scored_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(sha256) DO UPDATE SET
                    dhash_hex = excluded.dhash_hex,
                    engine_hits_json = excluded.engine_hits_json,
                    scored_json = excluded.scored_json,
                    updated_at = excluded.updated_at
                """,
                (
                    sha256,
                    dhash_hex,
                    json.dumps(engine_hits, ensure_ascii=False),
                    json.dumps(scored, ensure_ascii=False),
                    now,
                ),
            )
            self._conn.commit()

    def create_or_resume_run(
        self,
        run_id: str,
        input_summary: str,
        output_dir: str,
        scanned_items: list[ScannedImage],
    ) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO batch_runs (run_id, input_summary, output_dir, status, created_at, updated_at)
                VALUES (?, ?, ?, 'running', ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    output_dir = excluded.output_dir,
                    status = 'running',
                    updated_at = excluded.updated_at
                """,
                (run_id, input_summary, output_dir, now, now),
            )
            for item in scanned_items:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO batch_items (
                        run_id, file_path, file_name, file_size, width, height,
                        sha256, dhash_hex, duplicate_of, ai_local_note, filename_clue_json,
                        status, engine_hits_json, scored_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '[]', '{}', ?)
                    """,
                    (
                        run_id,
                        item.file_path,
                        item.file_name,
                        item.file_size,
                        item.width,
                        item.height,
                        item.sha256,
                        item.dhash_hex,
                        item.duplicate_of,
                        item.ai_local_note,
                        json.dumps(item.filename_clue.to_dict(), ensure_ascii=False),
                        now,
                    ),
                )
            self._conn.commit()

    def mark_run_status(self, run_id: str, status: str) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "UPDATE batch_runs SET status = ?, updated_at = ? WHERE run_id = ?",
                (status, now, run_id),
            )
            self._conn.commit()

    def save_item_result(
        self,
        run_id: str,
        file_path: str,
        status: str,
        engine_hits: list[dict[str, Any]],
        scored: dict[str, Any],
        filename_clue: dict[str, Any] | None = None,
    ) -> None:
        now = int(time.time())
        with self._lock:
            if filename_clue is not None:
                self._conn.execute(
                    """
                    UPDATE batch_items
                    SET status = ?, engine_hits_json = ?, scored_json = ?, filename_clue_json = ?, updated_at = ?
                    WHERE run_id = ? AND file_path = ?
                    """,
                    (
                        status,
                        json.dumps(engine_hits, ensure_ascii=False),
                        json.dumps(scored, ensure_ascii=False),
                        json.dumps(filename_clue, ensure_ascii=False),
                        now,
                        run_id,
                        file_path,
                    ),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE batch_items
                    SET status = ?, engine_hits_json = ?, scored_json = ?, updated_at = ?
                    WHERE run_id = ? AND file_path = ?
                    """,
                    (
                        status,
                        json.dumps(engine_hits, ensure_ascii=False),
                        json.dumps(scored, ensure_ascii=False),
                        now,
                        run_id,
                        file_path,
                    ),
                )
            self._conn.commit()

    def list_run_items(self, run_id: str) -> list[StoredBatchItem]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM batch_items WHERE run_id = ? ORDER BY rowid ASC",
                (run_id,),
            ).fetchall()
        out: list[StoredBatchItem] = []
        for r in rows:
            out.append(
                StoredBatchItem(
                    run_id=r["run_id"],
                    file_path=r["file_path"],
                    file_name=r["file_name"],
                    file_size=r["file_size"],
                    width=r["width"],
                    height=r["height"],
                    sha256=r["sha256"],
                    dhash_hex=r["dhash_hex"],
                    duplicate_of=r["duplicate_of"],
                    ai_local_note=r["ai_local_note"],
                    filename_clue=json.loads(r["filename_clue_json"] or "{}"),
                    status=r["status"],
                    engine_hits=json.loads(r["engine_hits_json"]),
                    scored=json.loads(r["scored_json"]),
                )
            )
        return out

    def list_recent_runs(self, limit: int = 15) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT run_id, input_summary, output_dir, status, created_at, updated_at FROM batch_runs ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def reset_items_for_rerun(self, run_id: str, file_paths: list[str]) -> int:
        """Reset specified batch items (and matching duplicates/cache entries) to pending for fresh rerun."""
        unique_paths = [p for p in dict.fromkeys(file_paths) if p]
        if not unique_paths:
            return 0
        now = int(time.time())
        with self._lock:
            shas: list[str] = []
            for idx in range(0, len(unique_paths), 400):
                chunk = unique_paths[idx : idx + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = self._conn.execute(
                    f"SELECT DISTINCT sha256 FROM batch_items WHERE run_id = ? AND file_path IN ({placeholders})",
                    (run_id, *chunk),
                ).fetchall()
                shas.extend(str(r["sha256"]) for r in rows if r["sha256"])
            unique_shas = list(dict.fromkeys(shas))

            reset_count = 0
            for idx in range(0, len(unique_paths), 400):
                chunk = unique_paths[idx : idx + 400]
                placeholders = ",".join("?" for _ in chunk)
                cur = self._conn.execute(
                    f"""
                    UPDATE batch_items
                    SET status = 'pending', engine_hits_json = '[]', scored_json = '{{}}', updated_at = ?
                    WHERE run_id = ? AND file_path IN ({placeholders})
                    """,
                    (now, run_id, *chunk),
                )
                reset_count += max(0, cur.rowcount or 0)

            for idx in range(0, len(unique_shas), 400):
                chunk = unique_shas[idx : idx + 400]
                placeholders = ",".join("?" for _ in chunk)
                cur_dup = self._conn.execute(
                    f"""
                    UPDATE batch_items
                    SET status = 'pending', engine_hits_json = '[]', scored_json = '{{}}', updated_at = ?
                    WHERE run_id = ? AND duplicate_of IN ({placeholders}) AND status != 'pending'
                    """,
                    (now, run_id, *chunk),
                )
                reset_count += max(0, cur_dup.rowcount or 0)
                self._conn.execute(
                    f"DELETE FROM image_cache WHERE sha256 IN ({placeholders})",
                    tuple(chunk),
                )

            self._conn.execute(
                "UPDATE batch_runs SET status = 'running', updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
            self._conn.commit()
        return reset_count
