"""MemoryStore with SQLite v2 FTS5, category_prefix filtering, and explicit connection closing."""
import logging
import re
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.db import SCHEMA_VERSION, connect_db, ensure_schema


def _escape_like(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class MemoryStore:
    """Persistent FTS5-backed memory ledger."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _schema_path(self) -> Path:
        return Path(__file__).parent / "schema.sql"

    def _connect(self) -> sqlite3.Connection:
        ensure_schema(self.db_path, self._schema_path(), schema_version=SCHEMA_VERSION)
        return connect_db(self.db_path)

    def init_schema(self) -> None:
        schema_path = self._schema_path()
        if schema_path.exists():
            ensure_schema(self.db_path, schema_path, schema_version=SCHEMA_VERSION)

    def add_entry(
        self,
        category: str,
        content: str,
        metadata_json: str = "{}",
        ttl_hours: Optional[float] = 6.0,
    ) -> str:
        entry_id = f"mem_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        now = time.time()
        expires_at = (now + (ttl_hours * 3600.0)) if ttl_hours is not None else None
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO memory_entries (entry_id, category, content, metadata_json, timestamp, expires_at, status)
                VALUES (?, ?, ?, ?, ?, ?, 'active');
                """,
                (entry_id, category, content, metadata_json, now, expires_at),
            )
            conn.commit()
        return entry_id

    def search(
        self,
        query: str,
        limit: int = 5,
        category_prefix: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        tokens = re.findall(r"[a-zA-Z0-9_\+\-]+", query.lower())
        if not tokens:
            return []
        fts_q = " OR ".join([f'"{t}"' for t in tokens])

        results: List[Dict[str, Any]] = []
        seen_ids = set()

        with closing(self._connect()) as conn:
            try:
                if category_prefix:
                    like_pat = _escape_like(category_prefix) + "%"
                    cur = conn.execute(
                        """
                        SELECT m.entry_id, m.category, m.content, m.timestamp, rank
                        FROM memory_fts f
                        JOIN memory_entries m ON f.entry_id = m.entry_id
                        WHERE memory_fts MATCH ? AND m.status = 'active'
                          AND m.category LIKE ? ESCAPE '\\'
                        ORDER BY rank
                        LIMIT ?;
                        """,
                        (fts_q, like_pat, limit),
                    )
                else:
                    cur = conn.execute(
                        """
                        SELECT m.entry_id, m.category, m.content, m.timestamp, rank
                        FROM memory_fts f
                        JOIN memory_entries m ON f.entry_id = m.entry_id
                        WHERE memory_fts MATCH ? AND m.status = 'active'
                        ORDER BY rank
                        LIMIT ?;
                        """,
                        (fts_q, limit),
                    )
                for r in cur.fetchall():
                    d = dict(r)
                    if d["entry_id"] not in seen_ids:
                        seen_ids.add(d["entry_id"])
                        results.append(d)
            except sqlite3.OperationalError as exc:
                logging.getLogger(__name__).debug("FTS5 memory search skipped for %r: %s", fts_q, exc)

            if category_prefix is None or "session_summary".startswith(category_prefix):
                try:
                    like_clauses = []
                    like_params: List[Any] = []
                    for t in tokens[:4]:
                        like_clauses.append("summary_text LIKE ?")
                        like_params.append(f"%{t}%")
                    if like_clauses:
                        where_sql = " OR ".join(like_clauses)
                        cur_sum = conn.execute(
                            f"""
                            SELECT session_id, summary_text, created_at
                            FROM session_summaries
                            WHERE {where_sql}
                            ORDER BY created_at DESC
                            LIMIT ?;
                            """,
                            (*like_params, limit),
                        )
                        for r in cur_sum.fetchall():
                            d = {
                                "entry_id": r["session_id"],
                                "category": "session_summary",
                                "content": r["summary_text"],
                                "timestamp": r["created_at"],
                                "source": "session_summary",
                            }
                            if d["entry_id"] not in seen_ids:
                                seen_ids.add(d["entry_id"])
                                results.append(d)
                except sqlite3.OperationalError as exc:
                    logging.getLogger(__name__).debug("Session summary search skipped: %s", exc)

        return results[:limit]

    def prune_expired(self, hard_delete_older_than_hours: float = 24.0) -> int:
        now = time.time()
        hard_cutoff = now - (hard_delete_older_than_hours * 3600.0)
        with closing(self._connect()) as conn:
            cur_exp = conn.execute(
                """
                UPDATE memory_entries SET status = 'expired'
                WHERE expires_at IS NOT NULL AND expires_at <= ? AND status = 'active';
                """,
                (now,),
            )
            expired_now = cur_exp.rowcount

            cur = conn.execute(
                """
                DELETE FROM memory_entries
                WHERE status = 'expired' AND (expires_at IS NULL OR expires_at < ?);
                """,
                (hard_cutoff,),
            )
            deleted_count = cur.rowcount
            conn.commit()

            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.Error as exc:
                logging.getLogger(__name__).debug("WAL checkpoint skipped: %s", exc)

            return expired_now + deleted_count

    def forget_entry(self, entry_id: str) -> bool:
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM memory_entries WHERE entry_id = ?;", (entry_id,))
            conn.commit()
            return cur.rowcount > 0

    def compact_sessions(self, older_than_hours: float = 24.0) -> Tuple[int, int]:
        cutoff = time.time() - (older_than_hours * 3600.0)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT entry_id, category, content, timestamp FROM memory_entries
                WHERE timestamp < ? AND status = 'active';
                """,
                (cutoff,),
            ).fetchall()
            if not rows:
                return 0, 0

            session_id = f"session_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
            summary_parts = [f"[{r['category']}] {r['content'][:100]}" for r in rows[:20]]
            total_entries = len(rows)
            summary_text = f"Compacted {total_entries} entries: " + "; ".join(summary_parts)

            conn.execute(
                """
                INSERT OR REPLACE INTO session_summaries (session_id, summary_text, created_at)
                VALUES (?, ?, ?);
                """,
                (session_id, summary_text, time.time()),
            )

            conn.execute(
                "UPDATE memory_entries SET status = 'compacted' WHERE timestamp < ? AND status = 'active';",
                (cutoff,),
            )
            conn.commit()
            return total_entries, total_entries

    def maybe_auto_compact(
        self,
        active_threshold: int = 100,
        older_than_hours: float = 24.0,
        keep_recent: int = 20,
    ) -> Dict[str, Any]:
        with closing(self._connect()) as conn:
            active_rows = conn.execute(
                """
                SELECT entry_id, category, content, timestamp FROM memory_entries
                WHERE status = 'active'
                ORDER BY timestamp ASC;
                """
            ).fetchall()
            active_count = len(active_rows)

            if active_count > active_threshold:
                keep_n = min(keep_recent, active_threshold)
                compact_n = max(0, active_count - keep_n)
                if compact_n == 0:
                    return {
                        "triggered": False,
                        "trigger_reason": "active_threshold",
                        "compacted_count": 0,
                        "active_count_after": active_count,
                    }

                to_compact = active_rows[:compact_n]
                session_id = f"session_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
                summary_parts = [f"[{r['category']}] {r['content'][:100]}" for r in to_compact[:20]]
                total_compacted = len(to_compact)
                summary_text = (
                    f"Auto-compacted {total_compacted} entries (threshold {active_threshold}): "
                    + "; ".join(summary_parts)
                )

                conn.execute(
                    """
                    INSERT OR REPLACE INTO session_summaries (session_id, summary_text, created_at)
                    VALUES (?, ?, ?);
                    """,
                    (session_id, summary_text, time.time()),
                )

                to_compact_ids = [r["entry_id"] for r in to_compact]
                placeholders = ",".join(["?"] * len(to_compact_ids))
                conn.execute(
                    f"""
                    UPDATE memory_entries SET status = 'compacted'
                    WHERE entry_id IN ({placeholders});
                    """,
                    to_compact_ids,
                )
                conn.commit()
                return {
                    "triggered": True,
                    "trigger_reason": "active_threshold",
                    "compacted_count": total_compacted,
                    "active_count_before": active_count,
                    "active_count_after": active_count - total_compacted,
                }

        compacted_total, _ = self.compact_sessions(older_than_hours=older_than_hours)
        with closing(self._connect()) as conn:
            active_count_after = conn.execute(
                "SELECT COUNT(*) FROM memory_entries WHERE status = 'active';"
            ).fetchone()[0]
            return {
                "triggered": compacted_total > 0,
                "trigger_reason": "age_window",
                "compacted_count": compacted_total,
                "active_count_before": active_count,
                "active_count_after": active_count_after,
            }

    def get_stats(self) -> Dict[str, int]:
        with closing(self._connect()) as conn:
            active = conn.execute("SELECT COUNT(*) FROM memory_entries WHERE status = 'active';").fetchone()[0]
            compacted = conn.execute(
                "SELECT COUNT(*) FROM memory_entries WHERE status = 'compacted';"
            ).fetchone()[0]
            expired = conn.execute("SELECT COUNT(*) FROM memory_entries WHERE status = 'expired';").fetchone()[0]
            return {"active": active, "compacted": compacted, "expired": expired}
