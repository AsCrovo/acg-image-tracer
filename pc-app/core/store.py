"""SQLite persistence for cross-batch perceptual caching and checkpointed pause/resume."""

from __future__ import annotations

import csv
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
    starred: bool = False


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
            self._conn.execute("PRAGMA busy_timeout=5000")
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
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
                CREATE INDEX IF NOT EXISTS idx_batch_items_updated ON batch_items(updated_at DESC);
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
            if "starred" not in cols:
                self._conn.execute(
                    "ALTER TABLE batch_items ADD COLUMN starred INTEGER NOT NULL DEFAULT 0"
                )
            run_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(batch_runs)").fetchall()
            }
            if "starred" not in run_cols:
                self._conn.execute(
                    "ALTER TABLE batch_runs ADD COLUMN starred INTEGER NOT NULL DEFAULT 0"
                )
            if "note" not in run_cols:
                self._conn.execute(
                    "ALTER TABLE batch_runs ADD COLUMN note TEXT NOT NULL DEFAULT ''"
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
                "SELECT sha256, dhash_hex FROM image_cache ORDER BY updated_at DESC LIMIT 8000"
            ).fetchall()
            best_sha = ""
            best_dist = max_hamming + 1
            for cand in rows:
                cand_dhash = int(cand["dhash_hex"], 16)
                if cand_dhash == 0:
                    continue
                dist = hamming_distance(dhash, cand_dhash)
                if dist <= max_hamming and dist < best_dist:
                    best_dist = dist
                    best_sha = cand["sha256"]
                    if dist == 0:
                        break
            if best_sha:
                best_row = self._conn.execute(
                    "SELECT sha256, dhash_hex, engine_hits_json, scored_json FROM image_cache WHERE sha256 = ?",
                    (best_sha,),
                ).fetchone()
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

    @staticmethod
    def _row_to_stored_item(r: sqlite3.Row) -> StoredBatchItem:
        return StoredBatchItem(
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
            starred=bool(r["starred"]) if "starred" in r.keys() else False,
        )

    def list_run_items(self, run_id: str) -> list[StoredBatchItem]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM batch_items WHERE run_id = ? ORDER BY rowid ASC",
                (run_id,),
            ).fetchall()
        return [self._row_to_stored_item(r) for r in rows]

    def list_recent_runs(self, limit: int = 15) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT run_id, input_summary, output_dir, status, created_at, updated_at FROM batch_runs ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_runs_with_stats(self, limit: int = 50, starred_only: bool = False) -> list[dict[str, Any]]:
        """List historical batch runs enriched with item & tier counts."""
        where_clause = "WHERE starred = 1" if starred_only else ""
        with self._lock:
            run_rows = self._conn.execute(
                f"SELECT run_id, input_summary, output_dir, status, created_at, updated_at, starred, note FROM batch_runs {where_clause} ORDER BY starred DESC, updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            if not run_rows:
                return []
            stats_by_run: dict[str, dict[str, int]] = {
                r["run_id"]: {
                    "total_count": 0,
                    "done_count": 0,
                    "matched_count": 0,
                    "ambiguous_count": 0,
                    "ai_local_count": 0,
                    "unmatched_count": 0,
                }
                for r in run_rows
            }
            run_ids = list(stats_by_run.keys())
            for idx in range(0, len(run_ids), 400):
                chunk = run_ids[idx : idx + 400]
                placeholders = ",".join("?" for _ in chunk)
                item_rows = self._conn.execute(
                    f"SELECT run_id, status, scored_json FROM batch_items WHERE run_id IN ({placeholders})",
                    tuple(chunk),
                ).fetchall()
                for ir in item_rows:
                    st_dict = stats_by_run.get(ir["run_id"])
                    if st_dict is None:
                        continue
                    st_dict["total_count"] += 1
                    if ir["status"] == "done":
                        st_dict["done_count"] += 1
                    try:
                        scored = json.loads(ir["scored_json"] or "{}")
                    except ValueError:
                        scored = {}
                    tier = scored.get("tier")
                    if tier == "MATCHED":
                        st_dict["matched_count"] += 1
                    elif tier == "AMBIGUOUS":
                        st_dict["ambiguous_count"] += 1
                    elif tier == "AI_LOCAL":
                        st_dict["ai_local_count"] += 1
                    elif tier == "UNMATCHED":
                        st_dict["unmatched_count"] += 1
        out: list[dict[str, Any]] = []
        for r in run_rows:
            d = dict(r)
            d["starred"] = bool(d.get("starred"))
            d["note"] = str(d.get("note") or "")
            d.update(stats_by_run[r["run_id"]])
            out.append(d)
        return out

    def search_history_items(
        self,
        query: str = "",
        tier: str = "ALL",
        run_id: str | None = None,
        starred_only: bool = False,
        limit: int = 300,
    ) -> list[StoredBatchItem]:
        """Search completed historical batch items across all runs or within one run."""
        q = (query or "").strip().lower()
        target_tier = (tier or "ALL").strip().upper()
        max_rows = max(1, limit)
        sql = "SELECT * FROM batch_items WHERE status = 'done'"
        params: list[Any] = []
        if run_id:
            sql += " AND run_id = ?"
            params.append(run_id)
        if starred_only:
            sql += " AND starred = 1"
        if q:
            like = f"%{q}%"
            sql += (
                " AND (LOWER(file_name) LIKE ? OR LOWER(file_path) LIKE ?"
                " OR LOWER(scored_json) LIKE ? OR LOWER(filename_clue_json) LIKE ?)"
            )
            params.extend([like, like, like, like])
        sql += " ORDER BY updated_at DESC, rowid DESC"
        if target_tier == "ALL" and run_id:
            sql += " LIMIT ?"
            params.append(max_rows)
        elif target_tier == "ALL" and not q:
            sql += " LIMIT ?"
            params.append(max_rows * 3)

        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()

        seen_paths: set[str] = set()
        out: list[StoredBatchItem] = []

        for r in rows:
            fp = str(r["file_path"] or "")
            if not run_id:
                if fp in seen_paths:
                    continue
                seen_paths.add(fp)

            item = self._row_to_stored_item(r)
            scored = item.scored or {}
            item_tier = str(scored.get("tier") or "").upper()
            if target_tier != "ALL" and item_tier != target_tier:
                continue

            if q:
                clue = item.filename_clue or {}
                haystack_parts = [
                    item.file_name,
                    item.file_path,
                    scored.get("best_artist", ""),
                    scored.get("best_work", ""),
                    scored.get("best_character", ""),
                    scored.get("best_title", ""),
                    scored.get("best_pid", ""),
                    scored.get("best_author_id", ""),
                    scored.get("best_source_url", ""),
                    scored.get("best_original_source_url", ""),
                    scored.get("best_engine", ""),
                    clue.get("pid", ""),
                    clue.get("author_id", ""),
                    clue.get("artist", ""),
                    clue.get("source_url", ""),
                ]
                haystack = " ".join(str(x or "") for x in haystack_parts).lower()
                if q not in haystack:
                    continue

            out.append(item)
            if len(out) >= max(1, limit):
                break
        return out

    def set_run_starred(self, run_id: str, starred: bool) -> bool:
        """Star or unstar a historical batch run (starred runs survive unstarred cleanup)."""
        if not run_id:
            return False
        with self._lock:
            cur = self._conn.execute(
                "UPDATE batch_runs SET starred = ? WHERE run_id = ?",
                (1 if starred else 0, run_id),
            )
            self._conn.commit()
            return (cur.rowcount or 0) > 0

    def set_run_note(self, run_id: str, note: str) -> bool:
        """Assign or update a custom note/label on a historical batch run."""
        if not run_id:
            return False
        with self._lock:
            cur = self._conn.execute(
                "UPDATE batch_runs SET note = ? WHERE run_id = ?",
                ((note or "").strip(), run_id),
            )
            self._conn.commit()
            return (cur.rowcount or 0) > 0

    def delete_runs(self, run_ids: list[str]) -> int:
        """Delete one or more historical batch runs and their batch_items (disk files untouched)."""
        unique_ids = [rid for rid in dict.fromkeys(run_ids) if rid]
        if not unique_ids:
            return 0
        deleted = 0
        with self._lock:
            for idx in range(0, len(unique_ids), 400):
                chunk = unique_ids[idx : idx + 400]
                placeholders = ",".join("?" for _ in chunk)
                self._conn.execute(f"DELETE FROM batch_items WHERE run_id IN ({placeholders})", tuple(chunk))
                cur = self._conn.execute(f"DELETE FROM batch_runs WHERE run_id IN ({placeholders})", tuple(chunk))
                deleted += max(0, cur.rowcount or 0)
            self._conn.commit()
        return deleted

    def delete_run(self, run_id: str) -> bool:
        """Delete a historical batch run and its batch_items records (disk files untouched)."""
        return self.delete_runs([run_id]) > 0

    def clear_unstarred_runs(self) -> int:
        """Delete all unstarred batch_runs & their batch_items, preserving starred runs."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM batch_items WHERE run_id IN (SELECT run_id FROM batch_runs WHERE starred = 0)"
            )
            cur = self._conn.execute("DELETE FROM batch_runs WHERE starred = 0")
            self._conn.commit()
            return max(0, cur.rowcount or 0)

    def clear_all_runs(self) -> int:
        """Delete all historical batch_runs & batch_items records while keeping image_cache & disk files."""
        with self._lock:
            self._conn.execute("DELETE FROM batch_items")
            cur = self._conn.execute("DELETE FROM batch_runs")
            self._conn.commit()
            return max(0, cur.rowcount or 0)

    def set_item_starred(self, run_id: str, file_path: str, starred: bool) -> bool:
        """Star or unstar a specific image history item."""
        if not run_id or not file_path:
            return False
        with self._lock:
            cur = self._conn.execute(
                "UPDATE batch_items SET starred = ? WHERE run_id = ? AND file_path = ?",
                (1 if starred else 0, run_id, file_path),
            )
            self._conn.commit()
            return (cur.rowcount or 0) > 0

    def delete_history_items(self, pairs: list[tuple[str, str]]) -> int:
        """Delete selected (run_id, file_path) item rows from batch_items."""
        clean_pairs = list(dict.fromkeys((r, p) for r, p in pairs if r and p))
        if not clean_pairs:
            return 0
        with self._lock:
            cur = self._conn.executemany(
                "DELETE FROM batch_items WHERE run_id = ? AND file_path = ?",
                clean_pairs,
            )
            deleted = max(0, cur.rowcount or 0)
            self._conn.commit()
        return deleted

    def _collect_missing_item_keys(self) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._conn.execute("SELECT run_id, file_path FROM batch_items").fetchall()
        missing: list[tuple[str, str]] = []
        for r in rows:
            fp = str(r["file_path"] or "")
            if not fp or not Path(fp).exists():
                missing.append((str(r["run_id"]), fp))
        return missing

    def count_missing_files(self) -> int:
        """Return how many stored history items reference files that no longer exist on disk."""
        return len(self._collect_missing_item_keys())

    def prune_missing_files(self) -> int:
        """Remove batch_items rows whose file_path no longer exists on disk."""
        missing = self._collect_missing_item_keys()
        if not missing:
            return 0
        return self.delete_history_items(missing)

    def get_history_summary(self) -> dict[str, int]:
        """Return total counts across historical runs, starred runs, items, and perceptual cache."""
        with self._lock:
            run_count = int((self._conn.execute("SELECT COUNT(*) FROM batch_runs").fetchone() or [0])[0])
            starred_run_count = int(
                (self._conn.execute("SELECT COUNT(*) FROM batch_runs WHERE starred = 1").fetchone() or [0])[0]
            )
            item_count = int((self._conn.execute("SELECT COUNT(*) FROM batch_items").fetchone() or [0])[0])
            starred_item_count = int(
                (self._conn.execute("SELECT COUNT(*) FROM batch_items WHERE starred = 1").fetchone() or [0])[0]
            )
            cache_count = int((self._conn.execute("SELECT COUNT(*) FROM image_cache").fetchone() or [0])[0])
        return {
            "run_count": run_count,
            "starred_run_count": starred_run_count,
            "item_count": item_count,
            "starred_item_count": starred_item_count,
            "cache_count": cache_count,
        }

    def clear_image_cache(self) -> int:
        """Clear all entries from the cross-batch perceptual image_cache table."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM image_cache")
            self._conn.commit()
            return max(0, cur.rowcount or 0)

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


def export_history_items_to_file(items: list[StoredBatchItem], dest_path: Path) -> int:
    """Export StoredBatchItem list to JSON or UTF-8 BOM CSV file, returning exported count."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for it in items:
        sc = it.scored or {}
        clue = it.filename_clue or {}
        rows.append(
            {
                "file_name": it.file_name,
                "file_path": it.file_path,
                "tier": str(sc.get("tier") or ("PENDING" if it.status == "pending" else "UNMATCHED")),
                "best_engine": str(sc.get("best_engine") or ""),
                "best_similarity": sc.get("best_similarity") if sc.get("best_similarity") is not None else "",
                "best_artist": str(sc.get("best_artist") or clue.get("artist") or ""),
                "best_work": str(sc.get("best_work") or ""),
                "best_character": str(sc.get("best_character") or ""),
                "best_pid": str(sc.get("best_pid") or clue.get("pid") or ""),
                "best_author_id": str(sc.get("best_author_id") or clue.get("author_id") or ""),
                "best_source_url": str(sc.get("best_source_url") or clue.get("source_url") or ""),
                "best_original_source_url": str(sc.get("best_original_source_url") or clue.get("original_source_url") or ""),
                "starred": bool(it.starred),
                "run_id": it.run_id,
            }
        )

    if dest_path.suffix.lower() == ".json":
        dest_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return len(rows)

    fieldnames = [
        "file_name",
        "file_path",
        "tier",
        "best_engine",
        "best_similarity",
        "best_artist",
        "best_work",
        "best_character",
        "best_pid",
        "best_author_id",
        "best_source_url",
        "best_original_source_url",
        "starred",
        "run_id",
    ]
    with dest_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)
