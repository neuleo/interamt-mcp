"""Persistent SQLite cache for Interamt saved search jobs (Suchjobs) and seen listings."""

import json
import os
import sqlite3
import time
from typing import Any, Optional

from .models import InteramtJobSummary

DEFAULT_CACHE_DIR = os.environ.get("INTERAMT_CACHE_DIR", os.path.expanduser("~/.cache/interamt-mcp"))
DEFAULT_DB_PATH = os.path.join(DEFAULT_CACHE_DIR, "cron_cache.db")


class InteramtCronCache:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path, timeout=10.0)

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_jobs (
                    search_job_id TEXT NOT NULL,
                    stelle_id TEXT NOT NULL,
                    title TEXT,
                    authority TEXT,
                    besoldung TEXT,
                    entgelt TEXT,
                    deadline TEXT,
                    first_seen_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    PRIMARY KEY (search_job_id, stelle_id)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_interamt_seen_job ON seen_jobs (search_job_id)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS saved_search_jobs (
                    search_job_id TEXT PRIMARY KEY,
                    description TEXT,
                    filters_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def save_search_job(
        self,
        search_job_id: str,
        filters: dict[str, Any],
        description: Optional[str] = None,
    ) -> dict[str, Any]:
        now = time.time()
        clean_filters = {k: v for k, v in filters.items() if v is not None}
        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT INTO saved_search_jobs (search_job_id, description, filters_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(search_job_id) DO UPDATE SET
                    description = COALESCE(excluded.description, saved_search_jobs.description),
                    filters_json = excluded.filters_json,
                    updated_at = excluded.updated_at
                """,
                (search_job_id, description, json.dumps(clean_filters, ensure_ascii=False), now, now),
            )
            conn.commit()
        return {
            "search_job_id": search_job_id,
            "description": description,
            "filters": clean_filters,
            "updated_at": now,
        }

    def get_search_job(self, search_job_id: str) -> Optional[dict[str, Any]]:
        with self._get_conn() as conn:
            cur = conn.execute(
                """
                SELECT search_job_id, description, filters_json, created_at, updated_at
                FROM saved_search_jobs WHERE search_job_id = ?
                """,
                (search_job_id,),
            )
            row = cur.fetchone()
        if not row:
            return None
        return {
            "search_job_id": row[0],
            "description": row[1],
            "filters": json.loads(row[2]),
            "created_at": row[3],
            "updated_at": row[4],
        }

    def list_search_jobs(self) -> list[dict[str, Any]]:
        with self._get_conn() as conn:
            cur = conn.execute(
                """
                SELECT s.search_job_id, s.description, s.filters_json, s.created_at, s.updated_at,
                       COUNT(j.stelle_id) as tracked_count
                FROM saved_search_jobs s
                LEFT JOIN seen_jobs j ON s.search_job_id = j.search_job_id
                GROUP BY s.search_job_id
                ORDER BY s.updated_at DESC
                """
            )
            rows = cur.fetchall()
        return [
            {
                "search_job_id": r[0],
                "description": r[1],
                "filters": json.loads(r[2]),
                "created_at": r[3],
                "updated_at": r[4],
                "tracked_jobs": r[5],
            }
            for r in rows
        ]

    def delete_search_job(self, search_job_id: str, reset_seen: bool = True) -> dict[str, int]:
        with self._get_conn() as conn:
            cur_s = conn.execute("DELETE FROM saved_search_jobs WHERE search_job_id = ?", (search_job_id,))
            seen_deleted = 0
            if reset_seen:
                cur_j = conn.execute("DELETE FROM seen_jobs WHERE search_job_id = ?", (search_job_id,))
                seen_deleted = cur_j.rowcount
            conn.commit()
        return {"deleted_search_jobs": cur_s.rowcount, "deleted_seen_entries": seen_deleted}

    def diff_and_update(
        self,
        search_job_id: str,
        items: list[InteramtJobSummary],
        auto_mark: bool = True,
    ) -> dict[str, list[dict[str, Any]]]:
        """Return 'new' and 'changed' postings (deadline/besoldung/entgelt) since the last run."""
        if not items:
            return {"new": [], "changed": []}

        with self._get_conn() as conn:
            cur = conn.execute(
                """
                SELECT stelle_id, besoldung, entgelt, deadline
                FROM seen_jobs
                WHERE search_job_id = ?
                """,
                (search_job_id,),
            )
            existing = {
                row[0]: {"besoldung": row[1], "entgelt": row[2], "deadline": row[3]}
                for row in cur.fetchall()
            }

        new_jobs: list[dict[str, Any]] = []
        changed_jobs: list[dict[str, Any]] = []
        now = time.time()
        rows: list[tuple] = []

        for item in items:
            if item.job_id not in existing:
                new_jobs.append({"status": "new", "job": item.model_dump()})
            else:
                prev = existing[item.job_id]
                changes: dict[str, dict[str, Optional[str]]] = {}
                for field_name in ("deadline", "besoldung", "entgelt"):
                    old_val = prev.get(field_name)
                    new_val = getattr(item, field_name)
                    if old_val != new_val and (old_val is not None or new_val is not None):
                        changes[field_name] = {"old": old_val, "new": new_val}
                if changes:
                    changed_jobs.append(
                        {
                            "status": "changed",
                            "changes": changes,
                            "job": item.model_dump(),
                        }
                    )

            rows.append(
                (
                    search_job_id,
                    item.job_id,
                    item.title,
                    item.authority,
                    item.besoldung,
                    item.entgelt,
                    item.deadline,
                    now,
                    now,
                )
            )

        if auto_mark and rows:
            with self._get_conn() as conn:
                conn.executemany(
                    """
                    INSERT INTO seen_jobs (
                        search_job_id, stelle_id, title, authority,
                        besoldung, entgelt, deadline, first_seen_at, last_seen_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(search_job_id, stelle_id) DO UPDATE SET
                        title = excluded.title,
                        authority = excluded.authority,
                        besoldung = excluded.besoldung,
                        entgelt = excluded.entgelt,
                        deadline = excluded.deadline,
                        last_seen_at = excluded.last_seen_at
                    """,
                    rows,
                )
                conn.commit()

        return {"new": new_jobs, "changed": changed_jobs}

    def reset_job(self, search_job_id: str) -> int:
        with self._get_conn() as conn:
            cur = conn.execute("DELETE FROM seen_jobs WHERE search_job_id = ?", (search_job_id,))
            conn.commit()
            return cur.rowcount

    def get_job_stats(self, search_job_id: str) -> dict[str, Any]:
        with self._get_conn() as conn:
            cur = conn.execute(
                "SELECT COUNT(*), MIN(first_seen_at), MAX(last_seen_at) FROM seen_jobs WHERE search_job_id = ?",
                (search_job_id,),
            )
            cnt, first_ts, last_ts = cur.fetchone()
            return {
                "tracked_jobs": cnt or 0,
                "first_seen_at": first_ts,
                "last_seen_at": last_ts,
            }
